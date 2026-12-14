"""Connect applicable engineering references to specific work and measured decisions.

A source hit is a lead. Applicability, actual calculation, result and further evidence
are separate. No private document or host path belongs in the packaged index.
"""
from collections import Counter
from contextlib import closing
from functools import lru_cache
import json
import math
from pathlib import Path
import re
import sqlite3

import engineering_decision as decision

ROOT=Path(__file__).resolve().parents[1]
PHASE={"plan":"分配接口与预算","design":"约束候选及选料","review":"按反例查实际工件",
       "eco":"冻结差异并传播失效","verify":"绑定原工况与阈值","bringup":"分离量测伪影与物理根因",
       "release":"复核同版证据，未测项独立列明"}


@lru_cache(maxsize=1)
def policy():
    pack=decision.read_json(ROOT/"assets/knowledge-use.json")
    catalogue=decision.read_json(ROOT/"assets/review-knowledge/rules.json")
    rules={rule["id"]:rule for rule in catalogue["rules"]}
    index={name:group for group in pack["groups"] for name in group["rules"]}
    if (pack.get("schema")!="hardware-knowledge-use-v1" or len(rules)!=len(catalogue["rules"]) or
            set(index)!=set(rules) or sum(len(g["rules"]) for g in pack["groups"])!=len(index)):
        raise ValueError("工程知识映射缺规则、重复或版本错误，请先做 knowledge-audit")
    return pack,index,rules,catalogue["sources"]


def features(brief,board=False):
    functions={item["function"] for item in brief.get("blocks",[])}
    flags=set(functions)
    if brief.get("behavior",{}).get("domain")=="logic":
        flags.update(("logic_nand","experiment","device","capacitor"))
    elif "behavior" in brief:
        flags.update(("port_equations","experiment","device"))
        if brief.get("devices"):
            flags.update(("inference_active","capacitor"))
        if brief["behavior"].get("band") or brief.get("intent_mode")=="coupled":
            flags.update(("inference_band","capacitor"))
    parts=list(brief.get("parts",{}).values())
    devices=brief.get("devices",{})
    if brief.get("board",{}).get("routing",{}).get("pairs"):
        flags.add("differential")
    if board or brief.get("board"):
        flags.add("board")
    if brief.get("ports"):
        if any(str(d.get("package","HDR")).startswith("HDR") for d in brief["ports"].values()):
            flags.add("through")
    if parts or functions or devices:
        flags.add("device")
    if functions or brief.get("tests"):
        flags.add("experiment")
    kinds={row.get("kind") for row in [*parts,*devices.values()]}
    if "C" in kinds or functions&{"active_chain","logic_driver","lowpass","pwm_voltage","gain"}:
        flags.add("capacitor")
    if "board" in flags and ("IC" in kinds or "logic_nand" in flags or functions&{"logic_driver","active_chain","gain"}):
        flags.add("board_ic")
    if kinds & {"NPN","PNP"}:
        flags.add("bjt")
    return flags


def match(intent,facts=(),seeds=()):
    pack,index,rules,_=policy()
    text=re.sub(r"(?:无需|不涉及|不做|未涉及|排除|不含|不需要)[^，,。；;\n]*","",intent)
    text=text.replace("回流焊接","焊接").replace("回流焊","焊接")
    facts=set(facts)
    selected={}
    for group in pack["groups"]:
        triggers=sorted(facts.intersection(group["facts"]))
        triggers.extend(word for word in group["terms"] if decision.matches(text,word))
        if group["id"]=="pair" and "differential" in facts:
            triggers.append("routing.pairs")
        if triggers:
            for key in group["rules"]:
                selected[key]=list(dict.fromkeys(triggers))
    for key in seeds:
        if key in rules:
            selected.setdefault(key,["既有检查"])
    return selected


