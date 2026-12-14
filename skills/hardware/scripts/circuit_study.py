"""从已复算的同一工作态生成独立功能样图和仿真，并核原生文件与回执。"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from contextlib import contextmanager

import engineering_decision as decision
import engineering_iteration as iteration
import hardware_tool
from reference_index import digest

SKILLS=Path(__file__).resolve().parents[2]
CIRCUIT=SKILLS/"design-and-review-circuit/scripts"
PCB=SKILLS/"pcb-layout-review/scripts"


@contextmanager
def import_paths():
    original=sys.path[:]
    try:
        sys.path[:0]=[str(CIRCUIT),str(PCB)]
        yield
    finally:
        sys.path[:]=original


def store(path, data):
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(data,stream,indent=2,ensure_ascii=False,allow_nan=False)
        stream.write("\n")


def run_specialist(tool, args, output):
    proc=subprocess.run([sys.executable,"-B","-X","utf8",str(SKILLS/"hardware/scripts/hardware_tool.py"),
                         tool,*map(str,args),"--output-dir",str(output)],
                        capture_output=True,encoding="utf-8",timeout=150,
                        creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    proof=output/"evidence.json"
    if proc.returncode not in (0,1,2) or not proof.is_file():
        raise ValueError((proc.stderr or proc.stdout)[-550:] or "缺专项回执")
    payload=decision.read_json(proof)
    if payload.get("execution_status")!="completed":
        raise ValueError(payload.get("native",{}).get("error") or "后端未完成")
    return payload


def kicad(directory, design, executable, target):
    """用专项隔离配置导出同版 XML 和 PDF。实际网络和引脚必须独立于模型输入来读。"""
    with import_paths():
        import prototype_schematic as schematic
        import run_kicad_checks as runner
        import kicad_saved_readback as reader
    exe=str(hardware_tool.local_file(executable))
    src=directory/"study.kicad_sch"
    lib=directory/"Study.kicad_sym"
    snapshot={f:digest(f) for f in (src,lib,directory/"sym-lib-table",directory/"study.kicad_pro")}
    proof=run_specialist("kicad-native-check",[src,"--companion",lib,"--kicad-cli",exe],target)
    work=target/"source-copy"
    for path,sha in snapshot.items():
        if digest(work/path.name)!=sha:
            raise ValueError("ERC 处理副本不一致")
    version=proof["native"]["engine_version"]
    env={**os.environ,"KICAD_CONFIG_HOME":str(target/"config"),
         "KICAD_DOCUMENTS_HOME":str(target/"documents")}
    for kind,filename,flags in [("netlist","saved.xml",["--format","kicadxml"]),("pdf","study.pdf",[])]:
        command=[exe,"sch","export",kind,*flags,"-o",str(target/filename),str(work/src.name)]
        result,error=runner.process(command,work,env,60,log=target/(kind+".log"))
        if error or result.returncode or not (target/filename).is_file():
            raise ValueError(f"KiCad 未导出 {filename}，请核 {kind}.log")
    actual=reader.read_schematic(target/"saved.xml",work/src.name,version)
    compare=reader.compare_graphs(schematic.expected_graph(design),actual)
    if any(digest(path)!=sha or digest(work/path.name)!=sha for path,sha in snapshot.items()):
        raise decision.system_contract.ContractConflict("回读期间原件或快照已变更")
    erc=proof["verification_status"]
    report=proof["native"].get("report") or {}
    counts=report.get("counts",{})
    violations=any(counts.get(k,0) for k in ("error","warning","excluded"))
    return {"version":version,"erc":erc,"connectivity":compare,
            "reported":counts,"unknown_severities":report.get("missing_severities",[]),
            "status":"fail" if violations or compare["status"]!="pass" or erc in ("fail","review_required") else
                     "pass" if erc=="no_reported_findings" else "pending",
            "scope":"只核功能原理图和声明的逻辑引脚，ERC 不覆盖真实器件和物理封装。"}


def ngspice(out, selected, executable, experiments, experiment_names):
    exe=str(hardware_tool.local_file(executable))
    data={}
    for key in experiment_names:
        source=out/key/"input.json"
        proof=run_specialist("spice-run",[source,"--ngspice-cli",exe],out/key/"native")
        raw=proof["native"]["measurements"]
        comparison=experiments.compare(raw,selected,key)
        status="pass" if proof["verification_status"]=="pass" and all(r["agrees"] for r in comparison) else "fail"
        data[key]={"status":status,"readings":len(raw),"native":proof["verification_status"],
                   "checks":comparison,"scope":"仅指定角点或时域指标，非实物。"}
    return data


def experiment(record, out, cli, candidate_index, library=None):
    """Replay only a freshly recomputed candidate with the existing restricted runner."""
    with import_paths():
        import method_experiments
    import engineering_work
    import task_sources
    calc=iteration.validated_work(record)
    if candidate_index < 1 or candidate_index > len(calc["candidates"]):
        raise ValueError("候选序号从 1 开始，不得超出当前工作单")
    selected=calc["candidates"][candidate_index-1]
    screen=record.get("knowledge_screen",{})
    hints=[*screen.get("task_sources",[]), *screen.get("experience",{}).get("book_pages",[])]
    missing, changed=task_sources.recheck(engineering_work.Library(library), hints)
    if changed:
        raise decision.system_contract.ContractConflict("；".join(changed))
    body,spec,prediction=method_experiments.deck(calc,selected)
    exe=str(hardware_tool.local_file(cli))
    out=Path(out).absolute()
    out.mkdir(exist_ok=False)
    with (out/"experiment.cir").open("x",encoding="ascii",newline="\n") as stream:
        stream.write(body)
    store(out/"input.json",spec)
    store(out/"calculation.json",calc)
    store(out/"expected.json",prediction)
    inputs={f.name:digest(f) for f in out.iterdir()}
    result=run_specialist("spice-run",[out/"input.json","--ngspice-cli",exe],out/"native")
    if any(digest(out/k)!=v for k,v in inputs.items()):
        raise decision.system_contract.ContractConflict("实验过程中输入已改变")
    raw=result["native"]["measurements"]
    values={k:float(v["value"]) for k,v in raw.items()}
    if set(values)!=set(prediction["expected"]):
        raise ValueError("后端回读缺项")
    differences={k:abs(x-prediction["expected"][k]) for k,x in values.items()}
    match=result["verification_status"]=="pass" and all(d<=prediction["numeric_tolerance"] for d in differences.values())
    report={"schema":"hardware-method-experiment-v1","model":calc["model"],"snapshot":calc["snapshot"],
            "choice":selected["choice"],"input_kind":calc["input_kind"],"candidate_screen":selected["screen"],
            "model_agreement":match,"measurements":values,"absolute_error":differences,
            "independent_source_check":missing or ("reopened" if any(x.get("page_sha256") for x in hints) else "not_bound"),
            "prediction":prediction,"inputs_sha256":inputs,"native_evidence_sha256":digest(out/"native/evidence.json"),
            "next":"核厂商模型、版图和实物工况" if match else "回查网络、单位和工况，再调整参数或拓扑",
            "physical_validation":False,"may_release":False}
    store(out/"comparison.json",report)
    return report, 0 if match else 1


def generate(record, out, *, choice=None, kicad_cli=None, ngspice_cli=None, drawing=False):
    with import_paths():
        import prototype_schematic as schematic
        import prototype_experiments as experiments
    calc=iteration.validated_work(record)
    selected_id=schematic.validate_choice(calc,choice)
    design=schematic.graph(calc,selected_id)
    selected=calc["candidates"][selected_id]
    decks=experiments.decks(calc,selected)
    out=Path(out).absolute()
    out.mkdir(exist_ok=False)
    schematic.write_files(out,design)
    store(out/"calculation.json",calc)
    for key,(body,spec) in decks.items():
        target=out/key
        target.mkdir()
        with (target/"experiment.cir").open("x",encoding="ascii",newline="\n") as stream:
            stream.write(body)
        store(target/"input.json",spec)
    originals={f.relative_to(out).as_posix():digest(f) for f in out.rglob("*") if f.is_file()}
    summary={"schema":"study-prototype-v1","model":calc["model"],"candidate":design["candidate"],
             "snapshot":calc["snapshot"],"input_kind":calc["input_kind"],
             "checks":{},"missing":[],"issues":{},"design_limits":design["constraints"],
             "may_release":False,"may_order":False}
    for key,requested,invoke in (
            ("kicad",kicad_cli,lambda:kicad(out,design,kicad_cli,out/"eda")),
            ("ngspice",ngspice_cli,lambda:ngspice(out,selected,ngspice_cli,experiments,decks)),
            ("drawing",drawing,lambda:draw(out,design))):
        if not requested:
            summary["missing"].append(key)
            continue
        try:
            summary["checks"][key]=invoke()
        except (ValueError,KeyError,OSError,ImportError,RuntimeError,subprocess.TimeoutExpired) as exc:
            summary["issues"][key]=str(exc)[:540]
    if any(not (out/f).is_file() or digest(out/f)!=sha for f,sha in originals.items()):
        raise decision.system_contract.ContractConflict("验算期间工件已变更，原始结果不能继续使用")
    statuses=[entry["status"] for entry in summary["checks"].get("ngspice",{}).values()]
    statuses.extend(item["status"] for k,item in summary["checks"].items() if k!="ngspice")
    required_missing=any(key in summary["missing"] for key in ("kicad","ngspice"))
    readback=summary["checks"].get("kicad",{})
    summary["connectivity_matches"]=readback.get("connectivity",{}).get("status")=="pass"
    summary["simulation_agrees"]=bool(summary["checks"].get("ngspice")) and all(
        check["status"]=="pass" for check in summary["checks"]["ngspice"].values())
    if readback.get("erc")=="coverage_incomplete":
        summary["issues"]["erc_coverage"]="报告未声明完整覆盖级别。保留逐项违规统计，不自动作工程批准。"
    summary["verification"]="fail" if "fail" in statuses else (
        "pending" if summary["issues"] or required_missing or "pending" in statuses else "model_and_graph_checked")
    summary["files"]={f.relative_to(out).as_posix():digest(f) for f in sorted(out.rglob("*"))
                      if f.is_file() and "config" not in f.parts and "documents" not in f.parts}
    store(out/"prototype.json",summary)
    return summary


def draw(out, design):
    path=SKILLS/"draw-schemdraw-circuit/scripts"
    original=sys.path[:]
    try:
        sys.path.insert(0,str(path))
        import render_study
        return render_study.export(out,design)
    finally:
        sys.path[:]=original


def replay(workfile, folder, executable, destination, *, choice=None):
    # 永远重算期望网络，不用待验包自带的“通过”状态、程序或网表作为期望。
    with import_paths():
        import prototype_schematic as schematic
    calc=iteration.validated_work(decision.read_json(workfile))
    selected=schematic.validate_choice(calc,choice)
    expected=schematic.graph(calc,selected)
    if Path(folder).is_symlink():
        raise ValueError("请指定真实的单页样图目录")
    source=Path(folder).resolve(strict=True)
    destination=Path(destination).absolute()
    if destination.resolve().is_relative_to(source):
        raise ValueError("重新核验须使用原包之外的新目录")
    destination.mkdir()
    # 对原理图以外的伴随文件只用当前程序生成的可信定义，不访问包外部库。
    clean=destination/"input"
    clean.mkdir()
    schematic.write_files(clean,expected)
    expected_path=source/"study.kicad_sch"
    if expected_path.is_symlink() or not expected_path.resolve().is_relative_to(source):
        raise ValueError("原理图不能是链接或指向样图目录之外")
    checked=hardware_tool.local_file(expected_path)
    if checked.stat().st_size>2_000_000:
        raise ValueError("只接受本方法产生的单页功能样图")
    actual=checked.read_bytes()
    if len(actual)>2_000_000:
        raise ValueError("只接受本方法产生的单页功能样图")
    original=clean/"study.kicad_sch"
    before=original.read_bytes()
    changes=[]
    for f in (clean/"Study.kicad_sym",clean/"sym-lib-table",clean/"study.kicad_pro",clean/"connectivity.json",
              clean/"design-values.csv"):
        counterpart=source/f.name
        if not counterpart.is_file() or counterpart.is_symlink() or digest(f)!=digest(counterpart):
            changes.append(f.name)
    original.write_bytes(actual)
    check=kicad(clean,expected,executable,destination/"eda")
    check["source_bytes_match"]=before==actual
    check["changed_companions"]=changes
    check["scope"]="只读复算当前工作单的电路图与受控伴随文件，仿真需另跑。"
    if digest(checked)!=digest(original):
        raise decision.system_contract.ContractConflict("重验期间待验原理图已改变，旧结果无效")
    if changes or before!=actual:
        check["status"]="fail"
    store(destination/"recheck.json",check)
    return check
