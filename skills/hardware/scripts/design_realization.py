"""From functional goals or a pin list to one traceable, editable experimental design.

The CLI orchestrates specialists. It never writes a shared library, orders parts, or drives a desktop.
"""
from __future__ import annotations
import csv
import json
import math
from pathlib import Path
import re
import sys
import time

import engineering_decision as decision
import hardware_tool

SKILLS=Path(__file__).resolve().parents[2]
for specialist in ("design-and-review-circuit","draw-schemdraw-circuit","pcb-layout-review",
                   "component-sourcing","hardware-design-review"):
    sys.path.insert(0,str(SKILLS/specialist/"scripts"))
import design_graph as circuit
import synthesize
import fit_parts
import graph_spice
import graph_kicad
import land_patterns
import board_candidate
import check_design_project as ecad
import design_feedback as feedback
import ac_crosscheck

read=decision.read_json
write=ecad.write
file=hardware_tool.local_file



def checked_dir(value):
    return file(value,directory=True) if value is not None else None


def new_folder(value):
    out=file(value,input_file=False,directory=True)
    out.mkdir()
    return out


def engine(value,kind):
    if value is None:
        return None
    path=file(value)
    if path.name.lower() not in ({"kicad-cli","kicad-cli.exe"} if kind=="eda" else
                                 {"ngspice","ngspice.exe","ngspice_con.exe"}):
        raise ValueError("仅接受显式指定的本机 kicad-cli 或 ngspice 离线后端")
    return path


def payload(graph,trial,selection):
    return {"trial":trial,"graph_sha256":graph["snapshot"],"material_signature":feedback.signature(graph),
            "choices":[{k:x[k] for k in ("block","topology","settings","hard_conflicts","confirm","device_candidate",
                       "tune","value","next_experiment") if k in x} for x in graph["choices"]],
            "components":len(graph["parts"]),"nets":len(graph["nets"]),
            "qualified_domestic":sum(g["selection"] is not None and g["selection"]["domestic_preference"]
                                        for g in selection["groups"]),
            "missing_refs":selection["missing_refs"],"stock_observed":selection["all_observed"]}


def decide(row,reports,conflicts,gaps,has_catalog,invalid):
    failed=[f'{test["id"]}.{key}' for test in reports
            for key,datum in test.get("measurements",{}).items() if datum.get("status")=="fail"]
    statuses=[x["status"] for x in reports]
    trial_ok=bool(reports) and all(x=="pass" for x in statuses)
    if invalid or conflicts or failed or "fail" in statuses:
        state="rejected"
    elif not trial_ok or gaps or (has_catalog and not row["stock_observed"]):
        state="open"
    else:
        state="simulated"
    row.update(state=state,model_gaps=gaps,hard_conflicts=conflicts,failed_metrics=failed,
               stale_hardware=invalid,experiments=len(reports),
               verified_metrics=sum(x.get("status")=="pass" for t in reports for x in t.get("measurements",{}).values()),
               simulation="pass" if trial_ok else "fail" if "fail" in statuses else "unverified")
    return row


def score(row):
    # Model violations cannot be offset by lower cost, stock or a simpler PCB.
    return ({"simulated":0,"open":1,"rejected":2}[row["state"]],row["simulation"]!="pass",
            len(row["hard_conflicts"]),len(row["missing_refs"]),not row["stock_observed"],
            len(row["model_gaps"]),row["components"],-row["qualified_domestic"],-row["margin"],row["trial"])


def save_bom(path,graph):
    def cell(value):
        s=str(value if value is not None else "")
        return "'"+s if s.lstrip().startswith(("=","+","-","@")) else s
    with path.open("x",encoding="utf-8-sig",newline="") as stream:
        out=csv.writer(stream)
        out.writerow(("位号","值","用途","品牌","完整型号","渠道料号","商品页","封装","封装依据","实际脚号与网络"))
        for ref,item in graph["parts"].items():
            s=item.get("sourcing",{})
            row=(ref,item["display"],item.get("purpose"),s.get("brand"),s.get("mpn",item.get("mpn")),
                 s.get("lcsc_code"),s.get("product_url"),item["package"],graph["land_patterns"][ref]["source"],
                 " ".join(f"{p}:{n or 'NC'}" for p,n in item["pins"].items()))
            out.writerow([cell(v) for v in row])


