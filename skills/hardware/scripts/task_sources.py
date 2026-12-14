"""Resolve local, edition-bound reading hints without changing the engineering rules.

A guide selects evidence to inspect. It never authorizes actions, qualifies parts or
approves an assembly. No original directory, URL or command from a guide is used
to obtain data. A portable installation without this optional catalogue has the
same behavior as before.
"""
import hashlib
import json
import os
import re
import unicodedata

import knowledge

GUIDES = knowledge.DATA / "task-sources.json"
DASHES = str.maketrans("–—‑‐−", "-----")


def _fold(text):
    return unicodedata.normalize("NFKC", text).casefold().translate(DASHES)


def _contains(text, word):
    word = _fold(word).strip()
    if not word:
        return False
    # Do not match NSI1311 in NSI1311-Q1 or TI inside another vendor name.
    if re.search(r"[a-z0-9]", word):
        head = r"(?<![a-z0-9])" if word[0].isascii() and word[0].isalnum() else ""
        tail = r"(?![a-z0-9]|-[a-z0-9])" if word[-1].isascii() and word[-1].isalnum() else ""
        return bool(re.search(head + re.escape(word) + tail, text))
    return word in text


_IGNORED = re.compile(r"(?:无需|未涉及|不涉及|不做|排除|不含|不需要|不查|不讨论|不考虑|不分析|跳过|忽略)[^，,。；;\n]*")
# Parse each reference separately. A comparison may legitimately name two parts.
_GB = re.compile(
    r"(?<![a-z0-9])(?:(?P<prior>(?:19|20)\d{2})\s*年?\s*版\s*的?\s*)?"
    r"(?P<prefix>gb(?:\s*[/_-]\s*t)?[\s_]*)?"
    r"(?P<base>[1-9]\d{3,5})(?:\.(?P<part>\d{1,3}))?(?![a-z0-9]|\.\d)"
    r"(?:(?:\s*[-_(]\s*|\s+)(?P<year>(?:19|20)\d{2})(?!\d))?"
)


def positive_intent(intent):
    return _IGNORED.sub("", intent)


def _query_text(intent, mpns):
    text = _fold("\n".join([positive_intent(intent), *mpns]))
    text = text.replace("德州仪器", " ti ").replace("utd semiconductor", " umw ")
    text = re.sub(r"(?<=\d)\s+(?=层)", "", text)
    text = re.sub(r"(?<=层)\s*改(?:成|为)?\s*(?=\d)", "改", text)
    return re.sub(r"(?<=\d)\s*[.]\s*(?=\d)", ".", text)


def _standard_requests(text):
    return {(m["base"], m["part"], m["year"] or m["prior"]) for m in _GB.finditer(text)
            if m["prefix"] or m["part"] or m["year"] or m["prior"]}


def _standard_match(row, requests):
    """None means unrelated, False excludes a conflicting part or year even for a topic hit."""
    if not requests:
        return None
    match = _GB.match(_fold(row.get("edition") or row.get("title", "")))
    if not match or not match["prefix"]:
        return None
    family = [key for key in requests if key[0] == match["base"]]
    if not family:
        return None
    return any(part == match["part"] and (not year or year == match["year"])
               for _, part, year in family)


def filter_automatic(material, intent, hits, *, mpns=()):
    """Keep automatic leads consistent with named manufacturers and standard editions.

    A title must establish the requested brand for a known name collision. Explicit,
    separate archive searches can still locate an older edition or another vendor.
    """
    if not hits:
        return []
    try:
        rows, _ = _load(material.root)
        if not rows:
            return hits
        text = _query_text(intent, mpns)
        requests = _standard_requests(text)
        families = {}
        for row in rows:
            if not row.get("ambiguity"):
                continue
            vendors, names = families.setdefault(row["ambiguity"], (set(), set()))
            vendors.add(row["manufacturer"])
            names.update(row.get("part_numbers", {}))
            names.update(w for w in row["terms"] if "+" not in w and re.search(r"\d", w))
        guards = []
        for vendors, names in families.values():
            named = {v for v in vendors if _contains(text, v)}
            if named and named != vendors and any(_contains(text, n) for n in names):
                guards.append((named, names))
        keep = []
        for hit in hits:
            title = _fold(hit.get("name", ""))
            if _standard_match({"title": title}, requests) is False:
                continue
            surface = title + "\n" + _fold(hit.get("excerpt", ""))
            if any(any(_contains(surface, n) for n in names) and
                   not any(_contains(title, v) for v in named) for named, names in guards):
                continue
            keep.append(hit)
        return keep
    except (ValueError, OSError, KeyError, TypeError, AttributeError):
        return []


