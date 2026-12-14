"""Optional, offline BGE retrieval. No network, model downloads, OCR or indexing at query time.

The lightweight guide index is separate from the full section index. A semantic hit
suggests a passage to inspect, never a waiver, an authority, or a fitted component.
"""
from __future__ import annotations

import argparse
import array
from collections import Counter
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sys
import time
import unicodedata

import circuit_methods
import knowledge

STORE = knowledge.DATA / "semantic"
MODEL = "Xenova/bge-small-zh-v1.5@75c43b069aac4d136ba6bc1122f995fedcfd2781"
WEIGHTS = {"model_quantized.onnx": "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc",
           "tokenizer.json": "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26"}
DIM = 512
FORMAT = "hardware-semantic-i8-v1"
INSTRUCTION = "为这个句子生成表示以用于检索相关文章："
MAX_BYTES = 64 * 1024 * 1024
CONCEPTS = Path(__file__).resolve().parents[1] / "assets/knowledge-concepts.json"


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def exact_bytes(file, fingerprint, cap=MAX_BYTES):
    if not file.is_file() or file.stat().st_size > cap:
        raise ValueError("离线语义附件缺失或大小超限")
    raw = file.read_bytes()
    if digest(raw) != fingerprint:
        raise ValueError("离线语义附件摘要不符")
    return raw


def catalog_hash(root, name):
    return digest(knowledge.library_path(root, knowledge.DATA / name).read_bytes())


def allowed(doc):
    return (doc and doc.get("source_sha256") and not doc.get("access_status") and
            doc.get("id") != "LIBB509D86FA865A2ED" and
            "confidential" not in doc.get("source_status", "").casefold())


class Encoder:
    """CPU only. No trust_remote_code, dynamic model paths or external weights."""
    def __init__(self, folder):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
        self.np = np
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        model, tokens = [exact_bytes(knowledge.library_path(folder, name), expected)
                         for name, expected in WEIGHTS.items()]
        self.engine = ort.InferenceSession(model, options, providers=["CPUExecutionProvider"])
        self.tokenizer = Tokenizer.from_str(tokens.decode("utf-8"))
        self.tokenizer.enable_truncation(max_length=160)
        self.tokenizer.enable_padding()

    def vectors(self, texts):
        np = self.np
        encoded = [self.tokenizer.encode(text) for text in texts]
        length = max(len(t.ids) for t in encoded)
        for row in encoded:
            row.pad(length)
        inputs = {key: np.asarray([getattr(t, field) for t in encoded], dtype=np.int64)
                  for key, field in (("input_ids", "ids"), ("attention_mask", "attention_mask"),
                                     ("token_type_ids", "type_ids"))}
        x = self.engine.run(["last_hidden_state"], inputs)[0][:, 0]
        norms = np.linalg.norm(x, axis=1, keepdims=True)
        if x.shape != (len(texts), DIM) or not np.all(np.isfinite(norms) & (norms > 0)):
            raise ValueError("编码器输出无效")
        return x / norms

    def encoded(self, texts):
        np = self.np
        x = self.vectors(texts)
        return np.rint(x * (127.0 / np.abs(x).max(axis=1, keepdims=True))).astype("i1")

    def query(self, text):
        return self.vectors([INSTRUCTION + text])[0]


def condensed(value):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value)).strip()


def represent(title, value):
    """One bounded vector per section. Include more than the repeated running header."""
    clean = re.sub(r"(?im)^(?:#{1,6}[ \t]+PDF page \d+|原资料定位 .+|印刷页 .+|"
                   r"该段对应原资料的上述页或章节。|该位置尚无可检索文字，需在资料维护阶段补充。)[ \t]*$", "", value)
    clean = re.sub(r"(?m)^[ \t]*>[ \t]?", "", clean)
    clean = re.sub(r"\[[^]\n]*\]\([^)]+\)|https?://\S+|(?:%[0-9A-Fa-f]{2}){4,}", " ", clean)
    body = condensed(re.sub(r"(?<=[\u3400-\u9fff])[ \t]+(?=[\u3400-\u9fff])", "", clean))
    if len(body) < 22:
        return ""
    if len(body) > 146:
        m = len(body) // 2
        body = body[:75] + " " + body[m - 25:m + 20] + " " + body[-25:]
    return condensed(title)[:22] + " " + body


