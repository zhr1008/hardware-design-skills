"""Independently stamp the synthesized physical netlist and relate the result to sources."""
from __future__ import annotations
from itertools import product
from math import isclose
from collections import defaultdict

from design_graph import fingerprint, verify_graph
import ac_crosscheck
import port_synthesis as inference


def dc(brief,graph):
    """Stamp every real branch, including shared source impedances, before accepting a plan."""
    b=brief["behavior"]
    matrix=inference.matrix(b)
    nodes=b["inputs"]
    active=any(p["kind"]=="IC" for p in graph["parts"].values())
    views=[]
    max_src={k:0 for k in nodes}
    for load in b["loads"]:
        # Unit-source solves build a transfer matrix. Do not read the selected resistor ratios.
        passive=[dict(kind="R",pos=output,value=load["ohm"])for output in b["outputs"] if load["ohm"] is not None]
        if active:
            passive.append(dict(kind="V",pos=b["supply"]["net"],ac=0))
        columns={}
        for column in nodes:
            sources=[dict(kind="V",pos=k,ac=float(column==k),series_ohm=cfg["source_ohm"])
                     for k,cfg in nodes.items()]
            test={"sources":sources+passive,"condition":{"independent":"conductance_network" if active else "passive"}}
            columns[column]={k:float(z.real)for k,z in ac_crosscheck.solve(graph,test,0).items()}
        residuals={}
        actual={}
        cm_leak={}
        operating={}
        for k,w in matrix.items():
            actual[k]={i:col[k] for i,col in columns.items()}
            residuals[k]=inference.delta_bound(actual[k],w,b)
            operating[k]=inference.interval(actual[k],b)
            cm_leak[k]=sum(actual[k][i]-w.get(i,0)for i in nodes if nodes[i].get("role")!="reference")
        for k in nodes:
            # Current entering the port includes the loading of every channel.
            currents=defaultdict(float)
            for part in graph["parts"].values():
                if part["kind"]!="R" or k not in part["pins"].values():
                    continue
                a,z=part["pins"].values()
                other=z if k==a else a
                for i,column in columns.items():
                    currents[i]+=(column[k]-column[other])/part["value"]
            max_src[k]=max(max_src[k],max(map(abs,inference.interval(currents,b))))
        cases=[]
        for vector in product(*(data["range_v"]for data in nodes.values())):
            u=dict(zip(nodes,vector))
            rows={k:inference.evaluate(c,u)for k,c in actual.items()}
            target={k:inference.evaluate(c,u)for k,c in matrix.items()}
            delta={k:rows[k]-target[k]for k in rows}
            cases.append({"input_v":u,"target_v":target,"receiver_v":rows,"error_v":delta})
        views.append({"load":load,"matrix":actual,"max_error_v":residuals,"output_span_v":operating,
                      "common_shift_error_v_v":cm_leak,"input_vertices":len(cases),
                      "worst":max(cases,key=lambda e:max(map(abs,e["error_v"].values())))})
    return views,max_src


