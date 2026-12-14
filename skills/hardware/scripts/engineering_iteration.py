"""只读迭代。比较相同问题的两次计算、绑定证据并指出需要退回的决定。"""
import design_studies
import engineering_decision as decision
import linked_studies

Conflict = decision.system_contract.ContractConflict
LINKED = linked_studies.SOLVERS


def validated_work(record):
    if not isinstance(record,dict) or record.get("schema")!="hardware-work-v1":
        raise ValueError("需要 design_flow start --work 的原始工作单")
    prior=record.get("calculation")
    if not isinstance(prior,dict) or not prior.get("snapshot"):
        raise ValueError("工作单缺完整计算与工况快照")
    if prior.get("input_kind") not in ("example","provided") or not isinstance(prior.get("inputs"),dict):
        raise ValueError("工作单必须区分示例和实参")
    fresh=design_studies.run(prior["model"],prior["inputs"],example=prior["input_kind"]=="example")
    if fresh.get("snapshot")!=prior.get("snapshot"):
        raise Conflict("旧工作单已修改或计算口径变化，需按原始输入重算")
    if any(prior.get(k)!=fresh.get(k) for k in ("candidates","status","formula","physical_validation",
                                                "windows","boundary")):
        raise Conflict("旧工作单中的候选、判据或状态已被替换")
    return fresh


def previous(file, study, requested, example, scope):
    record=decision.read_json(file)
    old=validated_work(record)
    if study and old["model"]!=study:
        raise Conflict("前后模型不同，不能复用工作单")
    if record.get("baseline")!=scope:
        raise Conflict("旧单与本轮项目、版次或变体不同。正式 ECO 先核 impact，不继承旧工况")
    if example and old["input_kind"]!="example":
        raise ValueError("不能给真实工作单混入示例参数")
    if not requested:
        raise ValueError("比较设计时至少提供一个变化后的 --value")
    return old


def delta(previous, current):
    """签名仅衡量计算依赖。绝不继承上次的签核、库存、实验结果或操作授权。"""
    if previous["model"]!=current["model"]:
        raise Conflict("两个模型的数字结果不可互相继承")
    diff = {k:[previous["inputs"][k],v] for k,v in current["inputs"].items() if previous["inputs"][k]!=v}
    def metrics(work):
        result={}
        for candidate in work["candidates"]:
            for metric in candidate.get("metrics",[]):
                result[candidate["choice"]+"/"+metric["id"]] = metric["signature"]
        return result
    before,after=metrics(previous),metrics(current)
    same=[k for k in after if after[k]==before.get(k)]
    changed=[k for k in after if k not in same]
    return {"from_snapshot":previous["snapshot"],"changed_inputs":diff,
            "previous_status":previous["status"],"current_status":current["status"],
            "recheck":changed if (before or after) else (["whole_model"] if diff else []),
            "unchanged_numeric_checks":same,"removed":[k for k in before if k not in after],
            "old_receipt_valid_for_new_snapshot":False,
            "scope":"数值依赖相同不等于可复用验收证据。变体、正式签核、渠道库存和实测另核。"}


def supply_fit(study, report):
    """在同一母线和环境下，把每个候选自身的阻值、初始偏差和温漂代回电路。"""
    if not report or "report" not in report or not study or not study.get("snapshot"):
        return
    report.pop("eligible",None)
    if study["model"]!="bus-corners":
        report["binding"]="unbound_to_numeric_model"
        return
    proposed=study["inputs"]
    evaluated=[]
    for item in report["report"]["results"]:
        fields=item.get("card_parameters") or {}
        if not all(k in fields for k in ("ohm","tol","ppm")):
            item["design_fit"]={"status":"needs_parameters","missing":[k for k in ("ohm","tol","ppm") if k not in fields]}
            continue
        if item["conflicts"]:
            item["design_fit"]={"status":"identity_or_qualification_conflict"}
            continue
        try:
            trial=design_studies.run("bus-corners",{**proposed,**{k:fields[k] for k in ("ohm","tol","ppm")}},
                                     example=study["input_kind"]=="example")
        except (ValueError,ArithmeticError,TypeError):
            item["design_fit"]={"status":"invalid_parameters"}
            continue
        row=trial["candidates"][0]
        item["design_fit"]={"status":trial["status"],"snapshot":trial["snapshot"],
                            "changed_parameters":{key:[proposed[key],trial["inputs"][key]] for key in ("ohm","tol","ppm")
                                                  if proposed[key]!=trial["inputs"][key]},
                            "violations":row["violations"],
                            "margin_by_id":{m["id"]:[m["margin"],m["unit"]] for m in row["metrics"]}}
        if study["input_kind"]!="example" and item["status"]=="comparable" and trial["status"]=="within_model":
            evaluated.append({"mpn":item["mpn"],"channel_code":item["lcsc_code"],
                              "domestic_preference":item["domestic_preference"],
                              "new_snapshot":trial["snapshot"]})
    report.update(binding="bus-corners",model_snapshot=study["snapshot"],eligible=evaluated,
                  status="example_only" if study["input_kind"]=="example" else
                         "candidate_available" if evaluated else "no_jointly_verified_candidate",
                  automatic_selection=False,
                  scope="商品页字段用于反筛，不能覆盖原厂资格。变更阻值、偏差或温漂后须按新工况重验。")


def decide(study, loop, supply):
    """模型判定、采购资格、独立核验、实际操作和正式结论各有边界。"""
    disposition={"formal_decision":"not_assessed","operation_authorized":False}
    if study:
        disposition["input_kind"]=study["input_kind"]
        disposition["model"]=study["status"]
        disposition["inside_model"]=[v["choice"] for v in study["candidates"] if v["screen"]=="inside"]
        if study["model"]=="stencil" and study["status"]!="within_model":
            disposition["inside_model"]=[]
    if supply:
        disposition["supply"]=supply["status"]
    if loop["state"] in ("backtrack","resolve_uncertainty","model_disagreement"):
        disposition["action"]=loop["state"]
    elif study and study["status"]!="within_model":
        disposition["action"]=study["status"]
    elif study and study["input_kind"]=="example":
        disposition["action"]="example_only"
    elif supply and supply["status"] not in ("candidate_available","when_selecting_parts"):
        disposition["action"]="resolve_supply"
    elif supply and supply.get("binding")=="unbound_to_numeric_model":
        disposition["action"]="verify_part_application"
    elif study:
        disposition["action"]="verify_independently"
    else:
        disposition["action"]="compare"
    return disposition