def file_list(path):
    result={}
    for p in sorted(path.rglob("*")):
        rel=p.relative_to(path)
        if (rel.as_posix()=="manifest.json" or any(part in {"config","documents","source-copy"} for part in rel.parts)
                or p.suffix==".log" or not p.is_file()):
            continue
        if p.is_symlink() or not p.resolve().is_relative_to(path.resolve()):
            raise ValueError("设计包包含外部链接")
        result[rel.as_posix()]=circuit.digest(p)
    return result


def old_design(folder,expect):
    base=checked_dir(folder)
    manifest=file(base/"manifest.json")
    if not re.fullmatch("[a-f0-9]{64}",expect or "") or circuit.digest(manifest)!=expect:
        raise ValueError("原交付清单缺少独立 SHA-256 或其摘要已变更")
    frozen=read(manifest)
    if frozen.get("schema")!="hardware-experiment-v1":
        raise ValueError("不是可复核的设计包")
    existing=file_list(base)
    if frozen["files"]!=existing:
        bad=[k for k in sorted(set(existing)|set(frozen["files"])) if existing.get(k)!=frozen["files"].get(k)]
        raise decision.system_contract.ContractConflict("旧设计或回执已改变，停止沿用 "+", ".join(bad[:6]))
    graph=circuit.verify_graph(read(base/"graph.json"))
    brief=read(base/"brief.json")
    if frozen["graph_sha256"]!=graph["snapshot"] or graph["brief_sha256"]!=circuit.fingerprint(brief):
        raise decision.system_contract.ContractConflict("原输入与图谱不一致")
    return base,graph,brief


def replay_constraints(brief,graph,source_plan):
    if brief["behavior"].get("domain")=="logic":
        from logic_synthesis import trace
    else:
        from port_evidence import trace
    return trace(brief,graph,source_plan)


