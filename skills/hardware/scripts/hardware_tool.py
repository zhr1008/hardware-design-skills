"""运行已经登记的硬件批处理。各专项负责解析、生成和读回。"""

import argparse
from importlib.util import find_spec
import json
import os
from pathlib import Path
import stat
import subprocess
import sys


SKILLS = Path(__file__).absolute().parents[2]
TOOLS = {
    "wiring-label-check": (
        "L0", "比对接线图读回的导线属性、线形及标注外框",
        "hardware/scripts/check_wiring_labels.py",
    ),
    "ad-saved": (
        "L0", "盘点保存的 Altium 工程、原理图、PCB 或接线图",
        "altium-schematic-review/scripts/inspect_saved_project.py",
    ),
    "bom-archive": (
        "L0/L2", "物料档案批量预检或生成 CSV",
        "bom-material-archive/scripts/bom_archive.py",
    ),
    "bom-batch-check": (
        "L0", "用独立清单复核 V1 主表、附表及含／不含 PCB 双表",
        "bom-material-archive/scripts/verify_archive_batch.py",
    ),
    "library-link-check": (
        "L0", "从保存库核对符号、当前封装、逐脚映射及可选 STEP",
        "altium-library/scripts/check_pin_pad_links.py",
    ),
    "board-step-check": (
        "L0", "核对已保存 PCB 位号、实际嵌件和整板外观验收单",
        "altium-library/scripts/verify_board_step_release.py",
    ),
    "selection-export": (
        "L2", "把选型 JSON 转成底稿、HTML 或按需 Excel",
        "component-sourcing/scripts/render_ad_selection.py",
    ),
    "sourcing-lock-check": (
        "L0", "检查采购资格表字段、数量和证据时间",
        "qualify-pcba-sourcing/scripts/validate_sourcing_lock.py",
    ),
    "release-check": (
        "L0", "检查冻结制造包清单、版次、文件尺寸和哈希",
        "release-pcba-fabrication/scripts/validate_release_manifest.py",
    ),
    "assembly-check": (
        "L0", "核对 BOM 与 CPL 的位号、装配面、坐标和角度字段",
        "release-pcba-fabrication/scripts/check_assembly.py",
    ),
    "kicad-report-check": (
        "L0", "读取已有 KiCad ERC/DRC JSON 的问题、排除和覆盖范围",
        "pcb-layout-review/scripts/check_kicad_report.py",
    ),
    "kicad-native-check": (
        "L2", "在隔离副本运行 KiCad ERC 或 DRC 并保存报告",
        "pcb-layout-review/scripts/run_kicad_checks.py",
    ),
    "spice-run": (
        "L2", "用 ngspice 后台运行已核对的网表并验证约定量测",
        "design-and-review-circuit/scripts/run_spice.py",
    ),
    "bench-check": (
        "L0", "按明确的验收限值核对已有测量 CSV",
        "hardware-design-review/scripts/check_bench_results.py",
    ),
}
SINGLE_AD = "component-sourcing/scripts/inspect_saved.py"


def local_file(value, *, input_file=True, directory=False):
    path = Path(os.path.abspath(value))
    if os.name == "nt":
        from ctypes import windll

        if path.drive.startswith("\\\\") or windll.kernel32.GetDriveTypeW(path.anchor) == 4:
            raise ValueError(f"固定离线入口需要本机文件，请使用本地副本，当前为网络盘或 UNC：{path}")
        if any(":" in name or name.rstrip(" .") != name or Path(name).is_reserved()
               for name in path.parts[1:]):
            raise ValueError(f"请使用普通 Windows 文件路径：{path}")

    current = Path(path.anchor)
    for part in path.parts[1:]:
        current /= part
        try:
            info = current.lstat()
        except FileNotFoundError:
            if not input_file:
                break
            raise ValueError(f"找不到输入文件：{path}") from None
        if stat.S_ISLNK(info.st_mode) or (
            getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        ):
            raise ValueError(f"路径含符号链接或 Windows 重解析点：{current}")
        if directory and current == path and not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"目标不是交付目录：{path}")
        if current == path and not directory and not stat.S_ISREG(info.st_mode):
            raise ValueError(f"目标不是普通文件：{path}")
        if current != path and not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"路径中间项不是目录：{current}")
    if path == path.parent:
        raise ValueError(f"目标不是普通文件：{path}")
    return path


