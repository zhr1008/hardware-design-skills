import csv
import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills/bom-material-archive/scripts/bom_archive.py"
COMPONENT = {"名称": "贴片电阻", "型号": "DEMO-R", "规格": "10kΩ", "品牌": "示例品牌", "封装": "0603",
             "大类": "电子元器件", "位号": "R1", "数量": "1", "层级": "2", "供应商": "示例渠道", "状态": "启动"}
BOARD = {"名称": "印制板", "型号": "DEMO-PB", "规格": "50 x 30 mm / 2 层", "大类": "PCB",
         "数量": "1", "层级": "1", "状态": "启用"}
SPACER = {"名称": "铜柱", "型号": "DEMO-SPACER", "规格": "M3 × 10 mm", "品牌": "示例品牌",
          "大类": "标准紧固件", "位号": "H1", "数量": "1", "层级": "2", "状态": "启用"}
COLUMNS = tuple(dict.fromkeys((*COMPONENT, *BOARD, *SPACER, "图号", "DNP")))


def write_source(root, rows):
    source = root / "源表.csv"
    with source.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    return source


def run(source, *arguments, code=0):
    result = subprocess.run([sys.executable, "-X", "utf8", "-B", str(SCRIPT), str(source), *map(str, arguments)],
                            capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == code, result.stdout + result.stderr
    return json.loads(result.stderr if code else result.stdout)


def read_rows(path):
    raw = path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    assert raw.count(b"\r\n") == raw.count(b"\n")
    with path.open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def test_import_preserves_source_hierarchy_quantity_and_channel(tmp_path):
    source = write_source(tmp_path, [BOARD, COMPONENT, SPACER | {"层级": "3", "数量": "2"}])
    before = source.read_bytes()
    output = tmp_path / "导入_含PCB.csv"
    report = run(source, "--profile", "bom-import", "--output", output)
    assert report["export_ready"]
    assert [(row["层级"], row["数量"]) for row in read_rows(output)] == [("1", "1"), ("2", "1"), ("3", "2")]
    assert read_rows(output)[1]["供应商"] == "示例渠道"
    assert not (tmp_path / "导入_不含PCB.csv").exists()
    assert source.read_bytes() == before


def test_exact_category_source_rejects_wrong_legal_class(tmp_path):
    facts = tmp_path / "分类依据.json"
    facts.write_text(json.dumps({"reviewed": True, "materials": [{"mpn": SPACER["型号"], "brand": SPACER["品牌"],
                                                                "category": SPACER["大类"], "source": "例行采购证据"}]},
                               ensure_ascii=False), encoding="utf-8")
    source = write_source(tmp_path, [BOARD, SPACER])
    valid = tmp_path / "有效.csv"
    run(source, "--category-evidence", facts, "--output", valid)
    assert read_rows(valid)[1]["大类"] == "标准紧固件"
    output = tmp_path / "被拦截.csv"
    for value, issue in (("外协结构件", "v1_material_category_conflict"),
                         ("结构件", "invalid_v1_material_category"), ("", "invalid_v1_material_category")):
        source = write_source(tmp_path, [BOARD, SPACER | {"大类": value}])
        preview = run(source, "--category-evidence", facts)
        assert not preview["export_ready"]
        report = run(source, "--category-evidence", facts, "--output", output, code=2)
        assert {(item["row"], item["code"]) for item in report["issues"]} == {(3, issue)}
        assert not output.exists()


def test_import_blocks_unproven_fields_and_broken_hierarchy(tmp_path):
    source = write_source(tmp_path, [BOARD, COMPONENT | {"规格": "", "封装": "", "位号": "", "数量": "abc",
                                                         "层级": "3", "状态": ""},
                                     SPACER | {"数量": "", "大类": "外协结构件", "图号": "DEMO-DWG-01"}])
    output = tmp_path / "bad.csv"
    report = run(source, "--profile", "bom-import", "--output", output, code=2)
    assert {(item["row"], item["field"], item["code"]) for item in report["issues"]} == {
        (3, "规格", "missing_required_field"), (3, "封装", "missing_required_field"),
        (3, "位号", "missing_required_field"), (3, "状态", "missing_required_field"),
        (3, "数量", "invalid_quantity"), (3, "层级", "hierarchy_gap"),
        (4, "数量", "invalid_quantity"), (4, "型号", "drawing_model_conflict"),
    }
    assert not output.exists()


def test_pair_requires_real_board_spec_and_no_clobber(tmp_path):
    source = write_source(tmp_path, [COMPONENT])
    output = tmp_path / "档案_含PCB.csv"
    sibling = tmp_path / "档案_不含PCB.csv"
    missing = run(source, "--pcb-model", BOARD["型号"], "--output", output, code=2)
    assert [(item["row"], item["field"]) for item in missing["issues"]] == [("PCB", "规格")]
    options = ("--pcb-model", BOARD["型号"], "--pcb-spec", BOARD["规格"], "--output", output)
    sibling.write_bytes(b"keep")
    run(source, *options, code=2)
    assert not output.exists()
    assert sibling.read_bytes() == b"keep"
    sibling.unlink()
    report = run(source, *options)
    assert report["profile"] == "archive-pair"
    rows = read_rows(output)
    assert rows[0]["型号"] == "DEMO-PB-PCB"
    assert rows[0]["规格"] == BOARD["规格"]
    assert rows[1]["层级"] == "1"
    assert rows[1:] == read_rows(sibling)


def test_routed_batch_checks_saved_pair_and_required_appendix(tmp_path):
    tool = ROOT / "skills/hardware/scripts/hardware_tool.py"
    source = write_source(tmp_path, [BOARD, COMPONENT])
    board = tmp_path / "物料_含PCB.csv"
    parts = tmp_path / "物料_不含PCB.csv"
    manifest = tmp_path / "交付清单.json"
    prefix = [sys.executable, "-B", "-X", "utf8", str(tool)]

    def batch(files, expected):
        manifest.write_text(json.dumps(files, ensure_ascii=False), encoding="utf-8")
        result = subprocess.run([*prefix, "bom-batch-check", str(manifest), "--root", str(tmp_path)],
                                capture_output=True, encoding="utf-8")
        assert result.returncode == expected, result.stdout + result.stderr
        return json.loads(result.stdout or result.stderr)

    command = ["bom-archive", str(source), "--profile", "archive-pair", "--output", str(board)]
    plan = json.loads(subprocess.check_output([*prefix, "--plan", *command], encoding="utf-8"))
    assert plan["outputs"] == [str(board), str(parts)]
    subprocess.run([*prefix, *command], check=True, capture_output=True)
    files = [board.name, parts.name]
    assert batch(files, 0)["通过文件数"] == 2
    from hashlib import sha256
    full, pick = tmp_path / "甲.csv", tmp_path / "乙.csv"
    full.write_bytes(board.read_bytes())
    pick.write_bytes(parts.read_bytes())
    names = [full.name, pick.name]
    locked = {"files": names, "pairs": [names],
              "sha256": {p.name: sha256(p.read_bytes()).hexdigest() for p in (full, pick)}}
    assert batch(locked, 0)["已要求逐文件摘要"]
    assert "配置错误" in batch({**locked, "pairs": [names, names]}, 2)
    pick.write_bytes(pick.read_bytes().replace(b"DEMO-R", b"DEMO-Z"))
    failed = batch(locked, 1)["文件"]
    assert "冻结问题" in failed[1] and failed[0]["双表问题"][0]["code"] == "pair_component_mismatch"
    full.write_bytes(full.read_bytes().replace(b"DEMO-R", b"DEMO-Z"))
    assert all("冻结问题" in item for item in batch(locked, 1)["文件"])
    assert batch([*files, "附表.csv"], 1)["文件"][-1]["问题"] == "缺少交付文件"
    assert "重复" in batch([*files, parts.name], 2)["配置错误"]
    original = parts.read_bytes()
    parts.write_bytes(original.replace(b"0603", b"603"))
    assert batch(files, 1)["文件"][1]["预检问题"][0]["code"] == "package_padding_unknown"
    parts.write_bytes(original.replace(b"DEMO-R", b"DEMO-B"))
    mismatch = batch(files, 1)["文件"][1]["双表问题"][0]
    assert mismatch["code"] == "pair_component_mismatch" and mismatch["差异列"] == ["型号"]
    board.write_bytes(original)
    assert batch(files, 1)["文件"][0]["双表问题"][0]["code"] == "pair_pcb_membership"


def test_batch_compares_explicit_outer_copper_for_same_drawing_and_revision(tmp_path):
    validator = SCRIPT.with_name("verify_archive_batch.py")
    template = SCRIPT.parents[1] / "assets/物料档案_模板V1.csv"
    with template.open(encoding="utf-8-sig", newline="") as source:
        header = next(csv.reader(source))
    manifest = tmp_path / "batch.json"
    table = tmp_path / "PCB附表.csv"
    manifest.write_text(json.dumps([table.name]), encoding="utf-8")
    bare = BOARD | {"图号": "DEMO-PB", "版本号": "V1", "描述": "外层铜厚1oz/喷锡"}
    assembly = bare | {"型号": "DEMO-PB-PCBA", "大类": "PCBA", "品牌": "示例", "名称": "板组件"}
    for revision, copper, status in [("V1", "1.0 OZ", 0), ("V2", "2oz", 0), ("V1", "2oz", 1)]:
        with table.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.DictWriter(stream, fieldnames=header)
            writer.writeheader()
            writer.writerows([bare, assembly | {"版本号": revision, "描述": "外层铜厚：" + copper}])
        run_batch = subprocess.run([sys.executable, "-B", "-X", "utf8", str(validator), str(tmp_path), str(manifest)],
                                   capture_output=True, encoding="utf-8")
        assert run_batch.returncode == status, run_batch.stderr + run_batch.stdout
        if status:
            issue, = json.loads(run_batch.stdout)["文件"][0]["保存态问题"]
            assert (issue["code"], issue["other_row"], issue["row"]) == ("outer_copper_conflict", 2, 3)
    other = tmp_path / "装配清单.csv"
    manifest.write_text(json.dumps([table.name, other.name]), encoding="utf8")
    for rev, expected in [("V1", 1), ("V2", 0)]:
        for target, record in [(table, bare), (other, assembly | {"版本号": rev, "描述": "外层铜厚2oz"})]:
            with target.open("w", newline="", encoding="utf-8-sig") as stream:
                writer = csv.DictWriter(stream, fieldnames=header)
                writer.writeheader()
                writer.writerow(record)
        result = subprocess.run([sys.executable, "-B", "-X", "utf8", str(validator), str(tmp_path), str(manifest)],
                                capture_output=True, encoding="utf8")
        assert result.returncode == expected
        if expected == 1:
            files = json.loads(result.stdout)["文件"]
            assert all(row["跨表问题"][0]["code"] == "batch_outer_copper_conflict" for row in files)


def test_lost_zero_and_conflicting_code_do_not_export(tmp_path):
    for package in ("603", " 805 "):
        source = write_source(tmp_path, [COMPONENT | {"封装": package}])
        assert run(source)["export_ready"] is False
        run(source, "--output", tmp_path / "unsafe.csv", code=2)
        assert not (tmp_path / "unsafe.csv").exists()
    facts = tmp_path / "evidence.json"
    facts.write_text(json.dumps({"reviewed": True, "parts": [{
        "mpn": "DEMO-R", "brand": "示例品牌", "package": "0603",
        "lcsc_code": "C900000001", "product_url": "https://item.szlcsc.com/900000001.html",
    }]}), encoding="utf-8")
    path = tmp_path / "冲突.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as out:
        row = COMPONENT | {"供应商": "立创商城", "MPN料号": "C900000002"}
        writer = csv.DictWriter(out, fieldnames=row.keys())
        writer.writeheader()
        writer.writerow(row)
    report = run(path, "--evidence", facts)
    assert not report["export_ready"] and report["issue_counts"]["existing_part_conflict"] == 1
