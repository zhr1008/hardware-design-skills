"""本地资料架。只读取已授权目录，按文件指纹去重，返回可回原件的候选证据。"""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[1]
STORE = Path("assets/engineering-library/reference-shelf.sqlite")
TEXT = {".txt", ".md", ".csv", ".c", ".h", ".cpp", ".s", ".py", ".cir", ".lib", ".v", ".sv", ".vhd", ".spice"}
ROLES = ("理论", "设计", "器件", "实践", "约束", "工程文件", "目录")
MAX_UNIT = 40000


def digest(path):
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def role(path):
    name = str(path)
    if path.suffix.lower() in {".pcbdoc", ".schdoc", ".prjpcb", ".step", ".dwg", ".kicad_pcb", ".kicad_sch"}:
        return "工程文件"
    if re.search("标准规范|国标|规范书|IEC.?6|IPC-2", name, re.I):
        return "约束"
    if re.search("实战|故障|案例|评估板|调试|测试报告|EVM|参考设计|实验|实测|彩虹导出", name, re.I):
        return "实践"
    if "书籍" in name:
        return "理论"
    if "应用笔记" in name or "技术文档" in name or re.search("layout|设计|指南", name, re.I):
        return "设计"
    if "手册" in name or "规格书" in name:
        return "器件"
    return "目录"


def office(path):
    with zipfile.ZipFile(path) as z:
        if sum(i.file_size for i in z.infolist()) > 160 << 20 or len(z.infolist()) > 10000:
            raise ValueError("压缩包超出只读预算")
        def xml(key):
            data = z.read(key)
            if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
                raise ValueError("XML 声明不受支持")
            return ET.fromstring(data)
        def strings(node):
            return "".join(t.text or "" for t in node.iterfind(".//{*}t"))
        if path.suffix.lower() == ".docx":
            buf = []
            for i, row in enumerate(xml("word/document.xml").iterfind(".//{*}p"), 1):
                buf.append(strings(row))
                if i % 16 == 0:
                    yield f"段落 {i-15}–{i}", "\n".join(buf)
                    buf.clear()
            if buf:
                yield f"段落 {i-len(buf)+1}–{i}", "\n".join(buf)
        elif path.suffix.lower() == ".pptx":
            for key in z.namelist():
                match = re.fullmatch(r"ppt/slides/slide(\d+)\.xml", key)
                if match:
                    yield "幻灯片 " + match[1], " ".join(strings(p) for p in xml(key).iterfind(".//{*}p"))
        else:
            shared = ([strings(r) for r in xml("xl/sharedStrings.xml")] if "xl/sharedStrings.xml" in z.namelist() else [])
            for key in z.namelist():
                if not re.fullmatch(r"xl/worksheets/sheet\d+\.xml", key):
                    continue
                for row in xml(key).iterfind(".//{*}row"):
                    cells = []
                    for c in row.findall("{*}c"):
                        v = c.findtext("{*}v") or ""
                        if c.get("t") == "s" and v.isdecimal():
                            v = shared[int(v)]
                        cells.append(v or strings(c))
                    yield f"{Path(key).stem} 行 {row.get('r', '?')}", " | ".join(cells)


def units(path, curated):
    if curated:
        md = curated.read_text(encoding="utf-8-sig")
        chunks = re.split(r"(?m)^## (PDF page \d+|EPUB chapter \d+ fragment \d+)[ \t]*$", md)
        if len(chunks) > 2:
            for i in range(1, len(chunks), 2):
                body = "\n".join(line.lstrip("> ") for line in chunks[i+1].splitlines()
                                 if line.startswith(">") and "EPUB 内部文件" not in line)
                yield chunks[i].replace("PDF page ", "PDF "), body
            return
    ext = path.suffix.lower()
    if ext == ".pdf":
        import pymupdf
        pymupdf.TOOLS.mupdf_display_errors(False)
        pymupdf.TOOLS.mupdf_display_warnings(False)
        with pymupdf.open(path) as pdf:
            if pdf.needs_pass:
                raise ValueError("需要口令")
            for i, page in enumerate(pdf, 1):
                yield f"PDF {i}", page.get_text()
    elif ext in {".docx", ".xlsx", ".pptx"}:
        yield from office(path)
    elif ext in TEXT and path.stat().st_size <= 4 << 20:
        raw = path.read_bytes()
        if b"\0" in raw:
            return
        try:
            lines = raw.decode("utf-8-sig").splitlines()
        except UnicodeDecodeError:
            lines = raw.decode("gb18030").splitlines()
        for i in range(0, len(lines), 60):
            yield f"行 {i+1}–{min(i+60, len(lines))}", "\n".join(lines[i:i+60])