def output_path(value, extension):
    target = Path(value)
    if target.suffix.lower() != extension:
        raise ValueError(f"输出路径请使用 {extension}：{target}")
    return local_file(target, input_file=False)


def make_parser():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--plan", action="store_true", help="只显示本次范围和级别，跳过执行")
    commands = parser.add_subparsers(dest="tool", required=True)
    listing = commands.add_parser("list", help="列出固定入口", allow_abbrev=False)
    listing.add_argument("--json", action="store_true", help="输出工具目录 JSON")
    parsers = {}
    for name, (level, purpose, _) in TOOLS.items():
        parsers[name] = commands.add_parser(name, help=f"{level} {purpose}", allow_abbrev=False)
        parsers[name].add_argument("input", help="本轮要处理的本地文件")

    ad = parsers["ad-saved"]
    ad.add_argument("--require-open-end-plan", action="store_true", help="核对 WirDoc 空端及裁线处置")
    ad.add_argument("--legacy-encoding", help="按项目证据指定 WirDoc 旧字段编码，例如 gbk")
    ad.add_argument("--summary", action="store_true", help="WirDoc 只显示范围、统计和异常")
    ad.add_argument("--baseline", help="仅对 WirDoc 核对属性修改前的同版接点")
    ad.add_argument("--expected-wires", help="仅对 WirDoc 核对独立导线清单 JSON")
    ad.add_argument("--placement", action="store_true", help="从单张 SchDoc 读实例来源和全部封装选项")
    ad.add_argument("--kind", choices=("schematic", "pcb"))
    ad.add_argument("--document", action="append", default=[], help="工程内的相对文档路径，可以重复")
    ad.add_argument("--designator", help="准确位号")
    ad.add_argument("--limit", type=int, help="每份原理图或 PCB 的最多器件明细数，默认 5")
    ad.add_argument("--json", action="store_true", help="工程批查输出 JSON。单文件始终输出 JSON")

    bom = parsers["bom-archive"]
    bom.add_argument("--template", help="CSV 模板，缺省使用专项内置 V1 模板")
    bom.add_argument("--column-map", help="显式列映射 JSON")
    bom.add_argument("--evidence", help="已核对的器件身份和商品页证据 JSON")
    bom.add_argument("--category-evidence", help="按完整型号和品牌确认的 V1 分类证据 JSON")
    bom.add_argument("--profile", choices=("archive", "archive-pair", "bom-import"), default="archive",
                     help="单份档案、一级双表或保留层级的 V1 BOM 导入")
    bom.add_argument("--output-without-pcb", help="双表模式中的不含 PCB 文件路径")
    for option in ("model", "spec", "name", "brand"):
        bom.add_argument(f"--pcb-{option}", help="双表模式使用的已确认裸板字段")
    bom.add_argument("--sheet", help="XLSX 输入的工作表")
    bom.add_argument("--header-row", type=int, help="字段名在源文件中的行号")
    bom.add_argument("--details", action="store_true", help="返回完整问题和补充记录")
    bom.add_argument("--output", help="新建物料档案 CSV。省略时只预检")

    batch = parsers["bom-batch-check"]
    batch.add_argument("--root", required=True, help="物料档案交付目录，输入 JSON 按此目录列相对文件名")
    batch.add_argument("--template", help="项目提供的 V1 模板")
    batch.add_argument("--category-evidence", help="独立物料分类证据")

    library = parsers["library-link-check"]
    library.add_argument("--pcblib", required=True, help="配对的 PcbLib")
    library.add_argument("--symbol", action="append", help="只核对指定符号，可重复")
    library.add_argument("--pin-map", help="独立核定的完整引脚和焊盘映射 JSON")
    library.add_argument("--min-step-colors", type=int, help="要求所选封装嵌入有色 STEP，并关闭覆盖色")
    board = parsers["board-step-check"]
    scope = board.add_mutually_exclusive_group(required=True)
    scope.add_argument("--inventory", action="store_true", help="只核 PCB 内的实际模型")
    scope.add_argument("--receipt", help="板级外观验收单 JSON")
    targets = board.add_mutually_exclusive_group(required=True)
    targets.add_argument("--target", action="append", help="例如 J1=2，可重复指定不同位号")
    targets.add_argument("--all-placed", action="store_true", help="扫描保存版全部放置件，限盘点")
    board.add_argument("--summary", action="store_true", help="只显示统计及分组异常，限盘点")
    board.add_argument("--source-step", help="指定单个位号时比对原始 STEP，限盘点")
    board.add_argument("--step", help="同时验收的整板 STEP")

    export = parsers["selection-export"]
    export.add_argument("--output", help="输出文件主名，省略 .html 或 .xlsx")
    modes = export.add_mutually_exclusive_group()
    modes.add_argument("--xlsx", action="store_true")
    modes.add_argument("--xlsx-only", action="store_true")
    modes.add_argument("--link-only", action="store_true", help="只写已核对的商品页链接 TXT")
    export.add_argument("--draft", action="store_true")
    export.add_argument("--write-rows", help="将候选写成待核对的 JSON 底稿")
    export.add_argument("--mating-parameters", help="输出已核对的线对板配套 AD 参数 JSON")
    export.add_argument("--replace-output", action="store_true", help="覆盖用户已指定可更新的输出文件")

    lock = parsers["sourcing-lock-check"]
    lock.add_argument("--max-age-days", type=int, default=14)
    lock.add_argument("--as-of", help="ISO 时间戳")
    lock.add_argument("--formal", action="store_true", help="按正式资格、采购和报价证据校验")

    assembly = parsers["assembly-check"]
    assembly.add_argument("--cpl", required=True, help="同一版次和装配变体的坐标 CSV")
    assembly.add_argument("--exclude", action="append", default=[], help="不贴装位号，以逗号分隔，可重复")
    assembly.add_argument("--format", choices=("json", "text"))

    for name in ("kicad-report-check", "release-check", "bench-check"):
        parsers[name].add_argument("--formal", action="store_true", help="输出正式审查的版本化证据")

    kicad = parsers["kicad-report-check"]
    kicad.add_argument("--kind", choices=("erc", "drc"), help="要求报告为指定检查类型")

    for name, executable in (("kicad-native-check", "kicad-cli"), ("spice-run", "ngspice-cli")):
        runner = parsers[name]
        runner.add_argument("--output-dir", required=True, help="本次执行的新建本地目录")
        runner.add_argument(f"--{executable}", help="显式指定本机可执行文件")
        runner.add_argument("--timeout", type=int, help="本次执行的秒数上限")
    parsers["kicad-native-check"].add_argument("--companion", action="append", default=[],
                                               help="源目录内的伴随文件，可重复")
    parsers["kicad-native-check"].add_argument("--schematic", help="同版 KiCad 原理图")
    parsers["kicad-native-check"].add_argument("--expected-readback", help="已核实的保存态目标 JSON")

    bench = parsers["bench-check"]
    wiring = parsers["wiring-label-check"]
    wiring.add_argument("--drawing", help="核对标注导出记录与保存版 WirDoc 的 SHA-256")
    wiring.add_argument("--legacy-encoding", help="实际保存的 WirDoc 旧字段编码")
    wiring.add_argument("--baseline", help="修改前的导线读回 JSON")
    wiring.add_argument("--expected-wires", help="独立核定的目标导线表 JSON")
    wiring.add_argument("--project-follow-style", action="store_true", help="核项目沿线标注约定")
    wiring.add_argument("--align-group", action="append", default=[], help="同排平行导线 UID1,UID2,...，可重复")
    bench.add_argument("--measurements", required=True, help="已有的测量 CSV")
    return parser


