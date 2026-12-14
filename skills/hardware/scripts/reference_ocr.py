"""给独立资料架补充扫描页。用于维护，输入为离线 OCR 分片，始终生成独立候选索引。"""
import argparse
from collections import Counter
from contextlib import closing
from hashlib import sha256
import gzip
import json
import os
from pathlib import Path
import re
import sqlite3
from tempfile import NamedTemporaryFile

import reference_index as shelf


def compact_text(text):
    return " ".join(text.replace("\0", " ").split())


def open_chunks(folder, source_sha):
    seen = set()
    if folder.is_symlink() or not folder.resolve().is_relative_to(folder.parent.resolve()):
        raise ValueError("分片目录越界")
    for chunk in sorted(folder.glob("*.jsonl.gz")):
        if chunk.is_symlink() or not chunk.resolve().is_relative_to(folder.resolve()):
            raise ValueError("分片越界")
        with gzip.open(chunk, "rt", encoding="utf-8-sig") as stream:
            for line in stream:
                row = json.loads(line)
                page = row.get("page")
                if type(page) is not int or page < 1 or page in seen:
                    raise ValueError("OCR 分片物理页缺失或重复")
                seen.add(page)
                if row.get("source_sha256") != source_sha:
                    raise ValueError("分片原件摘要冲突")
                if row.get("error"):
                    raise ValueError(f"原件 {source_sha[:12]} 第 {page} 页仍有处理错误")
                if not isinstance(row.get("text"), str) or not isinstance(row.get("method"),str) or not row["method"].strip():
                    raise ValueError("OCR 缺文字字段或方法")
                yield row


def plan(index):
    """从真实 PDF 推导缺页集合。已有原生正文和精读书的页码保持不变。"""
    import pymupdf
    jobs = []
    with closing(shelf.connect(index)) as db:
        files = db.execute("""
            SELECT sha, min(asset) AS asset, min(path) AS label, units, empty
            FROM docs JOIN files USING(sha)
            WHERE doc='' AND empty>0 AND lower(asset) LIKE '%.pdf' GROUP BY sha
        """)
        for record in files:
            sha = record["sha"]
            if shelf.has_ocr(db) and db.execute("SELECT 1 FROM ocr_pages WHERE sha=? LIMIT 1",(sha,)).fetchone():
                # 纯图页仍记无可搜正文，但不重复派 OCR。
                continue
            source = shelf.resolve_attachment(index, record["asset"], sha)
            present = {int(loc[4:]) for loc, in db.execute(
                "SELECT DISTINCT loc FROM units WHERE sha=? AND loc LIKE 'PDF %'", (sha,))}
            with pymupdf.open(source) as pdf:
                pages = [p for p in range(1, len(pdf)+1) if p not in present]
            if len(pages) != record["empty"]:
                raise ValueError(f"原件页数与索引不符 {sha[:12]}")
            jobs.append({"sha":sha, "asset":record["asset"], "label":record["label"], "pages":pages})
    return jobs


