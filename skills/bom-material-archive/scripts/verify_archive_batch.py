"""按独立交付清单只读验收整批 V1 物料档案。"""

import argparse
import csv
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path, PureWindowsPath
import re
import subprocess
import sys


ADJACENT_VALIDATOR = Path(__file__).with_name("bom_archive.py")
OUTER_COPPER = re.compile(
    r"(?:^|[/，,；;])\s*外层铜厚\s*[:：]?\s*(\d+(?:\.\d+)?)\s*oz\s*(?=$|[，,；;]|/(?!\s*\d))", re.I
)


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"清单字段重复：{key}")
        result[key] = value
    return result


def expected_files(manifest, root):
    payload = json.loads(manifest.decode("utf-8-sig"), object_pairs_hook=unique_fields)
    # Existing filename arrays remain a simple preflight. Named pairs let
    # the exporter and the batch checker agree even with custom filenames.
    options = {"files": payload} if isinstance(payload, list) else payload
    if not isinstance(options, dict) or set(options) - {"files", "pairs", "sha256"}:
        raise ValueError("清单须为路径数组或包含 files、可选 pairs 和 sha256 的对象")
    names = options.get("files")
    if not isinstance(names, list) or not names or any(not isinstance(name, str) for name in names):
        raise ValueError("交付清单须是非空的 JSON 文件名数组。")

    files = {}
    seen = set()
    for name in names:
        relative = Path(name)
        if (relative.anchor or PureWindowsPath(name).anchor or ".." in relative.parts
                or ".." in PureWindowsPath(name).parts or relative.suffix.lower() != ".csv"):
            raise ValueError(f"清单条目须为交付目录内的相对 CSV 路径：{name}")
        current = root
        for part in relative.parts:
            current /= part
            if current.is_symlink() or (hasattr(current, "is_junction") and current.is_junction()):
                raise ValueError(f"清单条目不能经链接指向其他文件：{name}")
        path = (root / relative).resolve()
        if not path.is_relative_to(root):
            raise ValueError(f"清单条目须为交付目录内的相对 CSV 路径：{name}")
        if path in seen:
            raise ValueError(f"清单中的文件重复：{name}")
        files[name] = path
        seen.add(path)
    pairs = options.get("pairs", [])
    if not isinstance(pairs, list):
        raise ValueError("pairs 须是双表数组")
    paired = set()
    for pair in pairs:
        if (not isinstance(pair, list) or len(pair) != 2
                or any(not isinstance(n, str) or n not in files for n in pair)
                or pair[0] == pair[1] or paired.intersection(pair)):
            raise ValueError("双表须按含 PCB、不含 PCB 的顺序引用两个未重复分配的清单文件")
        paired.update(pair)
    expected_hashes = options.get("sha256")
    if "sha256" in options and (not isinstance(expected_hashes, dict)
            or set(expected_hashes) != set(files)
            or any(not isinstance(v, str) or not re.fullmatch("[a-f0-9]{64}", v)
                   for v in expected_hashes.values())):
        raise ValueError("冻结摘要须逐项覆盖清单文件，使用小写 SHA-256")
    return files, pairs, expected_hashes