def paired_board(project, text):
    """One PoE report covers two boards. Explicit endpoints outrank shared PHY terminology."""
    pd, pse = "TIDA-010046-PD", "TIDA-010046-PSE"
    if project not in (pd, pse):
        return None
    def any_of(*words):
        return any(_contains(text, word) for word in words)
    family = any_of(pd, pse, "TIDA-010046", "TIDUES1A")
    network = any_of("PoE", "以太网", "PHY", "MDI", "网口", "RJ45", "Ethernet")
    if not family and not network:
        return None
    powered = any_of("受电端", "受电侧", "受电板", "powered device", pd)
    if _contains(text, "PD") and not re.search(r"usb[\s_-]*pd(?![a-z])", text):
        powered = True
    source = any_of("PSE", "供电端", "供电侧", "供电板", "power sourcing equipment", pse)
    if source or powered:
        return powered if project == pd else source
    if family or (network and any_of("差分", "磁件", "磁性器件", "网络变压器", "布线", "布局")):
        return True
    return None


def _priority(row, text):
    if any(_fold(avoid) in text for avoid in row.get("exclude_terms", [])):
        return (0, 0, 0)
    included = paired_board(row.get("project"), text)
    if included is False:
        return (0, 0, 0)
    for part in row.get("part_numbers", []):
        if _contains(text, part):
            return (4, 1, len(part))
    if row.get("id") and _contains(text, row["id"]):
        return (4, 1, 0)
    priority = (2, 1, 1) if included else (0, 0, 0)
    for key in row["terms"]:
        words = [key] if key.endswith("+") else key.split("+")
        if all(_contains(text, word) for word in words):
            exact = any(re.search(r"[A-Za-z].*\d", t) for t in words)
            priority = max(priority, (3 if exact else 2, len(words), len(key)))
    return priority


def _load(root):
    file = knowledge.library_path(root, GUIDES)
    if not file.is_file():
        return [], {}
    block = knowledge.json_v1(file, "rows", list)
    return block["rows"], block.get("packages", {})


def _project_revision(path, expected):
    """Read only simple literal revision parameters, never run project expressions."""
    if path.stat().st_size > 4 * 1024 * 1024:
        return {}
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("项目指纹在读取版本时发生变化")
    text = raw.decode("utf-8-sig", errors="replace")
    fields = {"sch_rev": set(), "pcb_rev": set()}
    for section in re.split(r"(?m)(?=^\[)", text):
        if not re.match(r"(?i)^\[Parameter\d+\]", section):
            continue
        pairs = [line.split("=", 1) for line in section.splitlines() if "=" in line]
        names = {v.strip().casefold() for k, v in pairs if k.strip().casefold() == "name"}
        values = {v.strip() for k, v in pairs if k.strip().casefold() == "value"}
        for key in names.intersection(fields):
            fields[key].update(values if len(names) == 1 and values else {""})
    return {key: next(iter(values)) for key, values in fields.items()
            if len(values) == 1 and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,31}", next(iter(values)))}


def _verify_files(material, package):
    """Check the public project's own member set. Never auto-open an EDA file."""
    result = {"status": "unverified"}
    records = package["documents"]
    project = package["file"]
    if (project not in records or not project.lower().endswith(".prjpcb") or
            not any(f.lower().endswith(".schdoc") for f in records) or
            not any(f.lower().endswith(".pcbdoc") for f in records) or
            package["archive"] in records):
        return result
    expected = {**records, package["archive"]: package["archive_sha256"]}
    base = knowledge.library_path(material.root, knowledge.DATA / "reference-projects")
    for name, digest in expected.items():
        path = knowledge.library_path(material.root, name)
        if not path.is_relative_to(base) or not material.intact(path, digest):
            return {"status": "source_changed_or_missing"}
    fingerprint = hashlib.sha256(json.dumps(expected, sort_keys=True).encode("utf-8")).hexdigest()
    return {"status": "members_verified", "file": project, "members": len(records),
            "manifest_sha256": fingerprint,
            "cad_revision": _project_revision(knowledge.library_path(material.root, project), records[project]),
            "scope": "核对附件与清单摘要。使用前按工程声明重读图板，未执行输出或原生编译。"}