def list_tools(as_json):
    dependencies = {
        "ad-saved": (SINGLE_AD, "hardware/scripts/inspect_saved_wiring.py",
                     "altium-library/scripts/check_saved_schematic_text.py",
                     "hardware/scripts/check_wiring_labels.py"),
        "wiring-label-check": ("hardware/scripts/inspect_saved_wiring.py",
                               "altium-library/scripts/check_saved_schematic_text.py"),
        "bom-batch-check": (TOOLS["bom-archive"][2],),
        "board-step-check": ("altium-library/scripts/check_pin_pad_links.py",),
    }
    items = [
        {
            "tool": name, "level": level, "purpose": purpose,
            "script_installed": (SKILLS / script).is_file() and all(
                (SKILLS / dependency).is_file() for dependency in dependencies.get(name, ())
            ),
        }
        for name, (level, purpose, script) in TOOLS.items()
    ]
    if as_json:
        print(json.dumps(items, ensure_ascii=False))
    else:
        for item in items:
            status = "" if item["script_installed"] else "（脚本缺失）"
            print(f'{item["tool"]:<22} {item["level"]:<6} {item["purpose"]}{status}')


def prepare(args):
    name = args.tool
    formal = getattr(args, "formal", False)
    paired_readback = name == "kicad-native-check" and bool(args.schematic and args.expected_readback)
    source = local_file(args.input, input_file=not (formal or paired_readback))
    entry = TOOLS[name][2]
    command = [str(source)]
    input_paths = [source]
    outputs = []
    replace = False

    if name == "ad-saved":
        wiring = source.suffix.casefold() == ".wirdoc"
        if not wiring and (args.baseline or args.expected_wires or args.summary
                           or args.legacy_encoding or args.require_open_end_plan):
            raise ValueError("导线、空端及线束摘要参数需要 .WirDoc")
        if args.placement:
            if source.suffix.casefold() != ".schdoc":
                raise ValueError("--placement 需要已保存的单张 .SchDoc")
            command.append("--placement")
        if args.limit is not None and args.limit < 1:
            raise ValueError("--limit 必须大于 0")
        if source.suffix.lower() == ".prjpcb":
            command += [f"--document={document}" for document in args.document]
            if args.kind:
                command += [f"--kind={args.kind}"]
            if args.json:
                command += ["--json"]
        elif wiring:
            if args.kind or args.document or args.designator or args.limit is not None:
                raise ValueError(".WirDoc 按导线 UID 全量读回；简版使用 --summary，成员及器件筛查用于其他文档")
            entry = "hardware/scripts/inspect_saved_wiring.py"
            if args.require_open_end_plan:
                command.append("--require-open-end-plan")
            if args.legacy_encoding:
                command.append(f"--legacy-encoding={args.legacy_encoding}")
            if args.summary:
                command.append("--summary")
            for flag, value, suffix in (("--baseline", args.baseline, ".wirdoc"),
                                        ("--expected-wires", args.expected_wires, ".json")):
                if value:
                    path = local_file(value)
                    if path.suffix.casefold() != suffix:
                        raise ValueError(f"{flag} 需要 {suffix} 文件")
                    input_paths.append(path)
                    command.append(f"{flag}={path}")
        elif source.suffix.lower() in {".schdoc", ".pcbdoc"}:
            if args.kind or args.document:
                raise ValueError("--kind 和 --document 仅用于 .PrjPcb")
            entry = SINGLE_AD
        else:
            raise ValueError("指定 .PrjPcb、.SchDoc、.PcbDoc 或 .WirDoc")
        if not args.plan and not wiring and find_spec("altium_monkey") is None:
            raise ValueError("当前 Python 缺少 altium-monkey。使用已配置该依赖的 Python 环境重试")
        if not wiring:
            command += [f"--limit={args.limit or 5}"]
        if args.designator:
            command += [f"--designator={args.designator}"]
    elif name == "bom-archive":
        command += [f"--profile={args.profile}"]
        for field in ("model", "spec", "name", "brand"):
            value = getattr(args, "pcb_" + field)
            if value is not None:
                if args.profile != "archive-pair":
                    raise ValueError("补充裸板字段需要 --profile archive-pair")
                command.append(f"--pcb-{field}={value}")
        if args.output_without_pcb and (args.profile != "archive-pair" or not args.output):
            raise ValueError("--output-without-pcb 需要双表模式并指定 --output")
        for option in ("template", "column_map", "evidence", "category_evidence"):
            value = getattr(args, option)
            if value:
                path = local_file(value)
                input_paths.append(path)
                command += [f"--{option.replace('_', '-')}={path}"]
        if args.sheet:
            command += [f"--sheet={args.sheet}"]
        if args.header_row is not None:
            if args.header_row < 1:
                raise ValueError("--header-row 必须大于 0")
            command += [f"--header-row={args.header_row}"]
        if args.details:
            command += ["--details"]
        if args.output:
            outputs.append(output_path(args.output, ".csv"))
            command += [f"--output={outputs[0]}"]
            if args.profile == "archive-pair":
                stem = outputs[0].stem.removesuffix("_含PCB")
                sibling = args.output_without_pcb or outputs[0].with_name(stem + "_不含PCB.csv")
                outputs.append(output_path(sibling, ".csv"))
                command.append(f"--output-without-pcb={outputs[1]}")
    elif name == "bom-batch-check":
        root = local_file(args.root, directory=True)
        input_paths.append(root)
        command = [str(root), str(source)]
        for key in ("template", "category_evidence"):
            if value := getattr(args, key):
                path = local_file(value)
                input_paths.append(path)
                command.append(f"--{key.replace('_', '-')}={path}")
    elif name == "library-link-check":
        pcb = local_file(args.pcblib)
        if source.suffix.casefold() != ".schlib" or pcb.suffix.casefold() != ".pcblib":
            raise ValueError("需要配对的 SchLib 和 PcbLib")
        input_paths.append(pcb)
        command.append(str(pcb))
        command.extend(f"--symbol={item}" for item in args.symbol or [])
        if args.pin_map:
            mapping = local_file(args.pin_map)
            input_paths.append(mapping)
            command.append(f"--pin-map={mapping}")
        if args.min_step_colors is not None:
            if args.min_step_colors < 1:
                raise ValueError("所需表面色数必须为正")
            command.append(f"--min-step-colors={args.min_step_colors}")
    elif name == "board-step-check":
        if source.suffix.casefold() != ".pcbdoc":
            raise ValueError("需要同版 .PcbDoc 文件")
        if args.inventory:
            if args.step:
                raise ValueError("交付整板 STEP 时必须提供 --receipt")
            command.append("--inventory")
            if args.all_placed:
                command.append("--all-placed")
            if args.summary:
                command.append("--summary")
            if args.source_step:
                if len(args.target or []) != 1:
                    raise ValueError("对照原始 STEP 需要一个明确位号")
                original = local_file(args.source_step)
                input_paths.append(original)
                command.append(f"--source-step={original}")
        else:
            if args.all_placed or args.summary or args.source_step:
                raise ValueError("全板筛查、汇总和源件比对仅用于盘点")
            receipt = local_file(args.receipt)
            input_paths.append(receipt)
            command.append(str(receipt))
            if args.step:
                step = local_file(args.step)
                input_paths.append(step)
                command.append(f"--step={step}")
        command.extend(f"--target={item}" for item in args.target or [])
    elif name == "selection-export":
        if args.link_only:
            if not args.output or args.draft or args.write_rows or args.mating_parameters:
                raise ValueError("--link-only 需要 --output，且须单独使用")
            command += ["--link-only"]
        if args.mating_parameters:
            if args.draft:
                raise ValueError("--mating-parameters 需要已核对输入")
            outputs.append(output_path(args.mating_parameters, ".json"))
            command += [f"--mating-parameters={outputs[-1]}"]
        if args.write_rows:
            outputs.append(output_path(args.write_rows, ".json"))
            command += [f"--write-rows={outputs[-1]}"]
            if not args.draft:
                raise ValueError("--write-rows 需配合 --draft")
        if args.output:
            stem = Path(os.path.abspath(args.output))
            if stem.suffix.lower() in {".html", ".xlsx"} or (args.link_only and stem.suffix.lower() == ".txt"):
                raise ValueError("--output 请填写不含生成扩展名的文件主名")
            command += [f"--output={stem}"]
            if args.link_only:
                outputs.append(output_path(f"{stem}.txt", ".txt"))
            elif not args.xlsx_only:
                outputs.append(output_path(f"{stem}.html", ".html"))
            if args.xlsx or args.xlsx_only:
                outputs.append(output_path(f"{stem}.xlsx", ".xlsx"))
        elif args.xlsx or args.xlsx_only:
            raise ValueError("Excel 导出需要 --output")
        if not outputs:
            raise ValueError("需要 --output、--draft --write-rows 或 --mating-parameters")
        if args.draft:
            command += ["--draft"]
        if args.xlsx or args.xlsx_only:
            command += ["--xlsx" if args.xlsx else "--xlsx-only"]
        replace = args.replace_output
        if not replace:
            command += ["--no-clobber"]
    elif name == "sourcing-lock-check":
        if args.max_age_days < 0:
            raise ValueError("--max-age-days 不能小于 0")
        command += [f"--max-age-days={args.max_age_days}"]
        if args.as_of:
            command += [f"--as-of={args.as_of}"]
    elif name == "wiring-label-check":
        if args.legacy_encoding:
            if not args.drawing:
                raise ValueError("指定导线旧编码时需要 --drawing")
            command.append(f"--legacy-encoding={args.legacy_encoding}")
        for flag, value in (("--baseline", args.baseline), ("--expected-wires", args.expected_wires)):
            if value:
                path = local_file(value)
                input_paths.append(path)
                command.append(f"{flag}={path}")
        if any(path.suffix.casefold() != ".json" for path in input_paths):
            raise ValueError("接线图标注检查需要本地 JSON 读回和对照文件")
        if args.drawing:
            drawing = local_file(args.drawing)
            if drawing.suffix.casefold() != ".wirdoc":
                raise ValueError("--drawing 需要 .WirDoc")
            input_paths.append(drawing)
            command.append(f"--drawing={drawing}")
        if args.project_follow_style:
            command.append("--project-follow-style")
        for group in args.align_group:
            command.append(f"--align-group={group}")
    elif name == "release-check":
        command += ["--confine-to-manifest-dir"]
    elif name == "assembly-check":
        cpl = local_file(args.cpl)
        if source.suffix.casefold() != ".csv" or cpl.suffix.casefold() != ".csv":
            raise ValueError("BOM 和 CPL 路径都需要使用 .csv")
        if source.samefile(cpl):
            raise ValueError("BOM 和 CPL 需要分别指定两份 CSV")
        input_paths.append(cpl)
        command += [f"--cpl={cpl}", *(f"--exclude={value}" for value in args.exclude)]
        if args.format:
            command += [f"--format={args.format}"]
    elif name == "kicad-report-check" and args.kind:
        command += [f"--kind={args.kind}"]
    elif name in {"kicad-native-check", "spice-run"}:
        suffixes = {".kicad_pcb", ".kicad_sch"} if name == "kicad-native-check" else {".json"}
        if source.suffix.casefold() not in suffixes:
            raise ValueError(f"输入格式应为 {', '.join(sorted(suffixes))}")
        outputs.append(local_file(args.output_dir, input_file=False))
        command += [f"--output-dir={outputs[0]}"]
        executable_key = "kicad-cli" if name == "kicad-native-check" else "ngspice-cli"
        executable = getattr(args, executable_key.replace("-", "_"))
        if executable:
            executable_path = local_file(executable)
            input_paths.append(executable_path)
            command += [f"--{executable_key}={executable_path}"]
        if args.timeout is not None:
            if args.timeout < 1:
                raise ValueError("--timeout 必须为正整数")
            command += [f"--timeout={args.timeout}"]
        for value in getattr(args, "companion", []):
            companion = local_file(source.parent / value)
            if not companion.is_relative_to(source.parent):
                raise ValueError(f"伴随文件必须位于输入文件所在目录：{companion}")
            input_paths.append(companion)
            command += [f"--companion={companion}"]
        if name == "kicad-native-check":
            if bool(args.schematic) != bool(args.expected_readback):
                raise ValueError("--schematic 与 --expected-readback 必须同时指定")
            for flag, value in (("schematic", args.schematic), ("expected-readback", args.expected_readback)):
                if value:
                    path = local_file(value, input_file=False)
                    input_paths.append(path)
                    command.append(f"--{flag}={path}")
    elif name == "bench-check":
        measurements = local_file(args.measurements, input_file=not formal)
        if source.suffix.casefold() != ".json" or measurements.suffix.casefold() != ".csv":
            raise ValueError("限值文件需要使用 .json，测量文件需要使用 .csv")
        input_paths.append(measurements)
        command = [f"--limits={source}", f"--measurements={measurements}"]

    if formal:
        command.append("--formal")

    # 比较解析后的路径以识别符号链接。直接拒绝输出链接，保留已有文件。
    resolved_inputs = {path.resolve() for path in input_paths} if outputs else set()
    seen_outputs = set()
    for target in outputs:
        resolved = target.resolve()
        if target.is_symlink() or resolved in resolved_inputs or resolved in seen_outputs:
            raise ValueError(f"输出与输入或其他产物冲突：{target}")
        if target.exists() and (not replace or not target.is_file()):
            raise ValueError(f"输出已存在：{target}")
        seen_outputs.add(resolved)

    script = SKILLS / entry
    if not script.is_file():
        raise ValueError(f"专项脚本缺失：{script}")
    return script, command, input_paths, outputs