def add_doc(db, index, folder, counters):
    import pymupdf
    sha = folder.name
    if not re.fullmatch("[0-9a-f]{64}", sha):
        raise ValueError("目录名须为原件 SHA-256")
    info = db.execute("""
        SELECT min(asset), doc, units, empty FROM docs JOIN files USING(sha)
        WHERE sha=? AND lower(asset) LIKE '%.pdf' GROUP BY sha
    """,(sha,)).fetchone()
    if not info or info[1]:
        raise ValueError("找不到可增补的 PDF，或试图覆盖精读库")
    source = shelf.resolve_attachment(index, info[0], sha)
    with pymupdf.open(source) as document:
        page_count = len(document)
    occupied={int(s[4:]) for s, in db.execute("SELECT loc FROM units WHERE sha=? AND loc LIKE 'PDF %'", (sha,))}
    requested = set(range(1,page_count+1)) - occupied
    if len(requested) != info[3]:
        raise ValueError("PDF 页数与资料架缺页记录不符")
    added = 0
    count = 0
    for row in open_chunks(folder, sha):
        n = row["page"]
        if n not in requested:
            raise ValueError("页码超出原件或将覆盖已有文字")
        count += 1
        loc = f"PDF {n}"
        body = compact_text(row["text"])
        letters = len(re.sub(r"[\W_]", "", body))
        if len(body) > shelf.MAX_UNIT:
            raise ValueError("单页文字超过限额，需核错误拼接")
        status = "ocr_candidate" if letters >= 18 else "inspect_image"
        if status == "ocr_candidate":
            rowid=db.execute("INSERT INTO units(sha,loc,body) VALUES(?,?,?)",(sha,loc,body)).lastrowid
            db.execute("INSERT INTO search(rowid,body) VALUES(?,?)",(rowid,body))
            added += 1
        db.execute("INSERT INTO ocr_pages VALUES(?,?,?,?,?,?,?)", (
            sha,loc,status,row["method"],row.get("lang","unknown"),letters,
            sha256(body.encode("utf-8")).hexdigest()))
        counters[status]+=1
    if count!=len(requested):
        raise ValueError(f"分片不全 {sha[:12]}，需要 {len(requested)} 页，实得 {count}")
    db.execute("UPDATE docs SET units=units+?,empty=empty-?,state=? WHERE sha=?",
               (added,added,"indexed" if info[2]+added else "no_text",sha))
    counters["documents"]+=1
    if added and not info[2]:
        counters["previously_no_text"]+=1


def merge(index, chunks, output):
    """输出只读候选库，输入库不变。输出与源库同层时可直接进行查图测试。"""
    index=Path(index).resolve(strict=True)
    chunks=Path(chunks).resolve(strict=True)
    output=Path(output).absolute()
    if output.suffix!=".sqlite" or output.exists() or output.is_symlink() or not chunks.is_dir():
        raise ValueError("指定新 .sqlite 输出和分片目录")
    dirs = sorted(p for p in chunks.iterdir() if p.is_dir())
    if not dirs:
        raise ValueError("分片目录为空")
    stats=Counter()
    original=shelf.digest(index)
    with NamedTemporaryFile(dir=output.parent,delete=False) as stream:
        temp=Path(stream.name)
    try:
        with closing(shelf.connect(index)) as source, closing(sqlite3.connect(temp)) as db:
            source.backup(db)
            db.execute("PRAGMA journal_mode=OFF")
            db.execute("PRAGMA synchronous=OFF")
            db.execute("""CREATE TABLE IF NOT EXISTS ocr_pages(
                sha TEXT, loc TEXT, status TEXT, method TEXT, lang TEXT, characters INTEGER,
                text_sha256 TEXT, PRIMARY KEY(sha,loc))""")
            for folder in dirs:
                if db.execute("SELECT 1 FROM ocr_pages WHERE sha=? LIMIT 1",(folder.name,)).fetchone():
                    raise ValueError("原件已有 OCR 批次，禁止覆盖或重复写入")
                add_doc(db,index,folder,stats)
            db.execute("INSERT INTO search(search,rank) VALUES('integrity-check',1)")
            db.commit()
            if db.execute("PRAGMA integrity_check").fetchone()!=("ok",):
                raise ValueError("候选库完整性检查失败")
        if original!=shelf.digest(index):
            raise ValueError("生成过程中原索引已改变")
        # 使用独占创建防止并发写覆盖。只发布已验证、完整的本地候选。
        os.link(temp, output)
    finally:
        temp.unlink(missing_ok=True)
    return {"input_sha256":original,"output_sha256":shelf.digest(output),"coverage":dict(stats),
            "catalogue":shelf.summary(output),"scope":"OCR 只用于找页，公式、图注、表格和临界数值回原图确认"}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index",type=Path,default=shelf.ROOT/shelf.STORE)
    sub=parser.add_subparsers(dest="action",required=True)
    sub.add_parser("plan")
    cmd=sub.add_parser("merge")
    cmd.add_argument("--chunks",type=Path,required=True)
    cmd.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    try:
        data=plan(args.index) if args.action=="plan" else merge(args.index,args.chunks,args.output)
        print(json.dumps(data,ensure_ascii=False,indent=2))
    except (OSError, ValueError, ImportError, sqlite3.Error, RuntimeError) as exc:
        parser.exit(2, str(exc)+"\n")