def vocabulary():
    spec=json.loads(CONCEPTS.read_text(encoding="utf8"))
    raw=spec["objects"]+spec["mechanisms"]
    if len(raw)>63 or not all(1<len(group) and all(isinstance(x,str) and x for x in group) for group in raw):
        raise ValueError("检索概念表不合法")
    return len(spec["objects"]),raw


def concept_patterns(rows):
    def atom(phrase):
        part=unicodedata.normalize("NFKC",phrase).casefold()
        token=re.escape(part)
        if part.isascii() and " " not in part:
            return r"(?<![a-z0-9])"+token+r"(?![a-z0-9])"
        return token
    return [re.compile("|".join(atom(p) for p in row[1:])) for row in rows]


def query_clues(query):
    _,groups=vocabulary()
    normalized=condensed(query).casefold()
    return list(dict.fromkeys(word for row,pattern in zip(groups,concept_patterns(groups))
                              if pattern.search(normalized) for word in row[1:]))


def index_concepts(root, folder, part):
    """Maintenance only. Independently align each full section with its existing vector."""
    docs=knowledge.catalogue(root)
    files_by_name={d["reference_file"]:d for d in docs.values()}
    _,rows=vocabulary()
    patterns=concept_patterns(rows)
    _,mapping=files(folder,"sections",part)
    positions=iter(mapping.splitlines())
    masks=array.array("Q")
    with closing(knowledge.open_index(root)) as db:
        for row in db.execute(knowledge.SECTION_ROWS+" ORDER BY sections.id"):
            doc=files_by_name.get(row["file"])
            if not allowed(doc) or "adi confidential" in row["content"].casefold():
                continue
            if not represent(doc.get("display_title") or doc["title"],row["content"]):
                continue
            loc=knowledge.locators(row)
            expected=[doc["id"],loc["pdf_page"] or row["anchor"],digest(row["content"].encode())]
            if json.loads(next(positions,b"null"))!=expected:
                raise ValueError("预计算对象掩码与向量段次序或原文不一致")
            body=re.sub(r"(?m)^原资料定位 .+$","",row["content"])
            body=condensed(body).casefold()
            masks.append(sum(1<<i for i,pat in enumerate(patterns) if pat.search(body)))
    if len(masks)!=part["rows"] or masks.itemsize!=8:
        raise ValueError("原文掩码长度不一致")
    if sys.byteorder!="little":
        masks.byteswap()
    raw=masks.tobytes()
    (folder/"concepts.u64").write_bytes(raw)
    return {"vocab":digest(CONCEPTS.read_bytes()),"bytes":digest(raw),"count":len(rows)}


def concept_words(folder,meta):
    spec=meta["concepts"]
    data=exact_bytes(knowledge.library_path(folder,"concepts.u64"),spec["bytes"])
    if len(data)!=8*meta["parts"]["sections"]["rows"] or digest(CONCEPTS.read_bytes())!=spec["vocab"]:
        raise ValueError("检索对象索引过期")
    return data


def concept_bonus(folder,meta,query,np):
    doc=np.frombuffer(concept_words(folder,meta),dtype="<u8")
    count,groups=vocabulary()
    obj=mechanism=0
    normalized=condensed(query).casefold()
    for i,pat in enumerate(concept_patterns(groups)):
        if pat.search(normalized):
            if i<count:
                obj |= 1<<i
            else:
                mechanism |= 1<<i
    return ((doc & obj)!=0).astype("f4")*.135 + ((doc & mechanism)!=0).astype("f4")*.045


def section_rows(root, docs, skipped):
    files = {doc["reference_file"]: doc for doc in docs.values()}
    with closing(knowledge.open_index(root)) as db:
        for row in db.execute(knowledge.SECTION_ROWS + " ORDER BY sections.id"):
            doc = files.get(row["file"])
            if not doc:
                continue
            if not allowed(doc) or "adi confidential" in row["content"].casefold():
                skipped["restricted"] += 1
                continue
            body = represent(doc.get("display_title") or doc["title"], row["content"])
            if not body:
                skipped["short"] += 1
                continue
            loc = knowledge.locators(row)
            code = doc["id"]
            yield [code, loc["pdf_page"] or row["anchor"], digest(row["content"].encode())], body