def recheck(args,brief,exe,ng,models):
    base,graph,original=old_design(args.recheck,args.expect)
    if circuit.fingerprint(brief)!=circuit.fingerprint(original):
        raise decision.system_contract.ContractConflict("重验输入与设计基线不一致，须按新需求另起版本")
    import knowledge_use
    books=knowledge_use.recheck_sources(read(base/"knowledge.json"),args.library)
    rebuilt=synthesize.realize(brief,tuple(graph["choices"]))
    if "behavior" in brief:
        keys=("channels","logic","firmware","placement_intent")
        if any(rebuilt.get(key)!=graph.get(key) for key in keys):
            raise decision.system_contract.ContractConflict("分件、接口或布局约束与原意不符")
        trace=replay_constraints(brief,graph,read(base/"knowledge.json"))
        if circuit.fingerprint(trace)!=circuit.fingerprint(read(base/"constraints.json")):
            raise decision.system_contract.ContractConflict("独立实脚验算与原始约束回执不符")
    for ref,item in graph["parts"].items():
        raw={k:v for k,v in item.items() if k!="sourcing"}
        if rebuilt["parts"].get(ref)!=raw:
            raise decision.system_contract.ContractConflict("物理器件与原需求复算结果不一致 "+ref)
    if any(rebuilt[k]!=graph[k] for k in ("nets","tests","project","packages","board")):
        raise decision.system_contract.ContractConflict("实际网络、模型试验或项目约束和复算不一致")
    out=new_folder(args.output_dir)
    project=base/"project"
    # Re-create drawing and library intent in a new folder. Never run scripts from a design packet.
    target=out/"rebuilt"
    target.mkdir()
    metadata=graph_kicad.generate(target,graph)
    if (project/"Design.kicad_pcb").is_file():
        board_candidate.build(target,graph,metadata)
    saved=file_list(project)
    if saved!=file_list(target):
        raise decision.system_contract.ContractConflict("原生工程与重新综合的工程不同，需重新评审版本")
    review=ecad.evidence(project,graph,metadata,out/"ecad",exe,(target/"Design.kicad_pcb").is_file())
    write(out/"ecad.json",review)
    results=graph_spice.experiments(graph,out,ng,models)
    write(out/"measurements.json",results)
    if (base/"altium.json").is_file() and read(base/"altium.json")["status"]=="offline_readback":
        ad_layout=read(base/"layout.json") if (base/"layout.json").exists() else None
        ad=altium_pack(base/"altium",graph,ad_layout,read(base/"catalog.json"),readback=True)
        write(out/"altium-reopened.json",ad)
    if file_list(base)!=read(base/"manifest.json")["files"]:
        raise decision.system_contract.ContractConflict("独立复验过程中原件已变化")
    prior=read(base/"decision.json")
    status=("rejected" if review["status"]=="fail" or any(t["status"]=="fail" for t in results)
            else "reproduced" if results and all(t["status"]=="pass" for t in results)
            and (review["status"]=="graph_checked" or (not exe and (out/"altium-reopened.json").is_file()))
            and prior["status"]=="candidate_checked" and books["status"]!="missing" else "needs_evidence")
    report={"status":status,"graph_sha256":graph["snapshot"],"original_sha256":args.expect,
            "hardware_tested":False,"production_release":False,"inventory_rechecked":False,"knowledge":books}
    write(out/"recheck.json",report)
    return report


def starting_point(args,brief):
    if args.previous or args.observations or args.expect:
        if not args.previous or not args.observations or not args.expect:
            raise ValueError("回流需要 --previous、--expect 和 --observations")
        _,old,original=old_design(args.previous,args.expect)
        if circuit.fingerprint(brief)!=circuit.fingerprint(original):
            raise decision.system_contract.ContractConflict("观测须绑定原需求，禁止静默改动验收阈值")
        return feedback.load(args.observations,old,brief)
    return brief,None


def next_actions(graph,selection,eda,board,experiment):
    todo=[]
    if not selection["all_observed"]:
        todo.append("核缺项、完整型号和实时可售量，库存不足时返回参数或拓扑候选。")
    if selection["groups"] and any(g["selection"] and g["selection"]["gaps"] for g in selection["groups"]):
        todo.append("原厂身份、资格、寿命和采购步长等以 sourcing.json 各行待核项为准。")
    if any(item["kind"]=="C" for item in graph["parts"].values()):
        todo.append("核具体料号的有效电容、直流偏压与温度漂移是否落在角点内。")
    if not experiment or not all(t["status"]=="pass" for t in experiment):
        todo.append("按试验缺口补模型或台架辨识，重测失败的工况。")
    if board:
        todo.append("核板框、回流、去耦回路、孔公差、三维装配、热与工厂规则。")
    if eda["native"]!="pass":
        todo.append("对照实际规则配置复核 ERC/DRC 的覆盖范围及排除项。")
    todo.append("样板测量须另绑板号、固件、测点、量程、条件和不确定度。")
    return todo