def read_template(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        header = next(reader, [])
        if "大类" not in header:
            raise ValueError("V1 模板表头缺少大类。")
        category_column = header.index("大类")
        for row in reader:
            if row[category_column - 1:category_column] != ["大类分类"]:
                continue
            categories = set()
            while len(row) > category_column and (value := row[category_column].strip()):
                categories.add(value)
                row = next(reader, [])
            if not categories:
                raise ValueError("模板标明了大类分类，但没有列出任何允许值。")
            return header, categories
        return header, None


def saved_csv_issues(path, expected_header, categories, copper_facts):
    category_column = expected_header.index("大类")
    copper_by_board = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        if next(reader, []) != expected_header:
            return [{"code": "v1_header_mismatch", "说明": "CSV 表头或列序与 V1 模板不一致"}]
        issues = []
        for row_number, row in enumerate(reader, 2):
            if not any(value.strip() for value in row):
                continue
            if len(row) != len(expected_header):
                issues.append({"row": row_number, "code": "v1_row_width_mismatch"})
                continue
            value = row[category_column].strip()
            if not value:
                issues.append({"row": row_number, "field": "大类", "code": "missing_required_field"})
            elif categories is not None and value not in categories:
                issues.append({"row": row_number, "field": "大类", "code": "category_not_in_project_template",
                               "value": value})
            if value not in {"PCB", "PCBA"}:
                continue
            record = dict(zip(expected_header, row))
            identity = (record["图号"].strip(), record["版本号"].strip())
            if any(item.casefold() in {"", "-", "—", "待核实", "待定", "未知", "n/a"} for item in identity):
                continue
            # Only compare explicit, single values for the same drawing and revision.
            for field in ("规格", "描述"):
                for match in OUTER_COPPER.finditer(record[field]):
                    amount = Decimal(match[1])
                    copper_facts.append((identity, amount, row_number, field))
                    first, origin = copper_by_board.setdefault(identity, (amount, row_number))
                    if first != amount:
                        issues.append({"row": row_number, "field": field, "code": "outer_copper_conflict",
                                       "drawing": identity[0], "revision": identity[1], "other_row": origin,
                                       "other_oz": str(first), "actual_oz": str(amount)})
        return issues


def check_across_tables(copper, checks):
    by_identity = {}
    for name, facts in copper.items():
        for identity, amount, row, field in facts:
            by_identity.setdefault(identity, {}).setdefault(amount, []).append((name, row, field))
    for (drawing, revision), values in by_identity.items():
        if len(values) < 2:
            continue
        sources = {name for locations in values.values() for name, _, _ in locations}
        if len(sources) < 2:
            continue
        locations = [{"文件": name, "row": row, "field": field, "oz": str(oz)}
                     for oz, facts in values.items() for name, row, field in facts]
        issue = {"code": "batch_outer_copper_conflict", "drawing": drawing,
                 "revision": revision, "sources": locations}
        for name in sources:
            checks[name]["通过"] = False
            checks[name].setdefault("跨表问题", []).append(issue)


def check_pairs(files, checks, declared):
    """Matching names in the declared scope designate a flat with/without-PCB pair."""
    by_path = {path: name for name, path in files.items()}
    pairs = [tuple(pair) for pair in declared]
    used = {name for pair in pairs for name in pair}
    for name, path in files.items():
        if not path.stem.endswith("_含PCB"):
            continue
        sibling = path.with_name(path.stem.removesuffix("_含PCB") + "_不含PCB" + path.suffix)
        other = by_path.get(sibling)
        if other is None or (name, other) in pairs:
            continue
        if name in used or other in used:
            raise ValueError("清单显式配对与同名标准双表冲突")
        pairs.append((name, other))
    for name, other in pairs:
        if not checks[name]["通过"] or not checks[other]["通过"]:
            continue
        path, sibling = files[name], files[other]
        with path.open(encoding="utf-8-sig", newline="") as stream:
            full = list(csv.DictReader(stream, strict=True))
        with sibling.open(encoding="utf-8-sig", newline="") as stream:
            parts = list(csv.DictReader(stream, strict=True))
        board_rows = [row for row in full if row["大类"] == "PCB"]
        expected = [row for row in full if row["大类"] != "PCB"]
        issues = []
        if len(board_rows) != 1 or any(row["大类"] == "PCB" for row in parts):
            issues.append({"code": "pair_pcb_membership"})
        if any(row["层级"] != "1" for row in full + parts):
            issues.append({"code": "pair_not_flat"})
        if expected != parts:
            first = next((i for i, (a, b) in enumerate(zip(expected, parts)) if a != b),
                         min(len(expected), len(parts)))
            fields = ([key for key in parts[first] if parts[first][key] != expected[first][key]]
                      if first < min(len(expected), len(parts)) else [])
            issues.append({"code": "pair_component_mismatch", "不含PCB行号": first + 2,
                           "差异列": fields, "应有行数": len(expected), "实际行数": len(parts)})
        if issues:
            for key in (name, other):
                checks[key].update({"通过": False, "双表问题": issues})


def verify_csv(name, path, expected_header, categories, command, copper):
    check = {"文件": name, "通过": False}
    try:
        if not path.is_file():
            return {**check, "问题": "缺少交付文件"}
        check["SHA256"] = sha256(path.read_bytes()).hexdigest()
        facts = []
        issues = saved_csv_issues(path, expected_header, categories, facts)
        if issues:
            check["保存态问题"] = issues
        if any(issue["code"] in {"v1_header_mismatch", "v1_row_width_mismatch"} for issue in issues):
            return check
        copper[name] = facts
        result = subprocess.run(
            [*command, str(path)], capture_output=True, text=True, encoding="utf-8",
            timeout=30, check=False,
        )
        if result.returncode != 0:
            return {**check, "问题": "预检程序运行失败",
                    "预检退出码": result.returncode, "诊断": result.stderr.strip()}
        report = json.loads(result.stdout)
        if not isinstance(report, dict) or report.get("status") != "preview":
            raise ValueError("预检未提供有效的 JSON 结果。")
    except (OSError, ValueError, csv.Error, subprocess.TimeoutExpired) as error:
        return {**check, "问题": str(error)}

    row_count = report.get("rows")
    if type(row_count) is not int or row_count < 1:
        return {**check, "问题": "交付表没有有效数据行"}
    saved_conflict = any(issue.get("code") == "omitted_placeholder" for issue in report.get("issues", []))
    return {**check, "通过": not issues and not saved_conflict and report.get("export_ready") is True,
            "行数": row_count, "预检问题": report.get("issues", [])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="交付目录")
    parser.add_argument("manifest", type=Path, help="UTF-8 JSON 路径数组或 files、pairs、sha256 验收清单")
    parser.add_argument("--validator", type=Path,
                        default=ADJACENT_VALIDATOR,
                        help="现有 bom_archive.py 路径")
    parser.add_argument("--template", type=Path, help="项目原 V1 CSV，若含「大类分类」表则额外检查其枚举")
    parser.add_argument("--category-evidence", type=Path, help="传给现有预检的独立物料分类证据")
    args = parser.parse_args()
    try:
        root = args.root.resolve(strict=True)
        if not root.is_dir():
            raise ValueError("交付目录须为文件夹。")
        validator = args.validator.resolve(strict=True)
        if not validator.is_file():
            raise ValueError("预检程序须为 Python 文件。")
        manifest = args.manifest.read_bytes()
        files, pairs, expected_hashes = expected_files(manifest, root)
        standard = validator.parent.parent / "assets" / "物料档案_模板V1.csv"
        template = args.template.resolve(strict=True) if args.template else standard
        expected_header, categories = read_template(template)
        if args.template and expected_header != read_template(standard)[0]:
            raise ValueError("项目模板须使用标准 V1 表头及列序，才能同时运行 V1 预检。")
        command = [sys.executable, "-B", "-X", "utf8", str(validator), "--profile", "archive", "--details",
                   "--template", str(template)]
        if args.category_evidence:
            command.extend(("--category-evidence", str(args.category_evidence.resolve(strict=True))))
    except (OSError, ValueError, csv.Error) as error:
        print(json.dumps({"通过": False, "配置错误": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2

    copper = {}
    checks = {name: verify_csv(name, path, expected_header, categories, command, copper)
              for name, path in files.items()}
    try:
        check_pairs(files, checks, pairs)
        check_across_tables(copper, checks)
        for name, path in files.items():
            if "SHA256" not in checks[name]:
                continue
            if expected_hashes and checks[name]["SHA256"] != expected_hashes[name]:
                checks[name].update({"通过": False, "冻结问题": "与清单冻结的文件指纹不符"})
            if checks[name]["SHA256"] != sha256(path.read_bytes()).hexdigest():
                checks[name].update({"通过": False, "问题": "验收期间发生变化，请按当前版次重验"})
        if manifest != args.manifest.read_bytes():
            raise ValueError("验收期间交付清单已变动")
    except (OSError, ValueError, csv.Error, KeyError) as error:
        print(json.dumps({"通过": False, "问题": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2
    results = list(checks.values())
    passed = sum(file["通过"] for file in results)
    report = {"通过": passed == len(results), "应交文件数": len(results), "通过文件数": passed,
              "清单SHA256": sha256(manifest).hexdigest(), "已要求逐文件摘要": expected_hashes is not None, "文件": results}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["通过"] else 1


if __name__ == "__main__":
    sys.exit(main())