def outline(intent,mode,seeds,*,detail=False):
    pack,index,rules,_=policy()
    active=match(intent,seeds=seeds)
    prompts=[]
    field="design_action" if mode in ("plan","design","eco") else "check" if mode=="review" else "verification"
    seen=set()
    for key,words in active.items():
        group=index[key]["id"]
        if not detail and (group in seen or len(prompts)>=2):
            continue
        seen.add(group)
        source=rules[key]["evidence"][0]
        prompts.append({"id":key,"apply":rules[key][field],"source":[source["document_id"],source["pdf_page"]]})
    return {"screened":len(rules),"relevant":len(active),"stage":PHASE[mode],"prompts":prompts,
            "groups":list(dict.fromkeys(index[key]["id"] for key in active)),
            "next":"按实际工件复筛。原文命中、执行结果和待验证须分别记录。"}


def receipt(brief,work,material,book,*,board=False):
    import reference_index as shelf
    import design_graph
    pack,index,rules,sources=policy()
    flags=features(brief,board)
    active=match(brief["intent"],flags,work.get("rules",[]))
    if "port_equations" in flags:
        active.setdefault("filter-source-loading",["port_equations"])
    if "logic_nand" in flags:
        active.setdefault("decoupling-via-pair",["logic_nand"])
    pages={}
    topics=list(dict.fromkeys([*(index[k]["topic"] for k in active),
                               *(x for x in work.get("route",[]) if x in book["topics"])]))
    def use(row):
        marker=(row["id"],str(row["position"]))
        if marker not in pages or pages[marker]["status"]!="page_read":
            pages[marker]=row
        return marker
    # Do not trust status strings from a saved work sheet. Reopen the actual original.
    anchors={}
    for key in active:
        refs=[]
        for evidence in rules[key]["evidence"]:
            doc=evidence["document_id"]
            pg=evidence["pdf_page"]
            question=rules[key]["check"]
            row=material.read("rule",doc,pg,question,rules[key]["topics"])
            if row.get("sha256") and row["sha256"]!=sources[doc].get("source_sha256"):
                row={**row,"status":"edition_mismatch"}
                row.pop("excerpt",None)
            use(row)
            refs.append({"id":doc,"pdf_page":pg,"status":row["status"]})
        anchors[key]={"group":index[key]["id"],"step":index[key]["step"],"via":active[key],
                      "evidence":refs,"check":rules[key]["check"],"close":rules[key]["verification"]}
    coverage={}
    for key in topics:
        spec=book["topics"][key]
        chapter=material.sources(spec)
        for row in chapter:
            use(row)
        coverage[key]={"owner":spec["owner"],"question":spec["challenge"],"handoff":spec["receiver"],
                       "read_roles":sorted(set(x["role"] for x in chapter if x["status"]=="page_read")),
                       "evidence":[[x["id"],x["position"]] for x in chapter]}
    # Search the additional shelf for mechanisms that are absent from the curated
    # books. A candidate is never upgraded to a rule based on a keyword coincidence.
    import task_sources
    names = [" ".join(s for s in (d.get("manufacturer"), d.get("brand"), d["mpn"]) if isinstance(s, str))
             for d in brief.get("devices", {}).values() if isinstance(d.get("mpn"), str)]
    targeted = task_sources.resolve(material, brief["intent"], mpns=names, compact=False)
    import engineering_experience
    practice=engineering_experience.collect(material,brief["intent"],flags=flags,detail=True)
    targeted.extend(practice.get("book_pages",[]))
    for page in targeted:
        if "id" in page:
            use(page)
    leads=[]
    if material.index.is_file():
        prompts=list(dict.fromkeys([*([str(d["mpn"]) for d in brief.get("devices",{}).values() if d.get("mpn")][:3]),
                         *(book["topics"][k]["search"] for k,v in coverage.items()
                           if len(v["read_roles"])<3),*(book["topics"][k]["search"] for k in topics)]))
        for needle in prompts[:5]:
            try:
                hits=shelf.lookup(material.index,[needle],limit=2,verify=True,published_only=True)
                hits=task_sources.filter_automatic(material,brief["intent"],hits,mpns=names)
            except (ValueError,sqlite3.Error,OSError):
                leads.append({"term":needle,"status":"search_unavailable"})
                continue
            for hit in hits:
                leads.append({"term":needle,**{k:hit.get(k) for k in
                       ("name","location","sha256","source_check","use","role_hint")}})
    projects=[material.project(r) for r in book["references"] if set(r["topics"])&set(topics)]
    guidance=[]
    for entry in pack["references"]:
        if entry.get("when") and entry["when"] not in flags:
            continue
        if not set(entry["groups"])&{index[k]["id"] for k in active}:
            continue
        source=material.root/"assets/engineering-library/reference-projects/design-evidence"/entry["file"]
        local=source.resolve().is_relative_to(material.root) and not source.is_symlink()
        state="official_link_only"
        if local and source.is_file():
            state="local_file_verified" if material.intact(source,entry["sha256"]) else "source_changed"
        guidance.append({**entry,"status":state})
    return {"version":"knowledge-use-v1","rules_sha256":design_graph.fingerprint([pack,rules,sources]),
            "screened":len(rules),"eligible":len(active),"features":sorted(flags),"topics":coverage,
            "applicable":anchors,"groups":sorted({e["group"] for e in anchors.values()}),
            "page_checks":list(pages.values()),"additional_leads":leads,"primary":guidance,
            **({"task_sources": targeted} if targeted else {}),
            **({"experience": practice} if practice else {}),
            **({"semantic":material.semantic_status} if hasattr(material,"semantic_status") else {}),
            "source_warnings":[r["title"] for r in guidance if r["status"]=="source_changed"],
            "projects":[{k:v for k,v in r.items() if k in ("name","url","page","action","status","sha256")}
                        for r in projects]}