def guide_rows(root, docs, skipped):
    rows = knowledge.json_v1(knowledge.library_path(root, knowledge.DATA / "task-sources.json"), "rows", list)["rows"]
    for n, row in enumerate(rows):
        # Part-specific and controlled references require exact matching, including manufacturer.
        if (not allowed(docs.get(row.get("id"))) or row.get("manufacturer") or row.get("part_numbers")
                or row.get("ambiguity") or row.get("source_kind") or row.get("visual") or
                re.search(r"(?i)\b(?:GB|IEC|ISO|IPC|AEC)[ /\d._-]", row.get("edition", ""))):
            skipped["exact_only"] += 1
            continue
        terms = list(dict.fromkeys(piece for term in row["terms"] for piece in term.split("+") if piece))
        yield [n, "question"], row["question"]
        yield [n, "terms"], " ".join(terms[:12]) + "。" + row["question"]


def build(root, model_dir, dest, *, parts=("sections","guides"), batch=8):
    """An explicit maintenance operation only. Ready manifests are written last."""
    if not 1 <= batch <= 32:
        raise ValueError("批量应在 1 到 32 之间")
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise ValueError("选择新的构建目录，保护正在使用的索引")
    dest.mkdir(parents=True, exist_ok=True)
    for name, expected in WEIGHTS.items():
        (dest / name).write_bytes(exact_bytes(model_dir / name, expected))
    engine = Encoder(dest)
    docs = knowledge.catalogue(root)
    meta = {"format": FORMAT, "model": MODEL, "dim": DIM,
            "manifest": catalog_hash(root, "manifest.json"), "parts": {}}
    for part in parts:
        skipped = Counter()
        source = {"guides": guide_rows, "sections": section_rows}[part]
        items = source(root, docs, skipped)
        rows, text, total, references = [], [], 0, set()
        vectors, mapping = dest / (part+".i8"), dest / (part+".jsonl")
        begin = time.monotonic()
        with vectors.open("xb") as vec, mapping.open("xb") as record:
            def flush():
                vec.write(engine.encoded(text).tobytes())
                for tag in rows:
                    record.write(json.dumps(tag, ensure_ascii=False, separators=(",", ":")).encode()+b"\n")
                rows.clear()
                text.clear()
            for tag, value in items:
                rows.append(tag)
                text.append(value)
                references.add(tag[0])
                total += 1
                if len(rows) == batch:
                    flush()
                if total % 1000 == 0:
                    print(part, total, round(time.monotonic() - begin, 2), flush=True)
            if rows:
                flush()
        if not total:
            raise ValueError("没有可用的原文或查证入口")
        description = {"rows": total, "items": len(references), "excluded": dict(skipped),
                       "matrix": digest(vectors.read_bytes()), "mapping": digest(mapping.read_bytes())}
        if part == "guides":
            description["catalog"] = catalog_hash(root, "task-sources.json")
        meta["parts"][part] = description
    if "sections" in parts:
        meta["concepts"] = index_concepts(root, dest, meta["parts"]["sections"])
    (dest / "ready.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
    return meta


# Both are retrieval heuristics, not engineering thresholds or probabilities.
GUIDE_FLOOR = 0.55
PAGE_FLOOR = 0.57


def info(root, *, verify=False):
    """Inspect a local bundle without importing inference libraries."""
    folder = knowledge.library_path(root, STORE)
    meta_path = folder / "ready.json"
    if not meta_path.is_file():
        return {"status": "not_installed"}
    if meta_path.stat().st_size > 16384:
        raise ValueError("向量目录超出预期大小")
    meta = json.loads(knowledge.library_path(folder, "ready.json").read_text(encoding="utf8"))
    if (meta["format"], meta["model"], meta["dim"]) != (FORMAT, MODEL, DIM):
        raise ValueError("向量版本不一致")
    if meta["manifest"] != catalog_hash(root, "manifest.json"):
        raise ValueError("书目变化，需在入库阶段重建向量")
    for name, part in meta["parts"].items():
        if (name not in {"sections", "guides"} or type(part["rows"]) is not int or
                not 0 < part["rows"] <= MAX_BYTES // DIM):
            raise ValueError("向量目录有误")
        if name == "guides" and part["catalog"] != catalog_hash(root, "task-sources.json"):
            raise ValueError("查证入口已更新，维护后再开启语义补查")
        if verify:
            files(folder, name, part)
    if verify:
        if meta.get("concepts"):
            concept_words(folder,meta)
        for name, sha in WEIGHTS.items():
            exact_bytes(knowledge.library_path(folder, name), sha)
    return {**meta, "status": "verified" if verify else "catalogued"}


def files(folder, name, entry):
    body = exact_bytes(knowledge.library_path(folder, name + ".i8"), entry["matrix"])
    mapping = exact_bytes(knowledge.library_path(folder, name + ".jsonl"), entry["mapping"])
    if len(body) != entry["rows"] * DIM or mapping.count(b"\n") != entry["rows"]:
        raise ValueError("向量与资料定位条目数不一致")
    return body, mapping


def ranked(folder, name, meta, query, limit, text=""):
    import numpy as np
    entry = meta["parts"][name]
    body, mapping = files(folder, name, entry)
    raw = np.frombuffer(body, dtype="i1").reshape((-1, DIM))
    # Avoid large temporary float arrays, threaded BLAS and a persistent vector service.
    scores = np.empty(len(raw), dtype=np.float32)
    for i in range(0, len(raw), 1024):
        x = raw[i:i + 1024].astype(np.float32)
        norms = np.sqrt(np.einsum("ij,ij->i", x, x))
        if np.any(norms == 0):
            raise ValueError("存在无效的零向量")
        scores[i:i + len(x)] = np.einsum("ij,j->i", x, query) / norms
    order = scores
    if name=="sections" and text and meta.get("concepts"):
        # Object first, symptom second. Keep the actual cosine score for reporting.
        order = scores + concept_bonus(folder,meta,text,np)
    best = np.argsort(-order, kind="stable")[:limit]
    records = mapping.splitlines()
    return [(float(scores[i]), json.loads(records[i])) for i in best]


def direct_task(text):
    """Skip only *automatic* fuzzy lookup. Risk checks and explicit reading stay available."""
    text = condensed(text).casefold()
    if re.search(r"功率级|大功率|换流|高压|市电|隔离|光耦|安规|高速|射频|跨层|回流|发热|热瓶颈|"
                 r"过热|温升|漏电|保护|精密|采样|瞬态|上电|掉电|反灌|浪涌|复位|振荡|不稳|抖动|"
                 r"误触发|故障|损坏|失效|烧|异常|尖峰|正式|放行|量产|审查|i2c|smbus|adc|mosfet|"
                 r"pwm|rf\b|esd|emi|emc|[0-9]\s*(?:mhz|ghz)", text):
        return False
    if re.search(r"(?:只查|单查|查一下|核对).{0,15}(?:库存|现货|价格|阶梯价|封装料号)|"
                 r"(?:按|照).{0,6}(?:给定|既定|已定|现有).{0,5}(?:接线|连线|网表).{0,10}(?:出图|画|绘制|重绘)", text):
        return True
    local = re.search(r"指示\s*(?:灯|led)|(?:低速|gpio).{0,12}led|led\s*指示|"
                      r"(?:普通|低速|按键|gpio).{0,6}(?:上拉|下拉|上下拉)|(?:简单|普通|直流)分压", text)
    return bool(local and re.search(r"电阻|限流|阻值|微调|小改|改为|改成|调成|换成|改值|改到|算一下|计算|\d\s*k?ω", text))


def automatic_allowed(text, *, mpns=(), vendors=(), standards=(), min_chars=8):
    # The model is not an identity resolver. Avoid technical file IDs, orders,
    # standards, short lookups and purely negative instructions.
    if any((mpns, vendors, standards)) or len(text.strip()) < min_chars:
        return False
    # File administration has no electrical question. Skip inference for metadata-only work.
    if re.search(r"(?:文件名|文件夹|目录树|页码|页数|文件大小|压缩包|文件路径|命名规则|重命名|文档格式|排版|转为|翻译成|复制文件)", text):
        return False
    return not re.search(r"(?i)(?<![a-z0-9])(?:[a-z]{1,12}[-_]?\d{3,}[a-z0-9./-]*|"
                         r"\d+[a-z]{1,8}\d{2,}[a-z0-9./-]*|"
                         r"(?:gb|gbt|iso|iec|ipc|je[d]?ec|mil|aec|cispr|ul)[/ _.-]*\w*\d+|"
                         r"[a-z]{2,}\d+[a-z]+\d+[a-z0-9_-]*)(?![a-z0-9])", text)


def guide_allowed(row, docs, text):
    import task_sources
    if task_sources.paired_board(row.get("project"), text) is False:
        return False
    return (allowed(docs.get(row.get("id"))) and not any(row.get(k) for k in
            ("manufacturer", "part_numbers", "ambiguity", "source_kind", "visual")) and
            not any(condensed(word).casefold() in text for word in row.get("exclude_terms", ()))
            and not re.search(r"(?i)\b(?:GB|IEC|ISO|IPC|AEC)[ /\d._-]", row.get("edition", "")))


def guide_candidates(material, text, rows, limit):
    """No scoring result can assert a validated page. The caller must reopen it."""
    folder = knowledge.library_path(material.root, STORE)
    meta = info(material.root)
    if "guides" not in meta.get("parts", {}):
        return []
    encoder = Encoder(folder)
    query = encoder.query(text)
    found, seen = [], set()
    excluded = circuit_methods.exclusions(text)
    for score, (n, _) in ranked(folder, "guides", meta, query, 36):
        if score < GUIDE_FLOOR:
            break
        if type(n) is not int or not 0 <= n < len(rows):
            raise ValueError("查证入口位置不正确")
        row = rows[n]
        marker = row.get("id"), row.get("page")
        if (marker in seen or circuit_methods.guide_exclusion(row, excluded)
                or not guide_allowed(row, material.documents, text)):
            continue
        seen.add(marker)
        found.append((score, row))
        if len(found) == limit:
            break
    material.semantic_status = {"status": "candidates" if found else "below_threshold",
                                "count": len(found), "scope": "仅供溯源。不符时按对象、工况、候选机理补查一次原页，先证伪再定因。"}
    # If two mechanisms compete, use the same encoding once to find one independent
    # textbook passage. Keep it outside the chosen sources and all acceptance gates.
    ambiguous = len(found) > 1 and found[0][0]-found[1][0] < .015
    no_guide_with_object = not found and bool(query_clues(text))
    if (ambiguous or no_guide_with_object) and "sections" in meta.get("parts", {}):
        try:
            extra = _passages(material, text, 1, .62, folder, meta, query, books_only=True)
            material.semantic_status["supplementary"] = extra["results"]
            if extra["rejected"]:
                material.semantic_status["rejected"] = extra["rejected"]
        except (ValueError, OSError, TypeError, KeyError, AttributeError):
            material.semantic_status["supplementary_status"] = "index_unavailable"
    return found


def anchors(material, text, limit, *, hints=None):
    """Prefer a checked topical pair, then an exact mechanism from the existing guide index."""
    import engineering_experience as experience
    import task_sources
    terms = task_sources._query_text(text, ())
    if not automatic_allowed(terms, standards=task_sources._standard_requests(terms), min_chars=3):
        return []
    pack = experience.catalog()
    if hints is None:
        hints, _ = task_sources._load(material.root)
    excluded = circuit_methods.exclusions(terms)
    blocked_lessons = {lesson["id"] for lesson in pack["lessons"]
                       if any(study in excluded for study in lesson["studies"])}
    candidates = []
    for rule in pack.get("passages", []):
        if (rule.get("also") in blocked_lessons or not experience.matched(terms, rule["when"]) or
                any(condensed(x).casefold() in terms for x in rule.get("except", []))):
            continue
        chosen = [row for row in hints if rule["guide"] in row.get("terms", [])]
        book = [row for lesson in pack["lessons"] if lesson["id"] == rule.get("also")
                for row in lesson.get("readings", [])]
        candidates.extend(chosen[:1] + book[:1])

    # The full-text entry also accepts a mechanism stated by the user or the engineer.
    # Keep every exact hit subject to the same identity, scope and original-page checks.
    exact = [(task_sources._priority(row, terms), row) for row in hints
             if guide_allowed(row, material.documents, terms)]
    candidates.extend(row for score, row in sorted(exact, key=lambda pair: pair[0], reverse=True)
                      if score[0] > 0)
    pages, seen = [], set()
    for row in candidates:
        if (not guide_allowed(row, material.documents, terms) or
                circuit_methods.guide_exclusion(row, excluded)):
            continue
        key = row["id"], row["page"]
        if key in seen:
            continue
        seen.add(key)
        checked = task_sources._page(material, row)
        if checked.get("status") != "page_read":
            continue
        pages.append({**checked, "retrieval": "verified_guide", "reference_only": True,
                      "excerpt": row["question"], "excerpt_kind": "review_prompt"})
        if len(pages) >= limit:
            break
    return pages


def search(material, text, limit=5, *, floor=PAGE_FLOOR):
    """Explicit deep lookup. Only signed, reopened sections are returned."""
    root = material.root
    folder = knowledge.library_path(root, STORE)
    meta = info(root)
    if "sections" not in meta.get("parts", {}):
        return {"status": "not_installed", "results": []}
    text = condensed(text)
    if not text or not 1 <= limit <= 20:
        raise ValueError("需要查询内容和 1 到 20 条结果")
    import task_sources
    # Command line and workbench share the same identity/edition boundary.
    # A negated topic must not be reintroduced into the vector query.
    text = task_sources._query_text(text, ()).strip()
    records, _ = task_sources._load(root)
    vendors = {row["manufacturer"] for row in records if row.get("manufacturer")
               and task_sources._contains(text, row["manufacturer"])}
    if not automatic_allowed(text, standards=task_sources._standard_requests(text),
                             vendors=vendors, min_chars=3):
        return {"status": "exact_required", "results": [],
                "scope": "请用找原文或 knowledge.py search 按明确料号、厂家、文号和版本核对。"}
    primary = anchors(material, text, min(2, limit), hints=records)
    if len(primary) == limit:
        return {"status": "hints", "results": primary, "rejected": 0,
                "scope": "已由专题原件满足请求条数，未启动向量模型，仍需复核适用性。"}
    encoder = Encoder(folder)
    result = _passages(material, text, limit, floor, folder, meta, encoder.query(text))
    seen = {(r["id"],r["position"]) for r in primary}
    other = [r for r in result["results"] if (r["id"],r["position"]) not in seen]
    result["results"] = (primary + other)[:limit]
    if primary and result["status"]=="no_match":
        result["status"]="hints"
    return result


def _passages(material, text, limit, floor, folder, meta, query, *, books_only=False):
    candidates = ranked(folder, "sections", meta, query, 8 * limit, text)
    clues = query_clues(text) if meta.get("concepts") else []
    results, seen = [], set()
    changed = 0
    for score, (code, locator, content_digest) in candidates:
        if len(results) >= limit:
            break
        if score < floor:
            continue
        doc = material.documents.get(code)
        if not allowed(doc) or (code, locator) in seen:
            continue
        if books_only and (not doc.get("pdf_pages") or doc["pdf_pages"] < 100 or
                           re.search(r"标准|规范|器件手册|数据手册|规格书|目录|datasheet",
                                     doc.get("display_group", "") + doc.get("title", ""), re.I)):
            continue
        seen.add((code, locator))
        reopened = material.read("semantic", code, locator, "查原页及适用范围", [text,*clues])
        original = material.pages.get((code, str(locator)))
        if reopened["status"] in {"outline_only", "restricted", "visual_review_needed"}:
            continue
        if (reopened["status"] != "page_read" or not original or original.get("next_offset") is not None
                or digest(original["text"].encode()) != content_digest
                or (original["pdf_page"] or original["anchor"]) != locator):
            changed += 1
            continue
        results.append({**reopened, "similarity": round(score, 4), "page_sha256": content_digest,
                        "edition": doc.get("edition"), "chapter": original.get("chapter"),
                        "retrieval": "semantic", "reference_only": True})
    return {"status": "verification_gap" if changed else ("hints" if results else "no_match"),
            "rejected": changed, "results": results,
            "scope": "仅供查阅，语义分数不代表真值。数值、版本、料号与图纸须以指定原件和适用工况核准。"}


def main():
    parser = argparse.ArgumentParser(description="仅入库维护时离线预计算，查询不会调用此入口。")
    parser.add_argument("--library", required=True, type=Path)
    parser.add_argument("--model-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--part", action="append", choices=("guides", "sections"))
    args = parser.parse_args()
    print(json.dumps(build(args.library.resolve(), args.model_dir.resolve(), args.output.resolve(),
                           parts=args.part or ("guides", "sections")), ensure_ascii=False))


if __name__ == "__main__":
    main()