def trace(brief,graph,book):
    verify_graph(graph)
    b=brief["behavior"]
    choice,=graph["choices"]
    reference=inference.laws()
    if (choice["laws_digest"]!=fingerprint(reference) or graph["brief_sha256"]!=fingerprint(brief)
            or book["brief_sha256"]!=graph["brief_sha256"]):
        raise ValueError("依据、要求或电路已改变")
    events=[]
    def note(rule,where,state,reason):
        events.append({"rule":rule,"at":where,"action":state,"reason":reason})
    readings={(r["id"],r["position"]):r for r in book["source_pages"] if isinstance(r["position"],int)}
    active=bool(choice["driver"])
    routes=[]
    for method in reference["laws"]:
        if not active and method["id"] in ("output_drive","feedback_path","rail_budget"):
            continue
        anchors=[]
        for key,page in method["evidence"]:
            record=readings.get((key,page),{})
            anchors.append({"id":key,"pdf_page":page,"sha256":record.get("sha256"),
                            "status":record.get("status","not_read")})
        routes.append({**method,"evidence":anchors})
        if not all(r["status"]=="page_read" for r in anchors):
            note(method["owner"],method["id"],"needs_evidence","缺本机可核对的原文页，仅保留工程计算候选。")
    original="TI SBOA092B"
    required={original}
    if active:
        required.add("TI SBOA418")
        d=brief["devices"][choice["driver"]]
        profile=reference["device_limits"][d["mpn"]]
        if not any(p["sha256"]==profile["sha256"] and p["status"]=="local_file_verified"for p in book["primary"]):
            note("absolute-max-is-not-operating",d["mpn"],"needs_evidence","当前器件的原厂限值文件未核实。")
    missing=required-{p["title"]for p in book["primary"] if p["status"]=="local_file_verified"}
    if missing:
        note("resistor-ratio-tolerance","来源","needs_evidence","未校验原厂方法原件 "+", ".join(sorted(missing)))
    reports,loads=dc(brief,graph)
    for item in reports:
        for key,residual in item["max_error_v"].items():
            lo,hi=item["output_span_v"][key]
            permitted=b["window_v"][0]<=lo and hi<=b["window_v"][1] and residual<=item["load"]["error_v"]
            note("resistor-ratio-tolerance",key,"calculated" if permitted else "revise",
                 f'从完整引脚图独立组方程，{str(item["load"]["ohm"])+" Ω" if item["load"]["ohm"] is not None else "电阻支路开路"} 最大静态标称误差 {residual:.6g} V。')
    for key,current in loads.items():
        limit=b["inputs"][key]["budget_a"]
        note("filter-source-loading",key,"calculated" if current<=limit else "revise",
             f"全部输出在位，电阻性输入负载峰值 {current:.6g} / {limit:.6g} A，不含输入偏置。")
    for ch in graph["channels"]:
        if ch.get("parked") or not ch["active"]:
            continue
        key=ch["output"]
        plus,minus,vdd,gnd,op=ch["pin_order"]
        dev=graph["parts"][ch["driver"]]
        pins=dev["pins"]
        if pins[op]!=ch["raw"] or pins[gnd]!="GND" or pins[vdd]!=b["supply"]["net"]:
            raise ValueError("运放输出或电源与引脚映射不一致 "+key)
        if ch["feed"]:
            pair=set(graph["parts"][ch["feed"]]["pins"].values())
            correct=pair=={pins[op],pins[minus]} and pins[op]!=pins[minus]
        else:
            correct=pins[op]==pins[minus]
        note("opamp-feedback-impedance",key,"checked" if correct else "revise",
             f'{ch["driver"]}.{op} 至 {minus} 的反馈路径 '+(ch["feed"] or "同一网")+"，另核布线。")
        capacitive=bool(ch["shunt"] or any(x["f"]for x in b["loads"]))
        if capacitive:
            edge=ch["isolate"]
            isolated=bool(edge and pins[op]!=key and
                          set(graph["parts"][edge]["pins"].values())=={pins[op],key})
            note("analog-capacitive-load",key,"checked" if isolated and correct else "revise",
                 "核电阻前取样与电阻后负载。未推断实际相位裕度。")
        row=choice["networks"][key]
        note("opamp-offset-error",key,"calculated",
             f'只把 5 V、25 °C、中点共模与输出、10 kΩ 中点负载的失调作为预算假设，不外推全量程保证。含失调、源阻与电阻容差的包络为 {choice["settings"]["error_bound_v"][key]:.5g} V。')
        note("opamp-output-drive",key,"calculated",f'静态最坏驱动估算 {row["corner"]["output_drive_a"]:.5g} A，瞬态另核。')
        note("opamp-linear-output",key,"calculated",
             f'输出及输入工作区按项目预留 {b["supply"]["headroom_v"]:g} V，不代替全温负载证明。')
    return {"schema":"hardware-port-proof-v1","snapshot":graph["snapshot"],"matrix":choice["target"],
            "laws":routes,"events":events,"supply_driver_a":loads,"dc":reports,
            "summary":{"sources_complete":not any(e["action"]=="needs_evidence"for e in events),
             "within_nominal":not any(e["action"]=="revise"for e in events)},
            "scope":"线性工作区、5 V 数据表失调或无源情况。每一行枚举电阻端点并另加源阻包络。偏流、漂移、叠层寄生、器件批次与 ADC 电荷反冲不在已关闭范围。"}