def protection(rule_id,row,action,reason):
    return {"rule":rule_id,"at":row,"action":action,"reason":reason}


def board_neighbours(graph):
    """Derive explicit pin pairs from actual model pin order, not a part name guess."""
    parts=graph["parts"]
    pairs=[]
    used=set()
    for ref,item in parts.items():
        units=item.get("models",[])
        if not units or not item.get("block"):
            continue
        for unit in units:
            if unit["type"]=="nand2":
                _,_,out,vdd,gnd=unit["order"]
            elif unit["type"] in ("inverter","buffer"):
                _,out,vdd,gnd=unit["order"]
            elif unit["type"]=="opamp" or (unit["type"]=="subckt"
                    and unit.get("ports")==["IN+","IN-","VCC","VEE","OUT"]):
                _,_,vdd,gnd,out=unit["order"]
            else:
                continue
            origin=ref+"."+vdd
            rail=item["pins"][vdd]
            result=item["pins"][out]
            for other,p in parts.items():
                if p.get("block")!=item["block"]:
                    continue
                if (p.get("purpose")=="电源去耦" and p["kind"]=="C" and rail in p["pins"].values()
                        and (not (graph.get("channels") or graph.get("logic")) or p.get("section")==ref)
                        and item["pins"][gnd] in p["pins"].values() and origin not in used and other not in used):
                    plus=next(pin for pin,net in p["pins"].items() if net==rail)
                    pairs.append(("decoupling-via-pair",origin,other+"."+plus,"bypass_mm"))
                    if "bypass_return_mm" in graph.get("board",{}).get("placement_budget",{}):
                        back=next(pin for pin,net in p["pins"].items() if net==item["pins"][gnd])
                        pairs.append(("decoupling-via-pair",ref+"."+gnd,other+"."+back,"bypass_return_mm"))
                    used.update((origin,other))
                if p["kind"]=="R" and p.get("purpose") in {"输出隔离","容性负载隔离"} and result in p["pins"].values():
                    pin=next(i for i,n in p["pins"].items() if n==result)
                    rule="si-source-termination" if unit["type"] in ("inverter","buffer") else "analog-capacitive-load"
                    pairs.append((rule,ref+"."+out,other+"."+pin,"series_mm"))
    return list(dict.fromkeys(pairs))