def _page(material, row):
    code, page = row["id"], row["page"]
    doc = material.documents.get(code)
    result = {"id": code, "role": row["role"], "position": page, "topic": row["topic"]}
    if not doc:
        return {**result, "status": "not_installed"}
    if not (isinstance(page, int) and not isinstance(page, bool) and 1 <= page <= (doc.get("pdf_pages") or 0)):
        return {**result, "status": "invalid_locator"}
    if (doc.get("source_sha256") != row["sha256"] or
            ("edition" in row and doc.get("edition") != row["edition"])):
        return {**result, "status": "edition_mismatch"}
    evidence = material.read(row["role"], code, page, row["question"], row["terms"])
    result.update(title=evidence["title"], status=evidence["status"])
    if result["status"] != "page_read":
        return result
    raw = material.pages[(code, str(page))]
    actual = hashlib.sha256(raw["text"].encode("utf-8")).hexdigest()
    if raw.get("pdf_page") != page or raw.get("next_offset") is not None or actual != row["page_sha256"]:
        return {**result, "status": "index_page_mismatch"}
    result.update(sha256=row["sha256"], page_sha256=actual, edition=doc.get("edition"), look_for=row["question"])
    if row.get("visual"):
        result["status"] = "visual_review_needed"
    if row.get("figure"):
        result["figure"] = row["figure"]
    if row.get("rule"):
        result["related_rule"] = row["rule"]
    if row.get("ambiguity"):
        result["identity"] = row["manufacturer"]
        result["identity_note"] = "同名异厂，先确认品牌和完整订购号。"
    if raw.get("printed_page"):
        result["printed_page"] = raw["printed_page"]
    return result


def resolve(material, intent, *, mpns=(), compact=True):
    """Select a small set, reopen each PDF by ID and page, and separate web pointers."""
    try:
        import circuit_methods
        items, packages = _load(material.root)
        # Do not reuse a prior hypothesis when the next question specifies a different device.
        material.reasoning_allowed=False
        material.mechanism=None
        if hasattr(material,"semantic_status"):
            del material.semantic_status
        text = _query_text(intent, mpns)
        excluded = circuit_methods.exclusions(text)
        requests = _standard_requests(text)
        ranked = []
        vendors = {r["manufacturer"] for r in items if r.get("manufacturer")
                   and _contains(text, r["manufacturer"])}
        for row in items:
            if vendors and row.get("manufacturer") and row["manufacturer"] not in vendors:
                continue
            matched_standard = _standard_match(row, requests)
            if matched_standard is False:
                continue
            score = (5, 1, 0) if matched_standard else _priority(row, text)
            # An explicitly named primary may be read for comparison, even though
            # its simplified design equations cannot be applied to this circuit.
            if score[0] and (score[0] >= 3 or not circuit_methods.guide_exclusion(row, excluded)):
                ranked.append((score, row))
        ranked.sort(key=lambda entry: entry[0], reverse=True)
        limit = 3 if compact else 10
        # Exact evidence always wins. Optional local inference only fills an empty
        # engineering search. It never runs on the ordinary part/drawing/calculation paths.
        import mechanism_reasoning as reasoning
        import semantic_library
        semantic = False
        proposed = set()
        eligible = (not semantic_library.direct_task(text) and not reasoning.ADMIN.search(text)
                    and semantic_library.automatic_allowed(text,mpns=mpns,vendors=vendors,standards=requests))
        if eligible and not any(score[0]>=3 for score,_ in ranked):
            material.reasoning_allowed = True
            material.mechanism = reasoning.infer(material, text)
            ranked, proposed = reasoning.attach(material.mechanism,ranked,items,excluded,text)
        if not items:
            return []
        if (eligible and not ranked and os.environ.get("HARDWARE_SEMANTIC", "").casefold() != "off"
                and (material.root / knowledge.DATA / "semantic/ready.json").is_file()):
            import semantic_library
            if (not semantic_library.direct_task(text) and
                    semantic_library.automatic_allowed(text, mpns=mpns, vendors=vendors, standards=requests)):
                try:
                    ranked = semantic_library.guide_candidates(material, text, items, min(limit, 3))
                    semantic = True
                except (ImportError, OSError, ValueError, KeyError, IndexError, TypeError, RuntimeError,
                        AttributeError, OverflowError) as exc:
                    material.semantic_status = {"status": "unavailable", "reason": type(exc).__name__,
                                                "scope": "精确检索可用。请在资料维护时核验索引。"}
        found = []
        for score, row in ranked[:limit]:
            if row.get("source_kind") == "method_note":
                if not row["url"].startswith("https://"):
                    raise ValueError("未核实的外部资料链接")
                found.append({"topic": row["topic"], "title": row["title"], "status": "method_note",
                              "look_for": row["question"], "url": row["url"]})
                continue
            item = _page(material, row)
            if id(row) in proposed:
                item.update(retrieval="mechanism", reference_only=True)
            reason = circuit_methods.guide_exclusion(row, excluded)
            if reason:
                item.update(reference_only=True, scope_conflict=reason)
            if semantic:
                item.update(retrieval="semantic", similarity=round(score, 4), reference_only=True)
            if item["status"] in {"page_read", "visual_review_needed"} and row.get("part_numbers"):
                locators = {part: p for part, p in row["part_numbers"].items() if _contains(text, part)}
                if locators:
                    item["part_locator_hints"] = locators
            if row.get("project") and item["status"] == "page_read":
                item["native_project"] = {"id": row["project"],
                                          **_verify_files(material, packages[row["project"]])}
            found.append(item)
        if (found and getattr(material,'reasoning_allowed',False)
                and not getattr(material,'mechanism',None) and not vendors and not mpns and not requests):
            material.mechanism=reasoning.infer(material,text,found)
        return found
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
        return [{"status": "guide_unavailable", "reason": type(exc).__name__}]