def steer(brief,candidates,index,record,current):
    """Promote a different realization of the failed stage, keeping other blocks fixed.

    Do not prune whole-system tests, and never loosen numerical targets in response.
    """
    blocks=brief.get("blocks",[])
    if len(blocks)<2 or index>=len(candidates) or not record.get("rejected_tests"):
        return
    tagged=[]
    for key in record["rejected_tests"]:
        owners=[i for i,b in enumerate(blocks) if key.startswith(b["id"]+"_")]
        if len(owners)==1 and key not in {t["id"] for t in brief.get("tests",[])}:
            tagged.extend(owners)
    focus=set(tagged)
    if not focus:
        return
    visited={i:{row[i].get("topology") for row in candidates[:index]} for i in focus}
    def merit(j):
        option=candidates[j]
        same=sum(option[k]==current[k] for k in focus)
        stale=sum(option[k].get("topology") in visited[k] for k in focus)
        collateral=sum(option[k]!=current[k] for k in range(len(option)) if k not in focus)
        return (sum(bool(t.get("hard_conflicts")) for t in option),same,stale,collateral,
                sum(bool(t.get("confirm")) for t in option),j)
    best=min(range(index,len(candidates)),key=merit)
    if merit(best)[1]==len(focus):
        return
    record["retry"]={"failed_blocks":[blocks[i]["id"] for i in sorted(focus)],
        "from_queue":best+1,"next_trial":index+1,
        "change":[{"id":blocks[i]["id"],"from":current[i]["topology"],
                   "to":candidates[best][i]["topology"]} for i in sorted(focus)],
        "unchanged_requirements":True,"scope":"按失败测点选择不同拓扑或参数，整机试验仍需重跑。"}
    candidates.insert(index,candidates.pop(best))