def constrain(graph):
    """Attach versioned project budgets only for the bounded multi-layer workflow."""
    from design_graph import number,check_fields
    cfg=graph["board"]
    if cfg.get("layers") not in (4,6):
        return []
    limits=cfg.get("placement_budget",{})
    check_fields(limits,{"bypass_mm","bypass_return_mm","series_mm"},"placement_budget")
    for key,value in limits.items():
        number(value,key,positive=True)
    existing=[dict(item) for item in cfg.get("near",[])]
    records=[]
    for rule,source,load,field in board_neighbours(graph):
        pair=[source,load]
        earlier=[n for n in existing if set(n["pins"])==set(pair)]
        maximum=min([n["max_mm"] for n in earlier]+([limits[field]] if field in limits else []) or [6.0])
        for previous in earlier:
            previous["max_mm"]=min(previous["max_mm"],maximum)
        if not earlier:
            existing.append({"pins":pair,"max_mm":maximum})
        records.append({"rule":rule,"pins":pair,"max_mm":maximum,
                        "basis":"declared" if earlier or field in limits else "prototype_assumption",
                        "scope":"元件中心距不等于布线长度，示例预算不是原厂毫米限值。"})
    graph["board"]={**cfg,"near":existing}
    return records

def evaluate(graph,brief,references,catalog):
    """Determine whether the physical graph satisfies prerequisites for the applied models."""
    events=[]
    def report(rule,at,state,text):
        events.append(protection(rule,at,state,text))
    for c in graph["choices"]:
        if "tune" in c:
            continue
        if c.get("function")=="active_chain":
            pos=c["block"]
            q=[v for v in c["settings"]["q_nominal"] if v is not None]
            report("filter-q-gain",pos,"revise" if q!=sorted(q) else "calculated",
                   f"按低 Q 前置筛选，实际名义 Q 为 {q}。负载和有限带宽另核。")
            report("filter-source-loading",pos,"calculated","源阻并入首节，末级同时包含隔离阻抗和接收端阻容。")
            report("filter-high-frequency-stopband",pos,"revise" if c["hard_conflicts"] else "screened",
                   str(c["hard_conflicts"]) if c["hard_conflicts"] else "理想频点初筛，须对照器件模型。")
        elif c.get("function")=="logic_driver":
            report("pcb-edge-rate",c["block"],"screened","复位、最大灌流与响应预算分开审查，固定阈值近似不含迟滞和封装。")
    cards={row["part"].get("lcsc_code"):row["part"] for row in catalog}
    by_id={item["id"]:item for item in brief.get("blocks",[])}
    if "behavior" in brief:
        supply=brief["behavior"].get("supply",{})
        by_id["equations"]={"function":"port_equations","supply":supply.get("net"),
                            "supply_v":supply.get("v")}
    if "equations" in by_id and brief.get("intent_mode")=="coupled":
        by_id["coupled"]=by_id["equations"]
    for ref,item in graph["parts"].items():
        block=by_id.get(item.get("block"),{})
        card=cards.get(item.get("sourcing",{}).get("lcsc_code"))
        if item["kind"]=="C" and item.get("purpose")=="滤波" and block.get("function") in ("active_chain","port_equations"):
            dielectric=(card or {}).get("parameters",{}).get("温度系数","")
            stable=dielectric.strip().upper() in ("C0G","NP0","NPO","COG")
            report("mlcc-effective-capacitance",ref,"screened" if stable else "needs_evidence",
                   ("已核 I 类介质 "+dielectric+"，仍须按实物和温度复核。") if stable else
                   "缺 I 类介质证据。不得以初始精度代替偏压、温度和老化后的有效容值。")
        if item["kind"]=="IC" and item.get("mpn") in ("TLV9002IDR","SN74AHCT1G14DBVR"):
            mpn=item["mpn"]
            supply=block.get("supply")
            high=block.get("supply_v",block.get("supply_max_v"))
            low=block.get("supply_v",block.get("supply_min_v"))
            if not supply or high is None or low is None:
                report("absolute-max-is-not-operating",ref,"needs_evidence","没有绑定器件实际供电范围")
                continue
            floor=1.8 if mpn=="TLV9002IDR" else 4.5
            state="screened" if floor<=low<=high<=5.5 else "revise"
            report("absolute-max-is-not-operating",ref,state,
                f"{mpn} 设计电源 {low:g}–{high:g} V，核对推荐范围 {floor:g}–5.5 V。")
            # The role/ordered pins are checked independently of the internal model names.
            expected=(["3","2","8","4","1"],["5","6","8","4","7"]) if mpn=="TLV9002IDR" else (["2","4","5","3"],)
            model_orders=tuple(u.get("order") for u in item.get("models",[]))
            rail_pin,gnd_pin=("8","4") if mpn=="TLV9002IDR" else ("5","3")
            if (model_orders!=expected or item["pins"].get(rail_pin)!=supply or
                    item["pins"].get(gnd_pin)!="GND"):
                report("simulation-model-coverage",ref,"revise","原厂引脚与模型次序、供电或地线不匹配")
            if block.get("function") in ("active_chain","logic_driver","port_equations"):
                bypass=[p for p in graph["parts"].values() if p.get("block")==item["block"]
                        and (block["function"]!="port_equations" or p.get("section")==ref) and
                        p.get("purpose")=="电源去耦" and set(p["pins"].values())=={supply,"GND"}]
                if not any(math.isclose(p["value"],1e-7,rel_tol=1e-6) for p in bypass):
                    report("decoupling-via-pair",ref,"needs_evidence","未见建议的 0.1 µF 就地旁路，须重新提供等效网络依据。")
    for spec in graph.get("placement_intent",[]):
        report(spec["rule"]," / ".join(spec["pins"]),"placement_requested",
               f"最大中心距 {spec['max_mm']} mm，依据 {spec['basis']}。")
    for title in references.get("source_warnings",[]):
        report("simulation-model-coverage",title,"needs_evidence","厂商依据的内容指纹与核定版本不符。")
    applied={e["rule"]for e in events}
    for key,rule in references.get("applicable",{}).items():
        if key in applied and any(s["status"] in ("edition_mismatch","source_changed_or_missing")
                                 for s in rule["evidence"]):
            report(key,"source","needs_evidence","所依据的原件或版次已变，先重新核对。")
    return events


