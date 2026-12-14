"""Curated engineering evidence. Preparation is explicit. No network or OCR on any path."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import unicodedata
from urllib.parse import urlsplit

import knowledge

ROOT = Path(__file__).resolve().parents[1]
CATALOGUE = ROOT / "assets" / "practice-sources.json"
FOLDER = knowledge.DATA / "practice"
MAX_ORIGINAL = 64 * 1024 * 1024


def fingerprint(data):
    return hashlib.sha256(data).hexdigest()


def catalogue():
    data = json.loads(CATALOGUE.read_text(encoding="utf-8"))
    if data.get("schema") != "hardware-practice-sources-v1":
        raise ValueError("查证表版本不符")
    return data["sources"]


def checked_file(path, cap=MAX_ORIGINAL):
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= cap:
        raise ValueError("原件缺失、为链接或超出单件大小预算")
    return path.read_bytes()


def prepare(source, destination, expected_sha, *, url, publisher, edition):
    """Only the explicit maintenance path imports the PDF reader. All pages remain local."""
    if destination.exists() or destination.is_symlink():
        raise ValueError("指定未使用的候选目录，不能覆盖现有资料")
    origin = urlsplit(url)
    if (origin.scheme != "https" or not origin.hostname or origin.username or origin.password
            or origin.query or not publisher.strip() or not edition.strip()):
        raise ValueError("需提供无临时参数的官方 HTTPS 来源、作者或出版方及具体版本")
    data = checked_file(source)
    if fingerprint(data) != expected_sha or not data.startswith(b"%PDF-") or b"%%EOF" not in data[-2048:]:
        raise ValueError("原件指纹变化或文件并非完整 PDF")
    import pymupdf
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        if doc.is_encrypted or doc.needs_pass or len(doc) > 2000:
            raise ValueError("需在维护窗口人工核对原件范围")
        pages = []
        for page in doc:
            body = unicodedata.normalize("NFC", page.get_text(sort=True)).strip()
            if "adi confidential" in body.casefold():
                raise ValueError("受限资料不能自动进入指导库")
            pages.append(body)
    if not pages or not any(pages):
        raise ValueError("无文字层，登记维护缺口，不执行 OCR")
    evidence = {"schema": "hardware-candidate-v1", "origin": url, "publisher": publisher,
                "edition": edition, "sha256": expected_sha, "pages": len(pages),
                "empty": [n for n, value in enumerate(pages, 1) if not value],
                "status": "candidate_only", "authority": False, "network": False, "ocr": False}
    text=json.dumps(pages, ensure_ascii=False)
    evidence["text_sha256"]=fingerprint(text.encode('utf-8'))
    destination.mkdir()
    (destination / "original.pdf").write_bytes(data)
    (destination / "pages.json").write_text(text, encoding="utf-8",newline="\n")
    (destination / "proposal.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2),
                                               encoding="utf-8")
    return evidence


def propose(folder,expected,question,page,claim,boundary):
    """Create a review card without adding even a single row to the trusted catalogue."""
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError('候选目录不存在或为链接')
    raw=checked_file(folder/'proposal.json',32768)
    meta=json.loads(raw)
    pages=checked_file(folder/'pages.json',24*1024**2)
    original=checked_file(folder/'original.pdf')
    if (meta.get('schema')!='hardware-candidate-v1' or meta.get('status')!='candidate_only'
            or meta.get('authority') is not False or meta.get('sha256')!=expected or fingerprint(original)!=expected
            or meta.get('text_sha256')!=fingerprint(pages)):
        raise ValueError('候选原件或预处理页与准备记录不符')
    body=json.loads(pages)
    if (not isinstance(body,list) or len(body)!=meta['pages'] or type(page)!=int
            or not 1<=page<=len(body) or not isinstance(body[page-1],str) or not body[page-1].strip()):
        raise ValueError('需要有文字的物理原页，图像页另待人工校核')
    if not all(isinstance(s,str) and 3<=len(s.strip())<=500 for s in (claim,question,boundary)):
        raise ValueError('明确问题、可反驳的工程判断和不适用边界')
    same=[key for key,item in catalogue().items() if item['sha256']==expected]
    return {'schema':'hardware-review-proposal-v1','status':'duplicate' if same else 'candidate_only',
            'installed':False,'approved':False,'question':question,'same_original':same,
            'source':{'url':meta['origin'],'publisher':meta['publisher'],'edition':meta['edition'],
                      'physical_page':page,'pages':meta['pages'],'sha256':expected,
                      'text_sha256':meta['text_sha256'],'page_sha256':fingerprint(body[page-1].encode())},
            'claim_to_verify':claim,'out_of_scope':boundary,
            'next':'独立核物理原页、图表及工况，找一个反例。缺原件、内容矛盾或授权不明时不提升为规则。'}


def reopen(root, key, *, record=None):
    """A statement is bound to a released file AND exact, non-empty page text."""
    item = (record or catalogue())[key]
    result = {k: item[k] for k in ("title", "edition", "url", "page", "use", "boundary")}
    result.update(id=key, status="unavailable", authority="guidance_only")
    try:
        path = knowledge.library_path(Path(root).resolve(), FOLDER / item["sha256"])
        if not path.exists():
            return result
        if fingerprint(checked_file(path / "original.pdf")) != item["sha256"]:
            return {**result, "status": "original_changed"}
        raw = checked_file(path / "pages.json", 24*1024*1024)
        if fingerprint(raw) != item["text_sha256"]:
            return {**result, "status": "index_changed"}
        pages = json.loads(raw)
        pos = item["page"]
        if not isinstance(pages, list) or len(pages) != item["pages"] or not 1 <= pos <= len(pages):
            return {**result, "status": "page_mismatch"}
        page = pages[pos - 1]
        if not page or fingerprint(page.encode()) != item["page_sha256"]:
            return {**result, "status": "page_mismatch"}
        return {**result, "status": "page_read", "sha256": item["sha256"],
                "page_sha256": item["page_sha256"], "physical_page": pos}
    except (ValueError, OSError, IndexError, KeyError, AttributeError, TypeError):
        return {**result, "status": "incomplete"}


def admit(candidate, destination, key):
    """Copy only approved editions into a new staging tree. The candidate cannot approve itself."""
    row = catalogue()[key]
    item = json.loads(checked_file(candidate / "proposal.json", 32768))
    if (item.get("status") != "candidate_only" or item.get("authority") is not False or
            any(item.get(a) != row[b] for a, b in (("origin", "url"), ("publisher", "publisher"),
                                                    ("edition", "edition"), ("sha256", "sha256"),
                                                    ("pages", "pages")))):
        raise ValueError("候选身份不符，禁止用候选自报替代审核")
    files = {"original.pdf": row["sha256"], "pages.json": row["text_sha256"]}
    for name, expected in files.items():
        if fingerprint(checked_file(candidate / name)) != expected:
            raise ValueError("来源或预处理文字已变化，需重新核对")
    if destination.exists() or destination.is_symlink():
        raise ValueError("必须提供新的暂存根目录，不可直接替换生效库")
    root = destination.resolve()
    target = root / FOLDER / row["sha256"]
    target.mkdir(parents=True)
    for name in files:
        shutil.copyfile(candidate / name, target / name)
    proof = reopen(root, key)
    if proof["status"] != "page_read":
        raise ValueError("暂存文件复核失败，不能进入工作态")
    return {**proof, "state": "staged_only", "installed": False}


def audit(root):
    rows = catalogue()
    checked = [reopen(root, key, record=rows) for key in rows]
    damaged = [x["id"] for x in checked if x["status"] not in ("page_read", "unavailable")]
    return {"approved": len(rows), "originals": len({x["sha256"] for x in rows.values()}),
            "read": sum(x["status"] == "page_read" for x in checked),
            "missing": [x["id"] for x in checked if x["status"] == "unavailable"],
            "damaged": damaged, "runtime_ocr": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="action", required=True)
    find = sub.add_parser("search", help="查预处理的双语补充区，复核原件摘要")
    find.add_argument("terms",nargs="+")
    find.add_argument("--limit",type=int,default=3)
    build = sub.add_parser("build-search",help="维护时为已核正文创建独立检索文件")
    build.add_argument("--output",required=True,type=Path)
    intake = sub.add_parser("prepare")
    intake.add_argument("file", type=Path)
    for field in ("sha256", "publisher", "edition", "url"):
        intake.add_argument("--" + field, required=True)
    draft = sub.add_parser("propose",help="只读生成待核的工程资料卡")
    draft.add_argument("candidate",type=Path)
    draft.add_argument("--page",type=int,required=True)
    for field in ("sha256","question","claim","boundary"):
        draft.add_argument("--"+field,required=True)
    stage = sub.add_parser("stage")
    stage.add_argument("candidate", type=Path)
    stage.add_argument("--key", required=True)
    for p in (stage, intake):
        p.add_argument("--output", type=Path, required=True)
    sub.add_parser("audit")
    page = sub.add_parser("read")
    page.add_argument("id")
    args = parser.parse_args()
    code = 0
    try:
        if args.action == "search":
            import practice_search
            result=practice_search.lookup(ROOT," ".join(args.terms),args.limit)
            code=1 if result['status']=='index_changed' else 0 if result['results'] and all(
                row['status']=='page_read' for row in result['results']) else 2
        elif args.action == "build-search":
            import practice_search
            result=practice_search.build(ROOT,args.output)
        elif args.action == "prepare":
            result = prepare(args.file, args.output, args.sha256, url=args.url,
                             publisher=args.publisher, edition=args.edition)
        elif args.action == "propose":
            result=propose(args.candidate,args.sha256,args.question,args.page,args.claim,args.boundary)
        elif args.action == "stage":
            result = admit(args.candidate, args.output, args.key)
        elif args.action == "audit":
            result = audit(ROOT)
            code = 1 if result["damaged"] else 2 if result["missing"] else 0
        else:
            result = reopen(ROOT, args.id)
            if result["status"] == "page_read":
                result["local"] = str(FOLDER / result["sha256"] / "original.pdf")
            else:
                code = 2 if result["status"] == "unavailable" else 1
    except (KeyError, OSError, TypeError, ValueError, ImportError, RuntimeError) as error:
        result, code = {"error": str(error), "installed": False}, 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