def main():
    parser = make_parser()
    args = parser.parse_args()
    if args.tool == "list":
        list_tools(args.json)
        return 0
    try:
        script, command, inputs, outputs = prepare(args)
        if args.plan:
            print(json.dumps({
                "status": "planned", "tool": args.tool, "level": "L2" if outputs else "L0",
                "script": str(script), "inputs": [str(path) for path in inputs],
                "outputs": [str(path) for path in outputs], "parameters": command,
            }, ensure_ascii=False))
            return 0
        invocation = [sys.executable, "-X", "utf8", "-B", str(script), *command]
        if args.tool == "sourcing-lock-check" and args.formal:
            from evidence_adapter import saved_sourcing, strict_json

            outcome = subprocess.run(invocation, check=False, capture_output=True, encoding="utf-8")
            if not outcome.stdout.strip():
                raise ValueError(outcome.stderr.strip() or "未取得正式资格校核结果")
            report = strict_json(outcome.stdout)
            evidence = saved_sourcing(report, inputs[0])
            print(json.dumps(evidence, ensure_ascii=False))
            return outcome.returncode
        return subprocess.run(invocation, check=False).returncode
    except (OSError, RuntimeError, ValueError) as exc:
        parser.exit(2, f"{args.tool} 预检失败：{exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