def evidence_status(knowledge):
    """Bind only consumed files, editions and engineering policy, never the original user directory."""
    import design_graph
    use=knowledge["use"]
    pages=sorted({(row["id"],str(row["position"]),row.get("sha256",""),row["status"])
                 for row in [*use["page_checks"],*knowledge["source_pages"]]})
    official=sorted((r["title"],r["sha256"],r["status"])for r in knowledge["primary"])
    obj={"policy":use["rules_sha256"],"pages":pages,"primary":official}
    targets=[(p["id"],str(p["position"]),p["sha256"],p["page_sha256"],
              p.get("native_project",{}).get("manifest_sha256",""))
             for p in use.get("task_sources",[]) if p.get("page_sha256")]
    if targets:
        obj["bound_pages"]=sorted(targets)
    proof=[item for item in use.get("experience",{}).get("examples",[])
           if item.get("state")=="saved_observation_rechecked"]
    if proof:
        obj["layout_observations"]=proof
    return design_graph.fingerprint(obj)


def recheck_sources(knowledge,library):
    import engineering_work
    import design_graph
    import knowledge as catalogue
    material=engineering_work.Library(library)
    pack,_,rules,sources=policy()
    if "use" not in knowledge:
        return {"status":"legacy","issues":["旧包未记录引用范围"]}
    use=knowledge["use"]
    if use["rules_sha256"]!=design_graph.fingerprint([pack,rules,sources]):
        raise decision.system_contract.ContractConflict("规则或来源映射已变化，必须重新设计核对")
    issues=[]
    if use.get("experience"):
        import engineering_experience
        changes=engineering_experience.recheck(material,use["experience"])
        if changes:
            raise decision.system_contract.ContractConflict("；".join(changes))
    for row in [*use["page_checks"],*knowledge["source_pages"]]:
        if row["status"]!="page_read":
            continue
        doc=material.documents.get(row["id"])
        if not doc:
            issues.append("缺少原件 "+row["id"])
        elif (doc["source_sha256"]!=row["sha256"] or not material.intact(
                catalogue.library_path(material.root,doc["source_file"]),row["sha256"])):
            raise decision.system_contract.ContractConflict("原件版次与取证不一致 "+row["id"])
    if use.get("task_sources"):
        import task_sources
        pending,changed=task_sources.recheck(material,use["task_sources"])
        issues.extend(pending)
        if changed:
            raise decision.system_contract.ContractConflict("；".join(changed))
    from design_basis import PRIMARY
    expected={v["sha256"]:v["file"] for v in [*PRIMARY,*pack["references"]]}
    for row in knowledge["primary"]:
        if row["status"]!="local_file_verified":
            continue
        path=material.root/"assets/engineering-library/reference-projects/design-evidence"/expected[row["sha256"]]
        if not path.exists():
            issues.append("缺少厂商资料 "+row["title"])
        elif path.is_symlink() or not path.resolve().is_relative_to(material.root) or not material.intact(path,row["sha256"]):
            raise decision.system_contract.ContractConflict("厂商文件变化 "+row["title"])
    return {"status":"missing" if issues else "same","issues":sorted(set(issues)),"snapshot":evidence_status(knowledge)}