def attach(path, sha, parent, previous=None):
    """运行时只用索引同目录下的实体文件，永不链接回导入路径。"""
    ext = path.suffix.lower()
    if path.name.startswith("~$"):
        return ""
    if previous and previous.is_relative_to(parent) and previous.is_file() and digest(previous) == sha:
        return previous.relative_to(parent).as_posix()
    if ext not in TEXT | {".pdf", ".pptx", ".xlsx", ".docx", ".xls", ".doc", ".epub", ".png", ".jpg",
                           ".jpeg", ".schdoc", ".pcbdoc", ".prjpcb", ".step", ".stp", ".dwg", ".x_t", ".mobi"}:
        return ""
    if ext in TEXT and ext not in {".txt", ".csv", ".md"}:
        ext += ".source"
    relative = Path("shelf") / sha[:2] / (sha + ext)
    dest = parent / relative
    if not dest.resolve().is_relative_to(parent) or dest.is_symlink():
        raise ValueError("资料副本路径越界")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file():
        if digest(dest) != sha:
            raise ValueError("已有副本与地址指纹不符")
    else:
        with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as fp:
            tmp = Path(fp.name)
        try:
            shutil.copyfile(path, tmp)
            if digest(tmp) != sha:
                raise ValueError("复制期间原件变化")
            os.replace(tmp, dest)
        finally:
            tmp.unlink(missing_ok=True)
    return relative.as_posix()


