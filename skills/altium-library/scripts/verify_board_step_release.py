"""Check an Altium board-level STEP release record and its referenced files."""

import argparse
from collections import Counter
from contextlib import redirect_stdout
from hashlib import file_digest, sha256
import json
from pathlib import Path
import sys
import zlib

from check_pin_pad_links import model_groups, step_surface_appearance, unique_payload


def file_hash(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def target(value):
    name, sep, minimum = value.partition("=")
    if (not name.strip() or name.strip() != name or not sep or not minimum.isascii()
            or not minimum.isdecimal() or int(minimum) < 1):
        raise argparse.ArgumentTypeError("目标格式为位号=最少表面颜色数，例如 J1=2。")
    return name, int(minimum)


def local_file(directory, name):
    relative = Path(name)
    if not relative.parts or relative.anchor or ".." in relative.parts:
        raise ValueError("验收材料只能引用当前目录下的文件")
    path = (directory / relative).resolve()
    if not path.is_relative_to(directory) or not path.is_file():
        raise ValueError(f"验收材料须位于验收单目录内且存在：{name}")
    return path


def unique_fields(items):
    fields = {}
    for key, value in items:
        if key in fields:
            raise ValueError(f"验收单字段或位号重复：{key}")
        fields[key] = value
    return fields


def read_board(path, scope):
    from altium_monkey import AltiumPcbDoc

    if path.suffix.lower() != ".pcbdoc":
        raise ValueError("请指定保存的 PcbDoc")
    try:
        with redirect_stdout(sys.stderr):
            board = AltiumPcbDoc.from_file(path)
    except Exception as error:
        raise ValueError(f"无法读回 PCB：{error}") from error
    models = model_groups(board)
    places = {}
    names = [(component.designator or "").strip() for component in board.components]
    for index, name in enumerate(names):
        places.setdefault(name.casefold(), []).append(index)
    if scope is None:
        if not names or "" in names or any(len(indices) != 1 for indices in places.values()):
            raise ValueError("板上无位号、存在空位号或重复位号，不能按位号唯一覆盖全部实例")
        scope = dict.fromkeys(names, 1)
    bodies = {}
    # The second stream can be another projection of the same body.
    for body in (*board.component_bodies, *getattr(board, "shapebased_component_bodies", [])):
        if body.model_id:
            bodies.setdefault(body.component_index, []).append(body)

    payloads = {}
    results = {}
    for name, minimum in scope.items():
        matches = places.get(name.casefold(), [])
        if len(matches) != 1:
            results[name] = {"状态": "未验", "原因": f"PCB 中匹配到 {len(matches)} 个实例"}
            continue
        try:
            results[name] = inspect_instance(board, bodies.get(matches[0], []), models, payloads, minimum)
        except (ValueError, RuntimeError, zlib.error) as error:
            results[name] = {"状态": "未验", "原因": str(error)}
    return results


def inspect_instance(board, bodies, models, payloads, minimum):
    refs = {}
    for body in bodies:
        if not body.model_is_embedded:
            raise ValueError("存在外链模型，需要另核实际引用")
        ref = body.model_id.casefold()
        refs[ref] = refs.get(ref, False) or body.body_override_color
    if len(refs) != 1:
        raise ValueError(f"存在 {len(refs)} 个不同的模型引用，须逐体核验")
    ref, override = next(iter(refs.items()))
    matches = models.get(ref, [])
    if not matches or not all(model.payload_available for model in matches):
        raise ValueError(f"无法读取实际嵌件 {ref}")
    if ref not in payloads:
        # A board can store a copy per placed component under a common model ID.
        # Reuse it only after confirming all copies carry the exact same content.
        data = unique_payload(board, matches)
        if not (data.lstrip().startswith(b"ISO-10303-21;") and data.rstrip().endswith(b"END-ISO-10303-21;")):
            raise ValueError("没有可解析的 STEP 嵌件")
        try:
            appearance_data = step_surface_appearance(data)
        except ValueError as error:
            payloads[ref] = (sha256(data).hexdigest(), str(error))
        else:
            payloads[ref] = (sha256(data).hexdigest(), appearance_data)
    digest, appearance_data = payloads[ref]
    model = matches[0]
    if isinstance(appearance_data, str):
        return {"状态": "未验", "SHA256": digest, "模型引用": model.id, "关闭覆盖色": not override,
                "原因": "复杂样式或异常数据需要 CAD 核实：" + appearance_data}
    palette, coverage = appearance_data
    if coverage is None:
        return {"状态": "未验", "SHA256": digest, "模型引用": model.id, "关闭覆盖色": not override,
                "原因": "没有可追踪到实体的受支持面定义，需在 CAD 中检查几何或文件完整性"}
    count = len(palette)
    appearance = ("未识别到面色" if not palette else "仅显式白色" if palette == {(1, 1, 1)}
                  else "单色" if count == 1 else "分色")
    notes = {"可追踪面定义": coverage[0], "未确认面色的面定义": coverage[1]}
    if count and coverage[1]:
        notes["需复核"] = "存在局部未确认面色，重开同一嵌件核实所需分色区域"
    return {"状态": "通过" if count >= minimum and not override and model.is_embedded else "失败",
            **notes,
            "表面着色": appearance, "表面RGB": sorted(palette),
            "模型嵌入标记": model.is_embedded, "模型引用": model.id, "表面颜色数": count,
            "最少颜色数": minimum, "关闭覆盖色": not override, "SHA256": digest}


def compare_source(path, actual):
    payload = path.read_bytes()
    if not (payload.lstrip().startswith(b"ISO-10303-21;") and payload.rstrip().endswith(b"END-ISO-10303-21;")):
        raise ValueError("对照原件不是完整的 STEP")
    palette, coverage = step_surface_appearance(payload)
    if coverage is None:
        raise ValueError("无法从对照原件解析有效面定义，不能据此推断丢色")
    digest = sha256(payload).hexdigest()
    same = digest == actual["SHA256"] if actual.get("SHA256") else None
    if "表面颜色数" not in actual:
        action = "先解决板上引用或解析缺口，不推断丢色"
    elif not actual["关闭覆盖色"]:
        action = "核实该位号的覆盖色及目标外观"
    elif same:
        action = "核原生视口和导出设置" if palette else "核上游原件是否有色及独立 CAD 读回"
    elif len(palette) > actual["表面颜色数"]:
        action = "嵌件较对照件少色，核换源、调姿导出、库嵌入与板上更新"
    else:
        action = "两份载荷不同，核几何、表面分配和派生记录"
    return {"原件SHA256": digest, "原件颜色数": len(palette), "载荷相同": same, "下一步": action}


def inventory_summary(actual):
    counts = Counter(item["状态"] for item in actual.values())
    groups = {}
    for ref, item in actual.items():
        if item["状态"] == "通过" and not item.get("需复核") and item.get("表面着色") != "仅显式白色":
            continue
        key = (item["状态"], item.get("原因") or item.get("需复核") or item.get("表面着色"),
               item.get("SHA256"), item.get("关闭覆盖色"))
        groups.setdefault(key, []).append(ref)
    return {"目标数": len(actual), "色数及嵌入检查": dict(counts),
            "分组复核": [{"状态": state, "观察": reason, "嵌件SHA256": digest, "关闭覆盖色": override, "位号": refs}
                        for (state, reason, digest, override), refs in groups.items()]}


def inspect_view(record, label, source_hash, directory):
    status = record["状态"]
    if status not in {"通过", "未验", "失败"}:
        raise ValueError(f"{label} 状态须为通过、未验或失败。")
    if status != "通过":
        return {"状态": status, "原因": record.get("原因", "实际显示检查尚未通过")}
    evidence = local_file(directory, record["证据"])
    if record["产物SHA256"] != source_hash:
        raise ValueError(f"{label} 与本次核验产物版本不一致。")
    if (not evidence.stat().st_size or record["证据SHA256"] == source_hash
            or file_hash(evidence) != record["证据SHA256"]):
        raise ValueError(f"{label} 的证据为空或已变动。")
    return {"状态": status, "证据": record["证据"]}


def inspect_model(record, actual, board_hash, directory):
    if actual["状态"] == "未验":
        return actual
    if (record["提取自PCB SHA256"] != board_hash or
            record["模型引用"].casefold() != actual["模型引用"].casefold()):
        raise ValueError("提取记录须指向该 PCB 保存版和该位号的实际模型引用。")
    model = local_file(directory, record["提取文件"])
    if record["SHA256"] != actual["SHA256"] or file_hash(model) != actual["SHA256"]:
        raise ValueError("提取的 STEP、实际 PCB 嵌件和验收单的文件指纹不符。")
    if record["关闭覆盖色"] is not actual["关闭覆盖色"]:
        raise ValueError("覆盖色声明与保存版 PCB 不符")
    return actual


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", type=Path, help="保存后的正式 PcbDoc")
    parser.add_argument("receipt", type=Path, nargs="?", help="从实际使用入口填好的 UTF-8 JSON 验收单")
    parser.add_argument("--inventory", action="store_true", help="仅查板上嵌件，不能代替外观放行")
    parser.add_argument("--step", type=Path, help="本次交付整板 STEP 时提供该文件")
    targets = parser.add_mutually_exclusive_group(required=True)
    targets.add_argument("--target", action="append", type=target, help="从本次交付范围独立列出位号及颜色下限")
    targets.add_argument("--all-placed", action="store_true", help="从 PCB 枚举全部放置件，按至少一色筛查")
    parser.add_argument("--summary", action="store_true", help="盘点时只返回统计和分组复核位置")
    parser.add_argument("--source-step", type=Path, help="单个位号盘点时对照独立取得的 STEP")
    args = parser.parse_args()
    scope = dict(args.target) if args.target else None
    if scope and len({ref.casefold() for ref in scope}) != len(args.target):
        parser.error("目标位号重复。")
    if not args.inventory and (args.all_placed or args.summary or args.source_step):
        parser.error("全板筛查、汇总和源件比对仅用于盘点。外观验收须独立声明目标和下限。")
    if args.source_step and (not scope or len(scope) != 1):
        parser.error("源件比对只接受一个明确位号")
    if args.inventory == bool(args.receipt) or (args.inventory and args.step):
        parser.error("选择 --inventory 或提供验收单；整板 STEP 需配验收单")
    try:
        board_hash = file_hash(args.board)
        actual = read_board(args.board, scope)
        if file_hash(args.board) != board_hash:
            raise ValueError("PCB 在读回时发生变化")
        if args.inventory:
            states = {item["状态"] for item in actual.values()}
            report = {"范围": "保存态嵌件", "PCB SHA256": board_hash, "外观放行": "未验",
                      **inventory_summary(actual)}
            if not args.summary:
                report["位号"] = actual
            if args.source_step:
                name = next(iter(scope))
                report["原件对照"] = {"目标": name, **compare_source(args.source_step, actual[name])}
            print(json.dumps(report, ensure_ascii=False, indent=2))
            if "失败" in states:
                return 1
            return 2 if "未验" in states else 0
        root = args.receipt.resolve(strict=True).parent
        receipt = json.loads(args.receipt.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_fields)
        step_hash = file_hash(args.step) if args.step else None
        if args.step:
            with args.step.open("rb") as stream:
                if not stream.read(100).lstrip().startswith(b"ISO-10303-21;"):
                    raise ValueError("整板 STEP 格式无效")
                stream.seek(max(0, args.step.stat().st_size - 128))
                if not stream.read().rstrip().endswith(b"END-ISO-10303-21;"):
                    raise ValueError("整板 STEP 文件截断")
        if receipt["PCB SHA256"] != board_hash or receipt.get("整板STEP SHA256") != step_hash:
            raise ValueError("PCB 或整板 STEP 与验收单中的版本指纹不一致。")
        models = receipt["位号"]
        if set(models) != set(scope):
            raise ValueError(f"验收单位号与交付范围不一致，缺少 {sorted(scope.keys() - models.keys())}，多出 {sorted(models.keys() - scope.keys())}。")
        views = {"原生视口": inspect_view(receipt["原生视口"], "原生视口", board_hash, root)}
        if step_hash:
            views["整板STEP重开"] = inspect_view(receipt["整板STEP重开"], "整板 STEP 重开", step_hash, root)
        colors = {name: inspect_model(models[name], actual[name], board_hash, root) for name in scope}
    except (KeyError, OSError, TypeError, ValueError, AttributeError, ImportError, RuntimeError, zlib.error) as error:
        print(json.dumps({"通过": False, "错误": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2
    passed = all(item["状态"] == "通过" for item in (*views.values(), *colors.values()))
    print(json.dumps({"通过": passed, "PCB SHA256": board_hash, "整板STEP SHA256": step_hash,
                      "位号": colors, **views}, ensure_ascii=False, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