def ledger(knowledge,graph,selected,tests,layout,review,trials,ad_result):
    uses=knowledge["use"]
    events=list(selected.get("knowledge_actions",[]))
    if layout and layout.get("positions"):
        plan=layout["rules"]
        budget=plan["clearance_mm"]
        if ad_result and ad_result.get("board"):
            saved=ad_result["board"]["copper_audit"]
            events.append(protection("ipc-conductor-spacing","AD","checked" if saved["status"]=="pass" else "revise",
                                     f"工程铜距 {budget} mm，保存铜图元独立核验。绝缘与厂规须另审。"))
        if layout.get("copper",{}).get("planes"):
            events.append(protection("pcb-layer-coupling","stack","checked",
                          f'{len(plan["stack"])} 层，参考面 L{plan["references"][0]+1} 与 L{plan["references"][1]+1}，只核层序和参考关系。'))
        actual=next(t for t in layout["candidates"] if t["candidate"]==layout["selected"])
        for item in graph.get("placement_intent",[]):
            check=next((p for p in actual["local"] if set(item["pins"])==set(p["pins"])),None)
            if check:
                events.append(protection(item["rule"]," / ".join(item["pins"]),
                    "checked" if check["within"] else "revise",f'焊盘中心距 {check["actual_mm"]} / {check["max_mm"]} mm'))
        for item in layout.get("integrity",{}).get("limits",[]):
            if item["what"]=="coupled_run":
                for rule in ("differential-spacing","differential-skew","differential-symmetry"):
                    events.append(protection(rule," / ".join(item["nets"]),"checked" if item["ok"] else "revise",
                                             str(item)[:250]))
                continue
            rule={"reference_projection":"pcb-return-path","return_via":"pcb-return-path",
                  "sense_tree":"opamp-feedback-impedance","feedback_arm":"opamp-feedback-impedance",
                  "bypass_path":"decoupling-via-pair"}.get(item["what"],"pcb-layer-coupling")
            events.append(protection(rule,item.get("net","board"),"checked" if item["ok"] else "revise",
                                     str(item)[:250]))
    if review:
        events.append(protection("drc-rule-coverage","ecad","report_only",str(review["native"])))
    if ad_result:
        events.append(protection("ipc-land-density","AD","report_only",
                                 ad_result["status"]+"，实体读回不代表已核 IPC 工艺等级"))
    for test in tests:
        if test.get("time_step_check"):
            rec=test["time_step_check"]
            events.append(protection("simulation-model-coverage",test["id"],"checked" if rec["status"]=="consistent"
                                     else "needs_evidence",f'快速混合瞬态的最大步长减半，最大测值差 {max(rec["deltas"].values(),default=0):.4g}。'))
        events.append(protection("simulation-model-coverage",test["id"],
                      "checked" if test["status"]=="pass" else "needs_evidence",test["status"]))
        if test.get("ac_check"):
            delta=max(abs(t["analytic"]-t["native"]) for t in test["ac_check"])
            events.append(protection("filter-high-frequency-stopband",test["id"],
                "checked" if test["status"]=="pass" else "needs_evidence",f"独立方程与数值解最大差值 {delta:.5g}"))
    for transition in (layout or {}).get("integrity",{}).get("return_coverage",{}).get("items",[]):
        if transition["status"] in ("review","outside"):
            events.append(protection("pcb-return-path",transition["net"],"needs_evidence",
                f'换层 {transition["xy"]}，最近接地 {transition["nearest_ground_mm"]} mm，须核该网实际边沿与回流。'))
    touched={e["rule"] for e in events if e["action"] in ("calculated","checked","revise")}
    partial={e["rule"] for e in events if e["action"]=="needs_evidence"}
    # An event documents the narrow check. It never closes the whole source rule.
    partial.update(touched & {"decoupling-via-pair","pcb-return-path","pcb-edge-rate","simulation-model-coverage"})
    all_rules=uses["applicable"]
    review_only=[{"rule":k,"action":v["close"],"reason":"需专项或实测，当前模型未关闭"}
                 for k,v in all_rules.items() if k not in touched or k in partial]
    return {"schema":"hardware-knowledge-ledger-v1","graph_sha256":graph["snapshot"],
            "rules_sha256":uses["rules_sha256"],"knowledge_sha256":evidence_status(knowledge),
            "screened":uses["screened"],
            "applicable":len(all_rules),"actual_actions":len(events),
            "applied_rules":sorted(touched & set(all_rules)),"partial_rules":sorted(partial & set(all_rules)),
            "closure":"not_assessed","screened_only":sorted({e["rule"]for e in events if e["action"]=="screened"}-touched),
            "events":events,"unresolved":review_only,
            **({"experience":uses["experience"]} if uses.get("experience") else {}),
            "read_pages":knowledge["verified_pages"],
            "source_gaps":[{"document":r["id"],"page":r["position"],"status":r["status"]}
                            for r in uses["page_checks"] if r["status"]!="page_read"],
            "eliminations":[{"trial":t["trial"],"conflicts":t.get("hard_conflicts",[]),
                           "metrics":t.get("failed_metrics",[]),"models":t.get("model_gaps",[]),
                           "tests":t.get("rejected_tests",[])} for t in trials if t["state"]=="rejected"],
            "scope":"规则关联、机械核查和需实测验证各自独立。关联或阅读不能关闭风险。"}