def make_index(inputs, output, library=ROOT):
    """原子换库，未识别和失败文件永远不充当已读正文。"""
    roots = [Path(p).resolve(strict=True) for p in inputs]
    output = Path(output).resolve()
    if not roots or any(not r.is_dir() or output.is_relative_to(r) for r in roots):
        raise ValueError("索引须位于被查目录以外")
    if output.suffix != ".sqlite":
        raise ValueError("只支持独立 .sqlite 资料索引")
    if output.exists():
        summary(output)
    manifest = library / STORE.parent / "manifest.json"
    known = {}
    if manifest.is_file():
        for doc in json.loads(manifest.read_text(encoding="utf-8-sig"))["documents"]:
            ref = (library / doc["reference_file"]).resolve()
            if ref.is_relative_to(library.resolve()) and ref.is_file():
                original = (library / doc["source_file"]).resolve() if doc.get("source_file") else None
                known[doc["source_sha256"]] = (doc["id"], ref, original)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as temp:
        staging = Path(temp.name)
    try:
        with closing(sqlite3.connect(staging)) as db:
            db.executescript("""
              PRAGMA journal_mode=OFF;
              PRAGMA synchronous=OFF;
              PRAGMA user_version=2;
              CREATE TABLE files(path TEXT PRIMARY KEY,asset TEXT,sha TEXT,role TEXT,size INTEGER,stamp INTEGER);
              CREATE INDEX files_hash ON files(sha);
              CREATE TABLE docs(sha TEXT PRIMARY KEY,doc TEXT,state TEXT,units INTEGER,empty INTEGER,note TEXT);
              CREATE TABLE units(id INTEGER PRIMARY KEY,sha TEXT,loc TEXT,body TEXT);
              CREATE INDEX by_doc ON units(sha);
              CREATE VIRTUAL TABLE search USING fts5(body,content='units',content_rowid='id',tokenize='trigram',detail=none);
            """)
            seen = {}
            for volume, base in enumerate(roots, 1):
                for path in sorted(base.rglob("*")):
                    if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(base):
                        continue
                    st = path.stat()
                    sha = digest(path)
                    doc, ref, original = known.get(sha, ("", None, None))
                    asset = seen.get(sha)
                    if asset is None:
                        asset = attach(path, sha, output.parent, original)
                    stamp = (output.parent / asset).stat().st_mtime_ns if asset else 0
                    db.execute("INSERT OR IGNORE INTO files VALUES(?,?,?,?,?,?)", (
                        f"{volume}/{path.relative_to(base).as_posix()}", asset, sha, role(path.relative_to(base)), st.st_size, stamp))
                    if sha in seen:
                        continue
                    seen[sha] = asset
                    n = blank = 0
                    note = ""
                    try:
                        for loc, text in units(path, ref) if asset else ():
                            text = " ".join(text.replace("\0", " ").split())
                            if len(re.sub(r"[\W_]", "", text)) < 3:
                                blank += 1
                                continue
                            for off in range(0, len(text), MAX_UNIT):
                                db.execute("INSERT INTO units(sha,loc,body) VALUES(?,?,?)", (sha, loc, text[off:off+MAX_UNIT]))
                                n += 1
                    except (OSError, ValueError, RuntimeError, IndexError, KeyError, ImportError, zipfile.BadZipFile, ET.ParseError) as exc:
                        note = type(exc).__name__
                    if path.stat().st_mtime_ns != st.st_mtime_ns:
                        raise ValueError("建库时原件已变更，请重建")
                    state = ("partial" if n else "unreadable") if note else (
                        "indexed" if n else "no_text" if blank else "catalogue")
                    db.execute("INSERT INTO docs VALUES(?,?,?,?,?,?)", (sha, doc, state, n, blank, note))
                    if len(seen) % 250 == 0:
                        db.commit()
            db.execute("INSERT INTO search(search) VALUES('rebuild')")
            db.commit()
            if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise ValueError("索引校验失败")
        os.replace(staging, output)
    finally:
        staging.unlink(missing_ok=True)
    return summary(output)


