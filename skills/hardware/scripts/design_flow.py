"""Prepare a hardware engineering workflow and read its local rule evidence."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import engineering_decision as engineering
import reading_map

KNOWLEDGE = Path(__file__).with_name("knowledge.py")
PROJECT_LIBRARY = KNOWLEDGE.parents[2] / "hardware-project-library"
MODULE_PHASES = {"plan", "design", "eco"}
TOPICS = {
    "analog": ("opamp-common-mode", "opamp-linear-output", "analog-capacitive-load",
               "opamp-offset-error", "opamp-bias-error", "opamp-slew-rate"),
    "sampling": ("adc-antialias-budget", "adc-acquisition-settling", "adc-kickback-filter",
                 "reference-error-budget", "reference-transient-load"),
    "filtering": ("filter-source-loading", "filter-q-gain", "filter-high-frequency-stopband",
                  "mlcc-effective-capacitance"),
    "power": ("absolute-max-is-not-operating", "thermal-junction-budget", "pcb-pdn-impedance",
              "mlcc-effective-capacitance", "ripple-measurement-loop"),
    "current-sense": ("current-sense-kelvin", "power-high-current-connections",
                      "resistor-self-heating-ratio", "thermal-board-conditions"),
    "interfaces": ("pcb-edge-rate", "pcb-return-path", "mixed-signal-grounding"),
    "layout": ("pcb-return-path", "pcb-functional-partition", "decoupling-via-pair",
               "drc-rule-coverage"),
    "thermal": ("thermal-junction-budget", "thermal-board-conditions", "absolute-max-is-not-operating"),
    "insulation": ("ipc-conductor-spacing",),
    "fabrication": ("ipc-land-density", "ipc-assembly-courtyard", "ipc-pth-hole-copper-tradeoff",
                    "ipc-datum-fiducial", "msl-floor-life", "pcb-bow-twist-method"),
}
PHASES = {
    "plan": ("requirements", "knowledge", "topology-options", "decision", "handoff"),
    "design": ("requirements", "knowledge", "topology-options", "decision", "implementation", "verification", "handoff"),
    "review": ("requirements", "knowledge", "assessment", "verification", "handoff"),
    "eco": ("baseline", "knowledge", "impact", "decision", "implementation", "reverification", "handoff"),
    "verify": ("requirements", "knowledge", "model_coverage", "verification", "handoff"),
    "bringup": ("baseline", "knowledge", "hypotheses", "observation", "discrimination", "reverification", "handoff"),
    "release": ("baseline", "knowledge", "risk_closure", "release_evidence", "signoff", "handoff"),
}


def query(library, *args):
    command = [sys.executable, "-X", "utf8", "-B", str(KNOWLEDGE)]
    if library is not None:
        command.extend(("--library", str(library)))
    result = subprocess.run(
        command + list(args), encoding="utf-8", capture_output=True, timeout=30, check=False
    )
    if result.returncode:
        raise ValueError(result.stderr.strip() or result.stdout.strip() or "知识库命令执行失败")
    return json.loads(result.stdout)


def rule_arguments(rule_ids):
    return [arg for rule_id in dict.fromkeys(rule_ids) for arg in ("--id", rule_id)]


def start(library, mode, topics, additional_rules, prototype_names=(), intent="", data=None, model_limits=(),
          target=None, *, compact=False):
    case = data or {}
    if target and mode not in engineering.TARGET_MODES[target]:
        raise ValueError("工程 mode 与正式交付目标不匹配")
    task_intent = " ".join(filter(None, (case.get("intent", ""), intent)))
    prototypes = [*case.get("prototypes", []), *prototype_names]
    if "sampling" in topics and mode in ("plan", "design"):
        prototypes.append("adc-front-end")
    decision = engineering.select(engineering.policy(), mode, prototypes, task_intent, target,
                                  facts=case.get("facts"), model_limits=[
                                      *model_limits, *(flag for flags in case.get("model_limits", {}).values() for flag in flags)
                                  ], carried_checks=case.get("checks", {}))
    mapped = {name: TOPICS[name] for name in dict.fromkeys(topics)}
    rule_ids = [rule for rules in mapped.values() for rule in rules] + additional_rules
    expanded = data is not None or bool(prototype_names or intent or model_limits or target) or mode not in ("plan", "design", "review")
    all_ids = [*rule_ids, *decision["required_rules"]]
    if all_ids:
        from knowledge import rule_summaries
        available = rule_summaries(library, all_ids)
    else:
        available = []
    candidates = available if expanded else [row for row in available if row["id"] in rule_ids]
    return {
        "schema": "hardware-design-flow-v2" if expanded else "hardware-design-flow-v1",
        "mode": mode,
        "phases": PHASES[mode],
        "topic_seeds": mapped,
        "candidate_rules": candidates,
        "has_seed_rules": bool(rule_ids),
        "knowledge_route": reading_map.select(
            mode, mapped, decision["prototypes"], library, task_intent,
            required_themes=[check["knowledge_theme"] for check in decision["required_checks"]
                             if "knowledge_theme" in check],
            compact=compact),
        **decision,
    }


def module_candidates(mode, keyword, roots, conditions):
    if mode not in MODULE_PHASES:
        raise ValueError("模块检索适用于 plan、design 或 eco")
    if not keyword.strip():
        raise ValueError("模块检索需要明确的功能或关键词")
    command = [sys.executable, "-X", "utf8", "-B", str(PROJECT_LIBRARY / "scripts/project_library.py"),
               "module-search", "--query", keyword, "--limit", "5"]
    if conditions:
        command += ["--conditions", str(conditions)]
    catalogues = []
    for root in dict.fromkeys(roots or [PROJECT_LIBRARY / "assets/module-packs"]):
        result = subprocess.run([*command, "--library", str(root)], capture_output=True,
                                encoding="utf-8", timeout=30, check=False)
        if result.returncode not in (0, 1) or not result.stdout.strip():
            raise ValueError(result.stderr.strip() or "模块目录无法查询")
        report = json.loads(result.stdout)
        if not isinstance(report, dict) or "matches" not in report:
            raise ValueError(result.stderr.strip() or str(report))
        catalogues.append({"root": str(root), **report})
    return catalogues


def compact_start(result):
    """Project the working view from the same decisions as the full response."""
    checks = []
    for original in result["required_checks"]:
        row = {key: original[key] for key in ("id", "severity", "rules", "references")}
        action = "phase_action" if "phase_action" in original else "reason"
        row[action] = original[action]
        if "branches" in original:
            row["branches"] = [
                {key: branch[key] for key in ("id", "matched_by", "phase_action", "closure", "redline", "rules")}
                for branch in original["branches"]
            ]
        checks.append(row)
    return {
        **result,
        "schema": "hardware-design-flow-compact-v1",
        "required_checks": checks,
    }


def compact_json(result):
    def span(value):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    rows = []
    for key, value in result.items():
        if key in ("required_checks", "candidate_rules") and value:
            body = ",\n    ".join(map(span, value))
            rows.append(f"  {span(key)}:[\n    {body}\n  ]")
        else:
            rows.append(f"  {span(key)}:{span(value)}")
    return "{\n" + ",\n".join(rows) + "\n}"


def basis(library, rule_ids, theme_ids=(), roles=(), branch_ids=()):
    branches = [{"id": key, **engineering.policy()["branches"][key]} for key in dict.fromkeys(branch_ids)]
    rule_ids = list(dict.fromkeys([*rule_ids, *(rule for branch in branches for rule in branch["rules"])]))
    rules = query(library, "rules", *rule_arguments(rule_ids))["rules"] if rule_ids else []
    if {rule["id"] for rule in rules} != set(rule_ids):
        raise ValueError("规则结果未覆盖请求的编号")
    locations = [item for branch in branches for item in branch["sources"]]
    locations.extend(item for rule in rules for item in rule["evidence"])
    reading = []
    if theme_ids:
        chart = reading_map.load_map()
        docs = reading_map.documents(library or reading_map.SKILL)
        for theme in reading_map.expand(chart, dict.fromkeys(theme_ids), docs, include_further=True, root=library):
            for step in theme["reading_steps"]:
                if roles and step["role_id"] not in roles:
                    continue
                row = {"theme": theme["id"], **step}
                reading.append(row)
                doc = step["document_id"]
                if doc not in docs:
                    continue
                if "pdf_page" in step:
                    locations.append({**step, "source_sha256": docs[doc].get("source_sha256")})
                else:
                    try:
                        hits = query(library, "search", "--doc", doc, "--limit", "3", *step["search_terms"])
                        row["candidates"] = [
                            {key: hit[key] for key in ("locator", "reference") if key in hit}
                            for hit in hits["results"]
                        ]
                    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
                        row["error"] = str(exc)
    pages = {}
    for evidence in locations:
        key = (evidence["document_id"], evidence["pdf_page"])
        if key in pages:
            continue
        doc, number = key
        try:
            page = query(library, "read", doc, str(number))
            source = page.get("document", {})
            text = page.get("text", "")
            if (source.get("id") != doc or page.get("pdf_page") != number
                    or not text.strip() or "该位置尚无可检索文字" in text):
                raise ValueError("返回资料编号、页码或可检索正文不符合请求")
            expected_hash = evidence.get("source", evidence).get("source_sha256")
            if expected_hash and source.get("source_sha256") != expected_hash:
                raise ValueError("本机正文的来源版本与指定页码依据不一致")
            status = "partial" if page.get("next_offset") is not None else "retrieved"
            pages[key] = {"status": status, **page}
        except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
            pages[key] = {"status": "unavailable", "error": str(exc)}
        if "locator" in evidence:
            pages[key]["approved_locator"] = evidence["locator"]
    return {
        "schema": "hardware-design-basis-v1",
        "rules": rules,
        **({"branch_sources": {branch["id"]: branch["sources"] for branch in branches}} if branches else {}),
        **({"related_sources": {branch["id"]: branch["related_sources"] for branch in branches
                                if "related_sources" in branch}} if branches else {}),
        **({"reading_steps": reading} if theme_ids else {}),
        "source_pages": [
            {"document_id": doc, "requested_pdf_page": number, **page}
            for (doc, number), page in pages.items()
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--library", type=Path, help="公开版 knowledge.py 的本地正文库目录")
    sub = parser.add_subparsers(dest="command", required=True)
    initial = sub.add_parser("start", help="给出阶段、实际规则候选和适用条件", allow_abbrev=False)
    initial.add_argument("mode", choices=PHASES)
    initial.add_argument("--topic", action="append", choices=TOPICS, default=[])
    initial.add_argument("--rule", action="append", default=[])
    initial.add_argument("--prototype", action="append", default=[], help="重复指定电路或系统原型")
    initial.add_argument("--intent", default="", help="简短目标描述，匹配明确的原型别名")
    initial.add_argument("--compact", action="store_true", help="工作态精简视图，保留检查、分支、规则摘要和参考路径")
    initial.add_argument("--work", action="store_true", help="启动工程工作态，同次取原文、比方案、给专项交接")
    initial.add_argument("--focus", help="指定本次优先取证的工程专题")
    initial.add_argument("--study", help="指定有量纲的定量验算，如 i2c、filter、acquire")
    initial.add_argument("--value", action="append", default=[], help="实参名=数值，单位见 studies")
    initial.add_argument("--example", action="store_true", help="明确启用教学示例参数，不代表项目数据")
    initial.add_argument("--probe",type=Path,help="单变量数值反证表。只比较机理，不代替工况实测回执")
    initial.add_argument("--observed", type=Path, help="绑定工况和真实工件的独立回读")
    initial.add_argument("--supply", type=Path, help="同一功能位的候选身份、资格与库存证据")
    initial.add_argument("--previous-work", type=Path, help="读回本次基线的完整工作单，仅重填改动参数")
    initial.add_argument("--save-work", type=Path, help="仅 --work。写入新的 UTF-8 JSON 工作单，终端只回显决定和复核入口")
    initial.add_argument("--find", action="append", default=[], help="按关键词查本机资料架，可重复取交集")
    coverage=sub.add_parser("knowledge-audit",help="只读核对工程规则、专题、来源和可用范围")
    coverage.add_argument("--full",action="store_true",help="逐件核对独立原件和资料架摘要，日常查询不运行")
    sub.add_parser("studies", help="列出工程专题、计算字段和单位")
    derive=sub.add_parser("derive",help="按实物引脚候选传播标度、比值和联合误差",allow_abbrev=False)
    derive.add_argument("previous",type=Path)
    derive.add_argument("spec",type=Path)
    derive.add_argument("--expect",required=True)
    derive.add_argument("--samples",type=Path,help="按针脚设计清单校验同批读数。不同步或越界行不输出值")
    joint=sub.add_parser("compose",help="从系统级数值目标综合多源和异负载，回放变更并生成可回读的候选",allow_abbrev=False)
    joint.add_argument("target",type=Path)
    joint.add_argument("--output-dir",type=Path,required=True)
    joint.add_argument("--previous",type=Path,help="前一版完整的设计文件夹")
    joint.add_argument("--expect",help="前一版清单的外置 SHA-256")
    joint.add_argument("--ngspice-cli",type=Path)
    joint.add_argument("--kicad-cli",type=Path)
    joint.add_argument("--models",type=Path)
    joint.add_argument("--catalog",type=Path,help="已留存的选型与库存快照，仅预筛，不替代实际料号再分析")
    joint.add_argument("--max-trials",type=int,default=2)
    probe=sub.add_parser("probe-law",help="用独立工况否证响应规律，不能替代实测或判定根因",allow_abbrev=False)
    probe.add_argument("observations",type=Path)
    infer=sub.add_parser("infer",help="从端口行为推导方案与实脚。只选原语，不调用仿真或生成工程",allow_abbrev=False)
    infer.add_argument("target",type=Path)
    infer.add_argument("--save-brief",type=Path,help="仅写新的完整输入，交给 realize")
    p=sub.add_parser("realize",help="按目标或连接综合设计、筛件、建项目库、成图、验算与回读",allow_abbrev=False)
    p.add_argument("brief",type=Path)
    p.add_argument("--output-dir",required=True,type=Path,help="仅新建独立工作目录")
    p.add_argument("--catalog",type=Path,help="商品与库存快照数组，不联网")
    p.add_argument("--assets",type=Path,help="准确物料编号分目录的本机供应封装快照")
    p.add_argument("--models",type=Path,help="已审核的本机 SPICE 文件目录")
    p.add_argument("--ngspice-cli",type=Path)
    p.add_argument("--kicad-cli",type=Path)
    p.add_argument("--board",action="store_true",help="试验板 2/4/6 层布局与布线")
    p.add_argument("--altium",action="store_true",help="同步生成独立 AD 原生格式项目及保存态核验，无现场动作")
    p.add_argument("--view",action="store_true",help="在工程包内生成本地交互审阅页，不打开前台")
    p.add_argument("--max-trials",type=int,default=4)
    p.add_argument("--previous",type=Path,help="前版实验目录，搭配 --observations 与 --expect")
    p.add_argument("--observations",type=Path,help="含仪器或仿真来源的反例和负载观测")
    p.add_argument("--expect",help="从独立留存记录取得的 manifest.json SHA-256")
    p.add_argument("--recheck",type=Path,help="按原需求重建预期，另起目录复验冻结的设计和仿真")
    p.add_argument("--knowledge",type=Path,help="同一意图下由 start --work --save-work 取得的依据")
    ad=sub.add_parser("project-library",help="从冻结物料与供应 STEP 另建 AD 候选库，独立读回，不合库")
    ad.add_argument("packet",type=Path)
    ad.add_argument("--expect",required=True)
    ad.add_argument("--assets",required=True,type=Path)
    ad.add_argument("--output-dir",required=True,type=Path)
    native=sub.add_parser("project-ad",help="从冻结引脚图和布线生成或回读独立 Altium 项目",allow_abbrev=False)
    native.add_argument("packet",type=Path)
    native.add_argument("--expect",required=True)
    entry=native.add_mutually_exclusive_group(required=True)
    entry.add_argument("--assets",type=Path,help="建新项目所需的立创封装和 STEP 根")
    entry.add_argument("--readback",type=Path,help="读回新项目副本，核同版源工程和保存态")
    native.add_argument("--output-dir",required=True,type=Path)
    trial=sub.add_parser("experiment",help="对跨阻、迟滞或二阶低通工作单重算并用 ngspice 复验")
    trial.add_argument("workfile",type=Path)
    trial.add_argument("--candidate",type=int,default=1,help="工作单候选序号，起始为 1")
    trial.add_argument("--output-dir",type=Path,required=True)
    trial.add_argument("--ngspice-cli",type=Path,required=True)
    lessons=sub.add_parser("lesson-candidate",help="按前后工作单与实验原件生成脱敏经验候选，只输出到终端")
    for flag in ("before","after","before-run","after-run"):
        lessons.add_argument("--"+flag,type=Path,required=True)
    prototype=sub.add_parser("prototype", help="在新目录生成工作态功能样图、计算和网表，显式指定后端才验算")
    prototype.add_argument("workfile",type=Path)
    prototype.add_argument("--choice")
    prototype.add_argument("--output-dir",type=Path,required=True)
    prototype.add_argument("--kicad-cli",type=Path)
    prototype.add_argument("--ngspice-cli",type=Path)
    prototype.add_argument("--draw",action="store_true")
    prototype.add_argument("--recheck",type=Path,help="另取保存文件与原工作单独立比较")
    initial.add_argument("--case", type=Path, help="正式或已记录的工程对象，可选")
    initial.add_argument("--target", choices=engineering.TARGET_MODES)
    initial.add_argument("--module-query", help="选定功能块时检索获准复用的模块")
    initial.add_argument("--module-root", type=Path, action="append", help="明确允许读取的模块目录，可重复")
    initial.add_argument("--module-conditions", type=Path, help="已有目标工况的模块核对请求")
    initial.add_argument("--model-limit", choices=engineering.MODEL_LIMITS, action="append", default=[])
    evidence = sub.add_parser("basis", help="读取选中规则或知识主题的来源页", allow_abbrev=False)
    evidence.add_argument("--rule", action="append", default=[])
    evidence.add_argument("--branch", action="append", default=[], help="读取已选适用分支的原页")
    evidence.add_argument("--theme", action="append", default=[], choices=reading_map.load_map()["themes"])
    evidence.add_argument("--role", action="append", default=[], choices=("theory", "design", "practice", "authority"))
    sub.add_parser("prototypes", help="列出可用原型及别名")
    target = sub.add_parser("assess", help="按正式目标核对当前工况和证据覆盖", allow_abbrev=False)
    target.add_argument("--case", type=Path, required=True)
    target.add_argument("--target", choices=engineering.TARGET_MODES, required=True)
    target.add_argument("--root", type=Path, help="允许读取的证据根目录，默认工程记录所在目录")
    target.add_argument("--require-system-contract", action="store_true")
    contract = sub.add_parser("contract-check", help="核对系统契约及 case 的契约证据绑定", allow_abbrev=False)
    contract.add_argument("--case", type=Path, required=True)
    contract.add_argument("--contract", type=Path, required=True)
    contract.add_argument("--root", type=Path, help="允许读取的证据根目录，默认工程记录所在目录")
    propagation = sub.add_parser("impact", help="计算同版变更的影响范围", allow_abbrev=False)
    propagation.add_argument("--case", type=Path, required=True)
    propagation.add_argument("--change", type=Path, required=True)
    propagation.add_argument("--target", choices=engineering.TARGET_MODES, help="冻结基线的正式交付目标")
    propagation.add_argument("--root", type=Path, help="允许读取的证据根目录，默认工程记录所在目录")
    binding = sub.add_parser("bind", help="根据执行回执附加本次工程条件，不授予审批", allow_abbrev=False)
    binding.add_argument("--case", type=Path, required=True)
    binding.add_argument("--evidence", type=Path, required=True)
    binding.add_argument("--root", type=Path, help="允许读取的证据根目录，默认工程记录所在目录")
    for name in ("check", "execution", "condition", "criterion"):
        binding.add_argument("--" + name, required=True)
    binding.add_argument("--branch", action="append", default=[], help="该执行项及工况实际覆盖的分支")
    binding.add_argument("--disposition", choices=("pass", "fail", "not_applicable"), default="pass")
    args = parser.parse_args()
    code = 0
    try:
        if args.command == "project-ad":
            import design_realization
            result,code=design_realization.ad_project(args)
        elif args.command == "project-library":
            import design_realization
            result,code=design_realization.ad_export(args)
        elif args.command == "derive":
            import design_realization
            import derived_output
            result,code=derived_output.dispatch(args,design_realization)
        elif args.command == "compose":
            import coupled_work
            result,code=coupled_work.dispatch(args)
        elif args.command == "probe-law":
            import mechanism_reasoning
            result=mechanism_reasoning.probe(engineering.read_json(args.observations))
            code=0 if result["status"]=="compatible_only" else 2
        elif args.command == "infer":
            import design_realization
            from design_target import infer
            result,code=infer(args,design_realization)
        elif args.command == "realize":
            import design_realization
            result,code=design_realization.dispatch(args)
        elif args.command == "lesson-candidate":
            import engineering_experience
            result=engineering_experience.propose(engineering.read_json(args.before),
                                                 engineering.read_json(args.after),
                                                 args.before_run,args.after_run,args.library)
        elif args.command == "experiment":
            import circuit_study
            result,code=circuit_study.experiment(engineering.read_json(args.workfile), args.output_dir,
                                                args.ngspice_cli, args.candidate, args.library)
        elif args.command == "prototype":
            import circuit_study
            if args.recheck:
                if not args.kicad_cli or args.ngspice_cli or args.draw:
                    raise ValueError("回读须指定 --kicad-cli，不执行包内程序或历史网表")
                result=circuit_study.replay(args.workfile,args.recheck,args.kicad_cli,args.output_dir,choice=args.choice)
                code={"pass":0,"fail":1}.get(result["status"],2)
            else:
                result=circuit_study.generate(engineering.read_json(args.workfile),args.output_dir,
                    choice=args.choice,kicad_cli=args.kicad_cli,ngspice_cli=args.ngspice_cli,drawing=args.draw)
                code={"model_and_graph_checked":0,"fail":1}.get(result["verification"],2)
        elif args.command == "knowledge-audit":
            import knowledge_use
            result=knowledge_use.audit(args.library,full=args.full)
            code={"conflict":1,"partial":2}.get(result["status"],0)
        elif args.command == "studies":
            import engineering_work as work
            result = {"topics":list(work.playbook()["topics"]), "studies":work.design_studies.STUDIES}
        elif args.command == "basis":
            if not (args.rule or args.theme or args.branch) or (args.role and not args.theme):
                evidence.error("指定 --rule、--branch 或 --theme（--role 筛选主题内的阅读角色）")
            result = basis(args.library, args.rule, args.theme, args.role, args.branch)
        else:
            rules = engineering.policy()
            case_path = getattr(args, "case", None)
            data = engineering.load_case(case_path, rules) if case_path else None
            root = ((getattr(args, "root", None) or case_path.resolve().parent).absolute()
                    if case_path is not None else None)
            if args.command == "prototypes":
                result = {"prototypes": rules["prototypes"]}
            elif args.command == "start":
                if args.module_query is None and (args.module_root or args.module_conditions):
                    raise ValueError("模块目录或请求需与 --module-query 同用")
                if data is not None and data["mode"] != args.mode:
                    raise ValueError("工程记录的 mode 与启动 mode 不同")
                previous = None
                baseline = engineering.inspect_baseline(data["baseline"]) if data else None
                if args.work:
                    if args.previous_work:
                        import engineering_iteration as iteration
                        previous=iteration.previous(args.previous_work,args.study,args.value,args.example,baseline)
                        args.study=previous["model"]
                    selector = {"i2c":"open-drain-bus","acquire":"adc-front-end",
                                "stub":"high-speed","copper":"high-current",
                                "adc-chain":"adc-front-end","bus-corners":"open-drain-bus",
                                "spi-link":"high-speed","rail-thermal":"ldo","buck-stage":"switching-power"}.get(args.study)
                    if selector and selector not in args.prototype:
                        args.prototype.append(selector)
                    seed = {"acquire":"sampling","filter":"filtering","thermal":"thermal",
                            "stub":"interfaces","rail":"power","timing":"interfaces","spi-link":"interfaces",
                            "rail-thermal":"thermal","buck-stage":"power","pad-stack":"thermal",
                            "harness":"thermal","rf-link":"layout","adc-chain":"filtering"}.get(args.study)
                    if seed and seed not in args.topic:
                        args.topic.append(seed)
                result = start(args.library, args.mode, args.topic, args.rule, args.prototype, args.intent,
                               data, args.model_limit, args.target, compact=args.compact)
                if args.module_query is not None:
                    result["module_catalogues"] = module_candidates(
                        args.mode, args.module_query, args.module_root, args.module_conditions)
                if args.work:
                    import engineering_work as work
                    result = work.evaluate(result, " ".join(filter(None, ((data or {}).get("intent"),args.intent))),
                                           args.library,args.focus,args.study,args.value,args.example,args.observed,
                                           detail=not args.compact,extra_query=args.find,supply=args.supply,
                                           previous=previous,baseline=baseline)
                    if args.probe:
                        import mechanism_reasoning
                        proof=mechanism_reasoning.probe(engineering.read_json(args.probe))
                        result["knowledge_screen"]["transfer_evidence"]=proof
                        result["loop"]["falsification"]={
                            "state":proof["status"],"surviving":proof["compatible"],
                            "next":"使用另一物理量作独立扰动，不将拟合当成根因或操作授权。" if proof["compatible"]
                            else "检查测量伪影和共同输入，再换机理。不按首个假设继续调参。"}
                    if args.save_work:
                        result=work.save_work(result,args.save_work)
                elif args.focus or args.study or args.value or args.example or args.observed or args.find or args.supply or args.previous_work or args.save_work or args.probe:
                    raise ValueError("专题、计算、原文和独立回读参数须搭配 --work")
            elif args.command == "assess":
                result = engineering.assess(data, rules, args.target, root,
                                            require_system_contract=args.require_system_contract)
                code = {"covered": 0, "blocked": 1, "needs_evidence": 2}[result["engineering_evidence"]]
            elif args.command == "contract-check":
                result = engineering.contract_check(data, rules, root, args.contract.absolute())
                code = {"covered": 0, "blocked": 1, "needs_evidence": 2}[result["engineering_evidence"]]
            elif args.command == "impact":
                result = engineering.impact(data, engineering.read_json(args.change), rules, args.target, root=root)
            else:
                if any(rules.get("branches", {}).get(key, {}).get("check") != args.check for key in args.branch):
                    raise ValueError("分支不存在或不属于指定检查")
                if args.branch and args.disposition == "not_applicable":
                    raise ValueError("适用分支不能绑定为不适用")
                baseline = engineering.inspect_baseline(data["baseline"])
                digest = None
                if engineering.contract_reference(args.condition, args.criterion):
                    loaded, _, issues = engineering.contract_context(data, rules, root, required=True)
                    if issues:
                        raise next(iter(issues.values()))
                    registered = data.get("checks", {}).get(args.check, {})
                    if any(field in registered and registered[field] != getattr(args, field)
                           for field in ("condition", "criterion")):
                        raise engineering.system_contract.ContractConflict("绑定参数与 case 的工况或判据不符")
                    digest = engineering.system_contract.binding(loaded, baseline, args.condition, args.criterion)
                result = engineering.bind(
                    engineering.read_json(args.evidence), baseline,
                    args.check, args.condition, args.criterion, args.execution, args.disposition,
                    rules["checks"][args.check]["stages"], args.branch, contract_sha256=digest)
    except engineering.system_contract.ContractConflict as exc:
        parser.exit(1, f"{exc}\n")
    except (ValueError, TypeError, KeyError, OSError, ArithmeticError, subprocess.TimeoutExpired) as exc:
        parser.exit(2, f"{exc}\n")
    if args.command == "start" and args.work and args.compact:
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False))
    elif args.command == "start" and args.compact:
        print(compact_json(compact_start(result)))
    else:
        payload = json.dumps(result, ensure_ascii=False, indent=2)
        print(payload)
        if args.command == "assess" and code:
            outstanding = [row for row in result["results"] if row["status"] in ("open", "fail")]
            issues = result.get("system_contract", {}).get("issues", {}) or result["artifact_issues"]
            if issues:
                key, detail = next(iter(issues.items()))
                reason = f"{key}: {detail}"
            else:
                row = next((row for row in outstanding if row["status"] == "fail"), outstanding[0])
                reason = f"{row['id']}: {row['reason']}"
            digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]
            print(f"assess {result['engineering_evidence']} (exit {code}, report {digest}): "
                  f"{reason}", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