def audit(library,*,full=False):
    """Enumerate the knowledge actually addressable at the selected root, without network access."""
    import engineering_work as work
    import knowledge
    import reference_index as shelf
    pack,index,rules,sources=policy()
    material=work.Library(library)
    book=work.playbook()
    problems=[]
    reads={}
    roles=Counter()
    docs=set()
    for key,rule in rules.items():
        topic=index[key]["topic"]
        if topic not in book["topics"] or not rule["evidence"]:
            problems.append(key+" 缺少专项或来源")
        for ev in rule["evidence"]:
            code=ev["document_id"]
            docs.add(code)
            record=material.read("rule",code,ev["pdf_page"],rule["check"],rule["topics"])
            if record.get("sha256") and sources[code]["source_sha256"]!=record["sha256"]:
                problems.append(f"{code} 版次变化")
            reads[code,str(ev["pdf_page"])]=record["status"]
    for topic,spec in book["topics"].items():
        for row in material.sources(spec):
            reads[row["id"],str(row["position"])]=row["status"]
            if row["status"]=="page_read":
                roles[row["role"]]+=1
    local=0
    if full:
        for key,doc in material.documents.items():
            if doc.get("source_file") and material.intact(knowledge.library_path(material.root,doc["source_file"]),
                                                          doc["source_sha256"]):
                local+=1
            else:
                problems.append("原件或摘要异常 "+key)
    shelf_info={"state":"not_installed"}
    if material.index.exists():
        with closing(shelf.connect(material.index)) as db:
            shelf_info={"state":"available","distinct_files":db.execute(
                "SELECT COUNT(DISTINCT sha) FROM files WHERE asset!=''").fetchone()[0],
                "units":db.execute("SELECT COUNT(*) FROM units").fetchone()[0],
                "catalogue_only":db.execute("SELECT COUNT(*) FROM files WHERE asset=''").fetchone()[0]}
            if full:
                ok=0
                for rec in db.execute("SELECT DISTINCT asset,sha FROM files WHERE asset!=''"):
                    target=material.index.parent/rec["asset"]
                    if (Path(rec["asset"]).is_absolute() or not target.resolve().is_relative_to(material.root)
                            or target.is_symlink() or not material.intact(target,rec["sha"])):
                        problems.append("附加资料缺失或改变 "+rec["sha"][:16])
                    else:
                        ok+=1
                shelf_info["verified_paths"]=ok
    primary=[]
    for record in pack["references"]:
        path=material.root/"assets/engineering-library/reference-projects/design-evidence"/record["file"]
        present=path.exists()
        if present and (not path.resolve().is_relative_to(material.root) or path.is_symlink()
                        or not material.intact(path,record["sha256"])):
            problems.append("外部原件已改变 "+record["title"])
        primary.append({"title":record["title"],"present":present})
    import task_sources
    import mechanism_reasoning
    mechanisms=mechanism_reasoning.audit(material,full)
    problems.extend(mechanisms["issues"])
    task_report = task_sources.inspect_catalogue(material, full=full)
    problems.extend(task_report.get("issues", []))
    import engineering_experience
    import semantic_library
    practice=engineering_experience.audit(material,full)
    problems.extend(practice["issues"])
    try:
        semantic=semantic_library.info(material.root,verify=full)
    except (OSError,ValueError,KeyError,TypeError,AttributeError):
        semantic={"status":"unavailable"}
        problems.append("向量与本地书目或摘要不一致，需重新维护")
    statuses=Counter(reads.values())
    supplement_missing=bool(full and mechanisms['supplement'].get('missing'))
    state="conflict" if problems else ("local_verified" if not supplement_missing and material.documents and len(statuses)==1
             and "page_read" in statuses and not practice["not_installed"]
             and all(x["present"]for x in primary) else "partial")
    return {"status":state,"topics":len(book["topics"]),"groups":len(pack["groups"]),
            "routed_rules":len(index),"cited_documents":len(docs),
            "originals":len(material.documents),"verified_originals":local if full else None,
            "unique_pages":len(reads),"page_status":dict(statuses),"roles":dict(roles),
            "pending_pages":[[k,p,v] for (k,p),v in reads.items() if v!="page_read"],
            "shelf":shelf_info,"primary":primary,"issues":problems,
            "experience":practice,"semantic":semantic,"mechanisms":mechanisms,
            **({"task_sources": task_report} if task_report else {}),
            "boundary":"只证明可定位且复核的资料。任务实际执行和未闭合项看 knowledge-ledger.json。"}
