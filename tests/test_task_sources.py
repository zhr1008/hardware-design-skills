"""Exercise the optional field-guide path with synthetic pages and package contents."""

import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "hardware" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import design_flow
import design_realization  # Same specialist paths as the realize command.
import engineering_work
import knowledge
import knowledge_use
import task_sources


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def open_book(root):
    return engineering_work.Library(root)


def run_work(root, intent, *args):
    p = subprocess.run(
        [sys.executable, "-X", "utf8", "-B", str(SCRIPTS / "design_flow.py"),
         *(["--library", str(root)] if root is not None else []), "start", "review", "--work", "--compact", "--intent", intent, *args],
        capture_output=True, encoding="utf-8", timeout=30
    )
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


@pytest.fixture
def guide(tmp_path):
    files, rows = [], []
    for idx, part in enumerate(("TEST123", "TEST123-Q1", "TEST123", "JX2.54-DZ")):
        code = "BOOK" + str(idx)
        source = knowledge.DATA / (code + ".pdf")
        reference = Path("references") / (code + ".md")
        raw = ("synthetic source " + code).encode()
        (tmp_path / source.parent).mkdir(parents=True, exist_ok=True)
        (tmp_path / source).write_bytes(raw)
        text = "## PDF page 1\n\n> 议题核对 " + part + " 端口与供电，先确认版本。\n"
        (tmp_path / reference.parent).mkdir(parents=True, exist_ok=True)
        (tmp_path / reference).write_text(text, encoding="utf-8")
        files.append(dict(id=code, title=code, source_file=source.as_posix(), source_sha256=digest(raw),
                          reference_file=reference.as_posix(), pdf_pages=1, edition="R1"))
        row = dict(id=code, page=1, role="design", topic="si", terms=[part], edition="R1",
                   sha256=digest(raw), question="按原页核引脚及逻辑域")
        if idx in (0, 2):
            row.update(manufacturer=["FirstCo", "NextCo"][idx // 2], ambiguity=part)
        if idx == 1:
            row.update(project="sample", part_numbers={"TEST123-Q1": 1})
        if idx == 3:
            row["visual"] = True
        rows.append(row)
    save(tmp_path / knowledge.DATA / "manifest.json", {"schema_version": 1, "documents": files})
    docs = knowledge.catalogue(tmp_path)
    knowledge.build_index(tmp_path, docs, False)
    for row in rows:
        page = knowledge.read_reference(tmp_path, docs[row["id"]], "1", 0, 24000)
        row["page_sha256"] = digest(page["text"].encode())
    rows.append(dict(source_kind="method_note", topic="library", terms=["白模"],
                     title="查面色", url="https://example.org/guide", question="核对实际面色"))
    members = {}
    folder = knowledge.DATA / "reference-projects"
    (tmp_path / folder).mkdir()
    for suffix in ("PrjPcb", "SchDoc", "PcbDoc", "zip"):
        path = folder / ("reference." + suffix)
        body = ("fixture " + suffix).encode()
        (tmp_path / path).write_bytes(body)
        members[path.as_posix()] = digest(body)
    package = dict(file=next(iter(members)), documents=members, archive=path.as_posix(),
                   archive_sha256=members.pop(path.as_posix()))
    data = dict(schema_version=1, rows=rows, packages={"sample": package})
    save(tmp_path / task_sources.GUIDES, data)
    return tmp_path, data


def test_optional_root_and_non_work_do_not_load_guides(tmp_path, monkeypatch):
    assert task_sources.resolve(open_book(tmp_path), "TEST123") == []
    assert "task_sources" not in run_work(None, "TEST123")["knowledge_screen"]

    def unexpected(*args, **kwargs):
        raise AssertionError("a plain start must not query task sources")

    monkeypatch.setattr(task_sources, "_load", unexpected)
    plain = design_flow.start(None, "review", [], [], intent="普通电阻", compact=True)
    assert "knowledge_screen" not in plain


def test_optional_sources_follow_real_work_command(guide):
    root, _ = guide
    out = run_work(root, "TEST123-Q1 的接口")
    item, = out["knowledge_screen"]["task_sources"]
    assert item["id"] == "BOOK1" and item["status"] == "page_read"
    assert item["part_locator_hints"] == {"TEST123-Q1": 1}
    assert item["native_project"]["status"] == "members_verified"
    assert task_sources.inspect_catalogue(open_book(root), full=True)["issues"] == []
    assert run_work(root, "TEST123-Q1", "--focus", "thermal")["route"][0] == "thermal"


def test_brand_suffix_visual_and_method_are_distinct(guide):
    root, _ = guide
    mat = open_book(root)
    assert {p["identity"] for p in task_sources.resolve(mat, "TEST123")} == {"FirstCo", "NextCo"}
    row, = task_sources.resolve(mat, "NextCo test123")
    assert row["id"] == "BOOK2"
    assert task_sources.resolve(mat, "TEST123-Q2") == []
    assert task_sources.resolve(mat, "不涉及白模，头部探针") == []
    assert task_sources.resolve(mat, "JX2.54-DZ")[0]["status"] == "visual_review_needed"
    note, = task_sources.resolve(mat, "白模")
    assert note["status"] == "method_note" and "sha256" not in note
    assert len(task_sources.resolve(mat, "TEST123 TEST123-Q1 白模 JX2.54-DZ")) == 3


@pytest.mark.parametrize("change,expected", [
    ("pdf", "source_changed_or_missing"), ("edition", "edition_mismatch"),
    ("index", "index_page_mismatch"), ("locator", "invalid_locator"),
])
def test_readback_rejects_changed_bindings(guide, change, expected):
    root, data = guide
    row = data["rows"][1]
    if change == "pdf":
        (root / knowledge.DATA / "BOOK1.pdf").write_bytes(b"unrelated")
    elif change == "index":
        db = sqlite3.connect(root / knowledge.INDEX)
        with db:
            db.execute("UPDATE section_content SET content = '> 其他资料' WHERE id=2")
        db.close()
    elif change == "edition":
        row["edition"] = "R2"
    else:
        row["page"] = 2
    save(root / task_sources.GUIDES, data)
    item, = task_sources.resolve(open_book(root), "TEST123-Q1")
    assert item["status"] == expected and "native_project" not in item
    assert task_sources.inspect_catalogue(open_book(root), full=True)["issues"]


def test_package_integrity_and_receipt_recheck(guide):
    root, data = guide
    work = {"rules": [], "route": []}
    request = {"intent": "白模", "devices": {"U1": {"mpn": "TEST123-Q1"}}}
    use = knowledge_use.receipt(request, work, open_book(root), engineering_work.playbook())
    assert any(p["id"] == "BOOK1" and p["status"] == "page_read" for p in use["page_checks"])
    assert all(p["status"] != "method_note" for p in use["page_checks"])
    record = {"use": use, "source_pages": [], "primary": []}
    assert knowledge_use.recheck_sources(record, root)["status"] == "same"
    pcb = next(p for p in data["packages"]["sample"]["documents"] if p.endswith("PcbDoc"))
    (root / pcb).write_bytes(b"other board")
    row, = task_sources.resolve(open_book(root), "TEST123-Q1")
    assert row["native_project"]["status"] == "source_changed_or_missing"
    assert "file" not in row["native_project"]
    with pytest.raises(knowledge_use.decision.system_contract.ContractConflict, match="参考工程"):
        knowledge_use.recheck_sources(record, root)


def test_recheck_also_binds_visual_page_text(guide):
    root, _ = guide
    old = task_sources.resolve(open_book(root), "JX2.54-DZ")
    db = sqlite3.connect(root / knowledge.INDEX)
    with db:
        db.execute("UPDATE section_content SET content = '> 错图签' WHERE id=4")
    db.close()
    missing, changed = task_sources.recheck(open_book(root), old)
    assert not missing and changed


def test_reject_escape_before_returning_project_path(guide):
    root, data = guide
    data["packages"]["sample"]["archive"] = "../outside.zip"
    save(root / task_sources.GUIDES, data)
    result, = task_sources.resolve(open_book(root), "TEST123-Q1")
    assert result["status"] == "guide_unavailable" and "file" not in result
    assert task_sources.inspect_catalogue(open_book(root), full=True)["issues"]


def test_edition_suffix_does_not_select_another_part_of_a_standard(guide):
    root, data = guide
    data["rows"][0].update(terms=["SPEC 450", "电池+充电"], exclude_terms=["450.", "450-2018"])
    save(root / task_sources.GUIDES, data)
    mat = open_book(root)
    assert task_sources.resolve(mat, "SPEC 450")
    assert not task_sources.resolve(mat, "电池充电 SPEC 450.2—2024")
    assert not task_sources.resolve(mat, "电池充电 SPEC 450—2018")


@pytest.mark.parametrize("text", [
    "未涉及白模，只核对 JX2.54-DZ",
    "不涉及白模，查看 JX2.54-DZ",
])
def test_irrelevant_intent_is_removed_from_both_lookups(guide, text):
    root, _ = guide
    item, = task_sources.resolve(open_book(root), text)
    assert item["id"] == "BOOK3" and "白模" not in task_sources.positive_intent(text)


@pytest.mark.parametrize(("text", "expected"), [
    ("GB 76543—2025", {"BOOK0"}),
    ("GB76543 （2025年版）", {"BOOK0"}),
    ("GB 76543 — 2020 端口热扩散", set()),
    ("按 2020 版 GB 76543 端口热扩散", set()),
    ("GB/T 23456（2015 版）通信", set()),
    ("GB/T 23456 — 2015 通信", set()),
    ("GB/T 23456-2023 与 GB/T 23456.2—2024", {"BOOK1", "method_note"}),
    ("GB/T 23456.2-2024 与 GB/T 23456（2023版）", {"BOOK1", "method_note"}),
    ("C23456-2023", set()),
])
def test_match_standard_parts_and_editions_per_reference(guide, text, expected):
    root, data = guide
    path = root / knowledge.DATA / "manifest.json"
    meta = json.loads(path.read_text(encoding="utf-8"))
    for i, value in enumerate(("GB 76543—2025", "GB/T 23456—2023")):
        meta["documents"][i]["edition"] = value
        data["rows"][i].update(edition=value, terms=["热扩散" if not i else "通信"])
    data["rows"][-1]["title"] = "GB/T 23456.2—2024 · 目录"
    save(path, meta)
    save(root / task_sources.GUIDES, data)
    found = task_sources.resolve(open_book(root), text)
    assert {r.get("id", r["status"]) for r in found} == expected


def test_explicit_vendor_filters_automatic_leads_and_device_field(guide, monkeypatch):
    root, _ = guide
    mat = open_book(root)
    hits = [{"name": name, "excerpt": "TEST123"} for name in
            ("TEST123_FirstCo_R2.pdf", "TEST123_NextCo_R1.pdf", "TEST123-no-source.pdf")]
    assert task_sources.filter_automatic(mat, "NextCo TEST123", hits) == hits[1:2]
    assert task_sources.filter_automatic(mat, "对比 FirstCo 与 NextCo 的 TEST123", hits) == hits
    assert task_sources.filter_automatic(mat, "TEST123", hits) == hits
    assert not task_sources.filter_automatic(mat, "GB 76543—2025", [{"name": "GB76543-2010.pdf"}])
    # Simulate a supplemental search that would supply an obsolete competing vendor.
    monkeypatch.setattr(engineering_work.shelf, "lookup", lambda *a, **kw: hits)
    mat.index.touch()
    request = {"intent": "核输入范围", "devices": {"U1": {"mpn": "TEST123", "brand": "NextCo"}}}
    use = knowledge_use.receipt(request, {"rules": [], "route": []}, mat, engineering_work.playbook())
    assert [t["identity"] for t in use["task_sources"]] == ["NextCo"]
    assert use["additional_leads"]
    assert {t["name"] for t in use["additional_leads"]} == {"TEST123_NextCo_R1.pdf"}