def solve(args):
    brief=read(file(args.brief))
    circuit.validate_brief(brief)
    exe=engine(args.kicad_cli,"eda")
    ng=engine(args.ngspice_cli,"spice")
    models=checked_dir(args.models)
    if args.recheck:
        if args.previous or args.observations or args.catalog or args.board or args.assets or args.knowledge or args.view or getattr(args,"altium",False):
            raise ValueError("重验复用原工件，不重新选料、改板或追加工况")
        return recheck(args,brief,exe,ng,models)
    if not 1<=args.max_trials<=32:
        raise ValueError("仿真预算为 1 至 32 个方案，超过时先缩小参数包络")
    brief,back=starting_point(args,brief)
    assets=checked_dir(args.assets)
    catalog=read(file(args.catalog)) if args.catalog else []
    if assets and not catalog:
        raise ValueError("供应封装须先绑定准确商品和库存快照")
    basis=None
    if args.knowledge:
        basis=read(file(args.knowledge))
        if not isinstance(basis,dict):
            raise ValueError("知识工作单需要对象")
    import design_basis
    import knowledge_use
    library=args.library
    if library is not None and library.name=="engineering-library" and library.parent.name=="assets":
        library=library.parents[1]
    source_plan=design_basis.obtain(brief,library,basis,board=args.board)
    from port_synthesis import Infeasible
    try:
        candidates,coverage=synthesize.plan(brief)
    except Infeasible as cause:
        result={"status":"rejected","message":str(cause),"counterexample":cause.witness,
                "examined":0,"hardware_tested":False,"production_release":False}
        out=new_folder(args.output_dir)
        for filename,data in (("brief",brief),("knowledge",source_plan),("decision",result),
                              ("exploration",[result]),("trials",[])):
            write(out/(filename+".json"),data)
        return result
    out=new_folder(args.output_dir)
    write(out/"brief.json",brief)
    write(out/"exploration.json",coverage)
    if back:
        write(out/"feedback.json",back)
    write(out/"knowledge.json",source_plan)
    if catalog:
        write(out/"catalog.json",catalog)
    if not candidates:
        unmet={"status":"needs_evidence","examined":0,"hardware_tested":False,"production_release":False,
               "message":"所给器件、误差包络和模型范围内未找到完整候选。检查 exploration.json，不能推断规格本身无解。"}
        write(out/"decision.json",unmet)
        write(out/"trials.json",[])
        return unmet
    now=time.time()
    trials=[]
    winners=[]
    for i in range(1,min(len(candidates),args.max_trials)+1):
        choice=candidates[i-1]
        folder=out/f"trial-{i:02d}"
        folder.mkdir()
        try:
            graph=synthesize.realize(brief,choice)
        except ValueError as exc:
            # A reduced topology may lack a return/supply required by an external port.
            # Do not delete a user pin or block the rest of the bounded search.
            if len(candidates)==1 or not str(exc).startswith("悬空网络 "):
                raise
            trials.append({"trial":i,"state":"rejected","choices":list(choice),"failed_metrics":[],
                           "missing_refs":[],"hard_conflicts":[str(exc)],"simulation":"not_run"})
            continue
        selected=fit_parts.fit(graph,catalog,brief.get("stock",{}),now=now)
        graph["land_patterns"]=land_patterns.resolve(graph,assets)
        if args.board and getattr(args,"altium",False):
            graph["overlay_profile"]="top-horizontal-v2"
        graph["snapshot"]=circuit.freeze(graph)
        record=payload(graph,i,selected)
        invalid=bool(back and back.get("invalidate")==record["material_signature"])
        conflicts=[name for c in choice for name in c.get("hard_conflicts",[])]
        gaps=[name for c in choice for name in c.get("confirm",[])]
        actions=knowledge_use.evaluate(graph,brief,source_plan["use"],catalog)
        if "behavior" in brief:
            trace=replay_constraints(brief,graph,source_plan)
            actions.extend(trace["events"])
            write(folder/"constraints.json",trace)
        record["knowledge_actions"]=actions
        conflicts.extend(f'{e["at"]} {e["reason"]}' for e in actions if e["action"]=="revise"
                         and e["rule"]!="filter-high-frequency-stopband")
        gaps.extend(f'{e["at"]} {e["reason"]}' for e in actions if e["action"]=="needs_evidence")
        record["margin"]=min((c["worst_relative_margin"] for c in choice if "worst_relative_margin" in c),default=0)
        write(folder/"graph.json",graph)
        write(folder/"sourcing.json",selected)
        if invalid or conflicts:
            tests=[]
        else:
            tests=graph_spice.experiments(graph,folder,ng,models)
        write(folder/"measurements.json",tests)
        if tests and all(t["status"]=="pass" for t in tests):
            check=ac_crosscheck.endpoint_scan(graph)
            if check:
                write(folder/"tolerance.json",check)
                record["endpoint_status"]=check["status"]
                if check["status"]=="scope_limit":
                    gaps.append("角点规模超出内置枚举范围，按风险拆分并复验")
                for point in check["ranges"]:
                    if not point["inside"]:
                        gaps.append(f'{point["hz"]:g} Hz 标称通过，但容差端点范围 {point["min"]:.5g} 至 {point["max"]:.5g} 越界')
        record["rejected_tests"]=[t["id"] for t in tests if t["status"]=="fail"]
        decide(record,tests,conflicts,gaps,bool(catalog),invalid)
        if record["state"]=="rejected" and i<args.max_trials:
            steer(brief,candidates,i,record,choice)
        trials.append(record)
        if record["state"]!="rejected":
            winners.append((score(record),graph,selected,tests,record))
    write(out/"trials.json",trials)
    if not winners:
        rejection={"status":"rejected","examined":len(trials),"remaining":len(candidates)-len(trials),
                   "message":"本次预算内没有可推进的方案，详见 trials.json。未断言全局无解。",
                   "hardware_tested":False,"production_release":False}
        write(out/"decision.json",rejection)
        if args.view:
            import design_view
            design_view.build(out)
        return rejection
    _,graph,selection,tests,chosen=min(winners,key=lambda row:row[0])
    project=out/"project"
    project.mkdir()
    write(out/"graph.json",graph)
    if "behavior" in brief:
        write(out/"constraints.json",read(out/f"trial-{chosen['trial']:02d}"/"constraints.json"))
    if graph.get("firmware"):
        write(out/"firmware-interface.json",graph["firmware"])
    write(out/"sourcing.json",selection)
    write(out/"observation-template.json",feedback.template(graph))
    save_bom(out/"engineering-bom.csv",graph)
    if catalog:
        write(out/"ad-fields.json",fit_parts.render_selection(out,graph,catalog))
    metadata=graph_kicad.generate(project,graph)
    write(out/"library.json",metadata)
    board=None
    if args.board:
        try:
            board=board_candidate.build(project,graph,metadata)
        except ValueError as exc:
            board={"bounded":False,"error":str(exc)}
        write(out/"layout.json",board)
    review=ecad.evidence(project,graph,metadata,out/"ecad",exe,(project/"Design.kicad_pcb").is_file())
    write(out/"ecad.json",review)
    ad_result=None
    if getattr(args,"altium",False):
        try:
            ad_result=altium_pack(out/"altium",graph,board,catalog,assets)
        except (ValueError,ImportError,KeyError,OSError,TypeError,IndexError) as exc:
            ad_result={"status":"needs_evidence","reason":str(exc),"native_ad":"not_run"}
        write(out/"altium.json",ad_result)
    ad_ok=bool(ad_result and ad_result["status"]=="offline_readback")
    ready=((review["status"]=="graph_checked" if exe or not ad_ok else ad_ok)
           and (not ad_result or ad_ok) and chosen["state"]=="simulated"
           and (not args.board or board["bounded"]) and not metadata["missing"] and selection["all_observed"]
           and not any(x["basis"]=="provisional" for x in graph["land_patterns"].values())
           and not (back and back["ambiguous"]))
    state="rejected" if review["status"]=="fail" else "candidate_checked" if ready else "needs_evidence"
    result={"schema":"hardware-design-decision-v1","status":state,"project":graph["project"],
            "selected":chosen["trial"],"graph_sha256":graph["snapshot"],"examined":len(trials),
            "remaining":len(candidates)-len(trials),"candidate_search_bounded":True,
            "hardware_tested":False,"production_release":False,"stock_observed":selection["all_observed"],
            "scope":"工程样件的数值与保存态检查，非物料资格确认",
            "supply_qualification":"comparable" if all(g["selection"] and g["selection"]["status"]=="comparable"
                                                     for g in selection["groups"]) else "pending",
            "domestic_preference_applied":chosen["qualified_domestic"]>0,
            "board_requested":args.board,"native_status":review["native"],
            "read_pages":source_plan["verified_pages"],"source_plan":"knowledge.json",
            "verified_metrics":chosen["verified_metrics"],"checks":review["status"],
            "decision_basis":"先排除硬冲突和量测失败，再核库存及模型缺项，同级少件优先，按最小相对裕量决胜。",
            "todo":next_actions(graph,selection,review,board,tests)}
    if ad_result:
        result["altium"]={"status":ad_result["status"],"project":"altium/Design.PrjPcb" if ad_ok else None,
                          "native_ad":"not_run"}
        if not ad_ok:
            result["todo"].insert(0,ad_result["reason"])
        else:
            result["todo"].append("AD 已做保存文件核查。另经许可执行原生编译、规则检查和三维视口复核。")
    if chosen.get("model_gaps"):
        result["todo"][:0]=chosen["model_gaps"]
    if board and not board["bounded"]:
        result["todo"].insert(0,board.get("error") or "布局贴近要求或布线不满足，先改布局再重验。")
    usage=knowledge_use.ledger(source_plan,graph,chosen,tests,board,review,trials,ad_result)
    if "behavior" in brief:
        usage["initial_search"]=coverage
        usage["elimination_scope"]="eliminations 只列实跑后淘汰的方案。节点、状态和保守预算筛选独立保存在 initial_search。"
    write(out/"knowledge-ledger.json",usage)
    result["knowledge_use"]={"path":"knowledge-ledger.json","rules_with_events":len(usage["applied_rules"]),
                             "not_automated":len(set(source_plan["use"]["applicable"])-set(usage["applied_rules"])),
                             "needs_review":len(usage["unresolved"]),"closure":usage["closure"]}
    write(out/"decision.json",result)
    if args.view:
        import design_view
        design_view.build(out)
    manifest={"schema":"hardware-experiment-v1","graph_sha256":graph["snapshot"],"files":file_list(out)}
    write(out/"manifest.json",manifest)
    return {**result,"manifest_sha256":circuit.digest(out/"manifest.json"),"directory":str(out)}