def connect(path):
    db = sqlite3.connect(Path(path).resolve(strict=True).as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    if db.execute("PRAGMA user_version").fetchone()[0] != 2 or not {
        "files", "docs", "units", "search"
    }.issubset({r[0] for r in db.execute("SELECT name FROM sqlite_master")}):
        db.close()
        raise ValueError("无法识别的资料索引")
    return db


def resolve_attachment(index, relative, checksum):
    root = Path(index).resolve().parent
    source = root / relative
    if (not relative or Path(relative).is_absolute() or ".." in Path(relative).parts or source.is_symlink()
            or not source.resolve().is_relative_to(root) or not source.is_file()):
        raise ValueError("原件不在该索引目录内")
    if digest(source)!=checksum:
        raise ValueError("原件摘要不符，需要重新入库")
    return source


def has_ocr(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ocr_pages'").fetchone() is not None


def origin(db, sha, location, text):
    if not location or not has_ocr(db):
        return "source_index"
    row = db.execute("SELECT status,text_sha256 FROM ocr_pages WHERE sha=? AND loc=?", (sha,location)).fetchone()
    if not row:
        return "source_index"
    if row["status"]=="ocr_candidate" and hashlib.sha256(text.encode("utf-8")).hexdigest()!=row["text_sha256"]:
        raise ValueError("OCR 正文摘要变化，停止引用该页")
    return row["status"]


def restricted(sha, doc, body):
    return doc=="LIBB509D86FA865A2ED" or bool(re.search(
        r"(?<![a-z])a\s*d\s*i\s+confidential\b", body, re.I))


def read_page(index, sha, page, *, render=None, dpi=144):
    """精确指纹与物理页联合定位，包含无文字的图纸。禁止用原始导入路径作后备路径。"""
    if not re.fullmatch("[0-9a-f]{64}", sha) or type(page) is not int or page<1:
        raise ValueError("需要完整 SHA-256 和正整数 PDF 物理页")
    with closing(connect(index)) as db:
        row=db.execute("""SELECT f.asset,f.path,d.doc,d.empty FROM files f JOIN docs d USING(sha)
                         WHERE f.sha=? AND lower(f.asset) LIKE '%.pdf' ORDER BY f.path LIMIT 1""",(sha,)).fetchone()
        if row is None:
            raise ValueError("未找到对应的独立 PDF 原件")
        source=resolve_attachment(index,row["asset"],sha)
        loc=f"PDF {page}"
        text=" ".join(x[0] for x in db.execute(
            "SELECT body FROM units WHERE sha=? AND loc=? ORDER BY id",(sha,loc)))
        medium=origin(db,sha,loc,text)
        if not text and medium=="source_index":
            medium="inspect_image"
        if restricted(sha,row["doc"],text):
            return {"status":"restricted","sha256":sha,"pdf_page":page}
        if render is not None or not text:
            import pymupdf
            with pymupdf.open(source) as document:
                if page>len(document):
                    raise ValueError("页码超出原件")
                if render is not None:
                    if Path(render).suffix.lower()!=".png" or not 72<=dpi<=300:
                        raise ValueError("指定新 PNG，DPI 应在 72 至 300")
                    sheet=document[page-1]
                    if sheet.rect.width*sheet.rect.height*(dpi/72)**2>35000000:
                        raise ValueError("图页过大，请降低 DPI")
                    image=sheet.get_pixmap(dpi=dpi,alpha=False)
                    with Path(render).open("xb") as stream:
                        stream.write(image.tobytes("png"))
        return {"status":medium,"title":Path(row["path"]).name,"sha256":sha,"asset":row["asset"],
                "pdf_page":page,"excerpt":text[:420],"rendered":render is not None,
                "scope":"文字只作导读。电路连接、单位、脚注和公式必须核原件。"}


def summary(path):
    with closing(connect(path)) as db:
        def stats(sql):
            return dict(db.execute(sql).fetchall())
        return {"schema": "hardware-shelf-v2", "files": db.execute("SELECT count(*) FROM files").fetchone()[0],
                **({"ocr":stats("SELECT status,count(*) FROM ocr_pages GROUP BY status")} if has_ocr(db) else {}),
                "attached": db.execute("SELECT count(DISTINCT sha) FROM files WHERE asset!=''").fetchone()[0],
                "unique": db.execute("SELECT count(*) FROM docs").fetchone()[0],
                "curated": db.execute("SELECT count(*) FROM docs WHERE doc!=''").fetchone()[0],
                "states": stats("SELECT state,count(*) FROM docs GROUP BY state"),
                "roles": stats("SELECT role,count(*) FROM files GROUP BY role"),
                "passages": db.execute("SELECT count(*) FROM units").fetchone()[0]}


def lookup(path, terms, *, group=None, limit=5, names=False, verify=False,
           published_only=False, include_curated=False):
    """AND 检索。路径或候选命中不能替代页级复核。FTS 对短词自动退到 LIKE。"""
    terms = list(dict.fromkeys(t.strip() for t in terms))
    if not 1 <= limit <= 30 or not 1 <= len(terms) <= 8 or any(not t or len(t) > 100 for t in terms):
        raise ValueError("需要 1–8 个非空关键词，每个不超过 100 字，返回 1–30 项")
    if group and group not in ROLES:
        raise ValueError("未知资料角色")
    where, values = [], []
    for t in sorted(terms, key=len, reverse=True):
        key = "f.path" if names else "s.body"
        if "%" in t or "_" in t:
            where.append("instr(lower(" + key + "),lower(?))>0")
            values.append(t)
        else:
            where.append(key + " LIKE ?")
            values.append("%"+t+"%")
    if group:
        where.append("f.role=?")
        values.append(group)
    if published_only:
        # 自动补查只从书籍、标准、原厂资料与手册取候选，不跨入个人工程、历史 BOM 或源码。
        categories = """(substr(f.path,instr(f.path,'/')+1) LIKE '手册/%' OR
                          substr(f.path,instr(f.path,'/')+1) LIKE '技术文档/%' OR
                          substr(f.path,instr(f.path,'/')+1) LIKE '书籍/%' OR
                          substr(f.path,instr(f.path,'/')+1) LIKE '标准规范/%')"""
        scope = "("+categories+" OR d.doc!='')" if include_curated else categories+" AND d.doc=''"
        where.append("("+scope+") AND (lower(f.path) LIKE '%.pdf' OR lower(f.path) LIKE '%.epub')")
    src = "files f JOIN docs d ON d.sha=f.sha" if names else (
        "search s JOIN units u ON u.id=s.rowid JOIN files f ON f.sha=u.sha JOIN docs d ON d.sha=f.sha")
    projection = "'' loc,'' body" if names else "u.loc,u.body"
    sql = f"SELECT f.*,d.doc,d.state,{projection} FROM {src} WHERE " + " AND ".join(where)
    with closing(connect(path)) as db:
        results, seen = [], set()
        for row in db.execute(sql, values):
            if row["sha"] in seen or restricted(row["sha"],row["doc"],row["body"]):
                continue
            if not names and (re.search(r"(?:CHAPTER OUTLINE|TABLE OF CONTENTS)",row["body"][:240],re.I)
                              or len(re.findall(r"\.{6,}\s*\d+",row["body"]))>2):
                continue
            if not row["asset"]:
                if names:
                    seen.add(row["sha"])
                    results.append({"name": Path(row["path"]).name, "role_hint": row["role"],
                                    "use": "catalogue_only", "source_check": "unavailable"})
                    if len(results) == limit:
                        break
                continue
            root = Path(path).resolve().parent
            source = root / row["asset"]
            try:
                if not source.resolve().is_relative_to(root) or source.is_symlink():
                    continue
                st = source.stat()
                valid = not Path(row["asset"]).is_absolute() and st.st_size == row["size"]
                valid = valid and (digest(source) == row["sha"] if verify else st.st_mtime_ns == row["stamp"])
            except OSError:
                valid = False
            if not valid:
                continue
            seen.add(row["sha"])
            body = row["body"]
            start = max(0, body.lower().find(terms[0].lower())-54)
            results.append({"name": Path(row["path"]).name, "role_hint": row["role"], "document": row["doc"],
                            "origin":origin(db,row["sha"],row["loc"],body),
                            "location": row["loc"], "asset": row["asset"], "sha256": row["sha"],
                            "state": row["state"], "source_check": "sha256" if verify else "size_mtime",
                            "use": "catalogue_only" if names else "passage_candidate",
                            "excerpt": body[start:start+170]})
            if len(results) == limit:
                break
        return results


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--index", type=Path, default=ROOT / STORE)
    sub = p.add_subparsers(dest="action", required=True)
    add = sub.add_parser("build")
    add.add_argument("directories", nargs="+", type=Path)
    add.add_argument("--library", type=Path, default=ROOT)
    sub.add_parser("status")
    read=sub.add_parser("read",help="按 SHA-256 和页码回原件，必要时渲染独立图页")
    read.add_argument("sha256")
    read.add_argument("page",type=int)
    read.add_argument("--render",type=Path)
    read.add_argument("--dpi",type=int,default=144)
    q = sub.add_parser("find")
    q.add_argument("terms", nargs="+")
    q.add_argument("--role", choices=ROLES)
    q.add_argument("--limit", type=int, default=5)
    q.add_argument("--names", action="store_true")
    q.add_argument("--verify", action="store_true")
    args = p.parse_args()
    try:
        if args.action == "build":
            result = make_index(args.directories, args.index, args.library)
        elif args.action == "status":
            result = summary(args.index)
        elif args.action == "read":
            result = read_page(args.index,args.sha256,args.page,render=args.render,dpi=args.dpi)
        else:
            result = lookup(args.index, args.terms, group=args.role, limit=args.limit, names=args.names, verify=args.verify)
    except (ValueError, OSError, ImportError, RuntimeError, sqlite3.Error) as exc:
        print(json.dumps({"status": "unavailable", "reason": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