def recheck(material, items):
    """Revisit only bound pages and project members from an existing receipt."""
    missing, changed = [], []
    for row in items:
        if row.get("status") not in ("page_read", "visual_review_needed") or not row.get("page_sha256"):
            continue
        name = f"{row['id']} p.{row['position']}"
        doc = material.documents.get(row["id"])
        if not doc or not doc.get("source_file") or not (material.root / knowledge.INDEX).is_file():
            missing.append("缺少专题资料或索引 " + name)
            continue
        probe = _page(material, {**row, "page": row["position"], "question": row["look_for"], "terms": [],
                                 "visual": row["status"] == "visual_review_needed"})
        if probe.get("status") == "needs_source_check":
            missing.append("无法回读专题原页 " + name)
        elif not probe.get("page_sha256") or probe["status"] != row["status"]:
            changed.append("专题资料版次或原页已变化 " + name)
        native = row.get("native_project", {})
        if native.get("status") != "members_verified":
            continue
        try:
            _, projects = _load(material.root)
            package = projects.get(native["id"])
            if not package:
                missing.append("缺少参考工程目录 " + native["id"])
            elif _verify_files(material, package).get("manifest_sha256") != native["manifest_sha256"]:
                changed.append("参考工程的已核成员变化 " + native["id"])
        except (ValueError, OSError, TypeError, KeyError, AttributeError):
            missing.append("无法核实参考工程 " + name)
    return missing, changed


def inspect_catalogue(material, *, full=False):
    """Audit bindings separately from the older rule + reading-map page count."""
    try:
        rows, packages = _load(material.root)
        if not rows:
            return {}
        from collections import Counter
        states = Counter()
        problems = []
        projects = set()
        for row in rows:
            if not row.get("topic") or not row.get("terms") or not all(
                    isinstance(word, str) and word.strip() for word in row["terms"]):
                problems.append("缺少任务专题或检索词")
            if row.get("source_kind") == "method_note":
                if not row.get("url", "").startswith("https://"):
                    problems.append("导读缺少原站 HTTPS 链接")
                states["method_note"] += 1
                continue
            if not full:
                states["locator_only"] += 1
                continue
            result = _page(material, row)
            status = result["status"]
            for part, index in row.get("part_numbers", {}).items():
                doc = material.documents.get(row["id"])
                if not doc or not (type(index) is int and 1 <= index <= doc.get("pdf_pages", 0)):
                    problems.append("器件身份定位无效 " + part)
                    continue
                material.read(row["role"], row["id"], index, row["question"], [part])
                fragment = material.pages.get((row["id"], str(index)), {})
                if not _contains(_fold(fragment.get("text", "")), part):
                    problems.append("器件订购号与对应原页不符 " + part)
            states[status] += 1
            if status != ("visual_review_needed" if row.get("visual") else "page_read") or not result.get("sha256"):
                problems.append(f"资料定位失效 {row['id']}:{row['page']} {status}")
            if row.get("project"):
                key = row["project"]
                projects.add(key)
                if _verify_files(material, packages[key])["status"] != "members_verified":
                    problems.append("参考工程成员有变化 " + key)
        if full:
            for name, sample in packages.items():
                if "documents" in sample and name not in projects:
                    problems.append("工程缺少原页入口 " + name)
                if "documents" not in sample:
                    file = knowledge.library_path(material.root, sample["archive"])
                    base = knowledge.library_path(material.root, knowledge.DATA / "reference-projects")
                    if not file.is_relative_to(base) or not material.intact(file, sample["archive_sha256"]):
                        problems.append("参考样本有变化 " + name)
        return {"rows": len(rows), "states": dict(states), "projects_checked": len(projects),
                "topics": len({r["topic"] for r in rows}),
                "issues": problems}
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
        return {"issues": ["专项资料导航不可用 " + type(exc).__name__]}