def altium_pack(folder,graph,layout,catalog,assets=None,*,readback=False):
    sys.path.insert(0,str(SKILLS/"altium-library/scripts"))
    try:
        import check_ad_project
        import graph_altium
    except ImportError as exc:
        raise ValueError("AD 文件后端需要 altium-monkey 和 olefile。"+str(exc)) from exc
    rows,gaps=fit_parts.selection_rows(graph,catalog)
    if gaps or not rows or any(not row.specific_description for row in rows):
        raise ValueError("AD 需要完整、可回读的真实物料和描述 "+str(gaps))
    bound={row.lcsc_code:row for row in rows}
    if readback:
        return check_ad_project.check(folder,graph,layout,bound)
    if not assets:
        raise ValueError("AD 实验工程需要 --assets 对应准确物料的封装与 STEP 来源")
    try:
        import OCP
    except ImportError as exc:
        raise ValueError("AD 模型几何验证需要 OCCT / OCP 环境") from exc
    folder.mkdir()
    result=graph_altium.build(folder,graph,layout,bound,assets)
    write(folder/"project-readback.json",result)
    return result


def ad_project(args):
    source,graph,brief=old_design(args.packet,args.expect)
    layout=read(source/"layout.json") if (source/"layout.json").is_file() else None
    if layout and (not layout.get("copper") or not layout["bounded"]):
        raise ValueError("缺少冻结的有效铜图元，先以相同需求重新布板，不猜接法")
    catalog=read(source/"catalog.json")
    if args.readback:
        folder=checked_dir(args.readback)
        try:
            report=altium_pack(folder,graph,layout,catalog,readback=True)
        except (KeyError,TypeError,ValueError,IndexError) as exc:
            raise decision.system_contract.ContractConflict("AD 交付核验未通过 "+str(exc)) from exc
        out=new_folder(args.output_dir)
        write(out/"reopened.json",report)
    else:
        folder=file(args.output_dir,input_file=False,directory=True)
        report=altium_pack(folder,graph,layout,catalog,checked_dir(args.assets))
    return {"status":report["status"],"path":str(folder/"Design.PrjPcb"),
            "hashes":report["sha256"],"board":report["board"],"scope":report["scope"]},0


def ad_export(args):
    try:
        source,graph,_=old_design(args.packet,args.expect)
        assets=checked_dir(args.assets)
        rows,gaps=fit_parts.selection_rows(graph,read(source/"catalog.json"))
        if gaps or any(not row.specific_description for row in rows):
            raise ValueError("AD 字段需先完成专项核对 "+str(gaps))
        sys.path.insert(0,str(SKILLS/"altium-library/scripts"))
        import graph_library
        import altium_monkey
        import OCP
        out=new_folder(args.output_dir)
        result=graph_library.candidate(graph,{row.lcsc_code:row for row in rows},assets,out)
        write(out/"library-readback.json",result)
        return {"state":result["state"],"symbols":result["symbols"],"sha256":result["sha256"],
                "directory":str(out),"scope":result["scope"]},0
    except ImportError as exc:
        raise ValueError("仅 AD 候选输出需要 altium-monkey、olefile 与 OCP 的兼容环境。"+str(exc)) from exc


def dispatch(args):
    try:
        result=solve(args)
    except (IndexError,AttributeError) as exc:
        raise ValueError("输入缺字段、类型不符或图谱不完整 "+str(exc)) from exc
    return result,{"rejected":1,"candidate_checked":0,"reproduced":0}.get(result["status"],2)
