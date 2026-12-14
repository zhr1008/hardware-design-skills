"""Small combinational networks from complete port truth tables.

Search over distinct Boolean functions. No example-specific expressions or
pre-connected schematics. The pin-level simulator is independent of the search.
"""
from collections import Counter
from itertools import product,combinations_with_replacement

from design_graph import name,number,check_fields,fingerprint,make_graph,verify_graph
from port_synthesis import laws,Infeasible


def profile(brief):
    b=brief["behavior"]
    check_fields(b,{"domain","inputs","outputs","truth","technology","rail","vcc_v","high_v","low_v",
                    "edge_s","sample_s","period_s","load_f","load_ohm","board_f","receiver_low_max_v",
                    "receiver_high_min_v","max_gates"},"组合逻辑")
    d=laws()["logic_devices"].get(b["technology"])
    if not d or d["operation"]!="nand2":
        raise ValueError("缺少该料号的逻辑单元、封装与试验条件")
    if not isinstance(b["inputs"],list) or not 1<=len(b["inputs"])<=3 or not isinstance(
            b["outputs"],list) or not 1<=len(b["outputs"])<=3:
        raise ValueError("小规模组合网络需 1–3 个输入及 1–3 个输出")
    signals=b["inputs"]+b["outputs"]
    all_nets=[*signals,b["rail"],"GND"]
    if (len({name(k).casefold()for k in all_nets})!=len(all_nets)
            or any(k.upper().startswith("HX_") for k in all_nets)):
        raise ValueError("外部端口重复、地线冲突或用了保留前缀")
    linked={v for p in brief.get("ports",{}).values() for v in
            (p["pins"].values()if isinstance(p["pins"],dict)else p["pins"]) if v}
    if linked!=set(all_nets):
        raise ValueError("真值表、电源与外部端口的网络不一致")
    if brief.get("devices"):
        raise ValueError("门级映射由已核技术库提供，不接受重定义内部引脚")
    if type(b.get("max_gates",6))is not int or not 1<=b.get("max_gates",6)<=8:
        raise ValueError("门数预算需为 1–8 的整数")
    for field in ("high_v","vcc_v","edge_s","sample_s","period_s","load_ohm","receiver_high_min_v"):
        number(b[field],field,positive=True)
    for field in ("board_f","load_f","low_v","receiver_low_max_v"):
        number(b[field],field,nonnegative=True)
    if b["vcc_v"]!=d["supply_v"]:
        raise ValueError("当前技术库只核过指定的原厂电压行，不能跨电压外推")
    if not 0<=b["receiver_low_max_v"]<b["receiver_high_min_v"]<=b["vcc_v"]:
        raise ValueError("接收门限不在相同电源域")
    if b["sample_s"]+b["edge_s"]>=b["period_s"]:
        raise ValueError("输入、稳定采样点和下一个向量时间不一致")
    table={}
    if not isinstance(b["truth"],list):
        raise ValueError("请给全部输入组合")
    for row in b["truth"]:
        if not isinstance(row,dict) or set(row)!=set(signals) or any(type(x)is not int or x not in (0,1)for x in row.values()):
            raise ValueError("真值表每行必须是全部端口的确定 0 / 1")
        key=tuple(row[k]for k in b["inputs"])
        if key in table:
            raise ValueError("不接受重复或自相矛盾的输入行")
        table[key]=row
    expected=sorted(product((0,1),repeat=len(b["inputs"])))
    if sorted(table)!=expected:
        raise ValueError("真值表缺输入组合，不能默认当作无关项")
    limits={"high_v":(d["vih_min_v"],d["supply_v"]),"low_v":(0,d["vil_max_v"]),
            "edge_s":(0,d["input_transition_max_s"])}
    for key,(lo,hi) in limits.items():
        if not lo<=b[key]<=hi:
            raise Infeasible("输入不在原厂推荐的接收范围内",
                {"parameter":key,"value":b[key],"allowed":[lo,hi],"source":d["source"]})
    if b["receiver_high_min_v"]>d["voh_min_v"] or b["receiver_low_max_v"]<d["vol_max_v"]:
        raise Infeasible("输出保证值与接收要求没有闭合",
                         {"guarantees":[d["vol_max_v"],d["voh_min_v"]],"source":d["source"]})
    return b,d,[table[key]for key in expected]


def network(b,table):
    """Breadth first over sets of computed truth-vectors. NAND(a,a) acts as inversion."""
    def vector(key):
        return sum(row[key]<<i for i,row in enumerate(table))
    mask=(1<<len(table))-1
    start={vector(k):k for k in b["inputs"]}
    dest={vector(k):k for k in b["outputs"]}
    if len(dest)!=len(b["outputs"]) or set(dest)&({0,mask}|set(start)):
        raise ValueError("常量、端口直通或别名应显式处理，禁止把两个驱动短接")
    for index,key in enumerate(b["inputs"]):
        toggle=1<<(len(b["inputs"])-index-1)
        if not any(row[y]!=table[i^toggle][y] for i,row in enumerate(table) for y in b["outputs"]):
            raise ValueError("真值表存在未使用的输入 "+key)
    start_mask=frozenset(start)
    todo=[(start_mask,())]
    seen={start_mask}
    examined=0
    for step in range(1,b.get("max_gates",6)+1):
        fresh=[]
        for functions,ops in todo:
            for a,z in combinations_with_replacement(sorted(functions),2):
                v=mask^(a&z)
                if v in functions or v in (0,mask):
                    continue
                after=functions|{v}
                if after in seen:
                    continue
                seen.add(after)
                examined+=1
                nxt=ops+((a,z,v),)
                if set(dest)<=after:
                    wires=dict(start)
                    result=[]
                    depths={key:0 for key in b["inputs"]}
                    for index,(key1,key2,target) in enumerate(nxt):
                        out=dest.get(target,f"HX_G{index+1}")
                        x,y=wires[key1],wires[key2]
                        result.append({"a":x,"b":y,"out":out,"truth_bits":target})
                        depths[out]=max(depths[x],depths[y])+1
                        wires[target]=out
                    return result,depths,examined
                if examined>=60000:
                    return [],{},examined
                fresh.append((after,nxt))
        todo=fresh
    return [],{},examined


def transition_witnesses(b,rows):
    """Find input-skew counterexamples, not estimates of pulse widths or probabilities."""
    from itertools import combinations,permutations
    pins=b["inputs"]
    values={tuple(row[p] for p in pins):row for row in rows}
    found={}
    paths=0
    for start,stop in combinations(values,2):
        toggles=[j for j,v in enumerate(start) if stop[j]!=v]
        if len(toggles)<2:
            continue
        for order in permutations(toggles):
            paths+=1
            cursor=list(start)
            for idx in order[:-1]:
                cursor[idx]=stop[idx]
                mid=tuple(cursor)
                for out in b["outputs"]:
                    a,z=values[start][out],values[stop][out]
                    m=values[mid][out]
                    if a==z and a!=m:
                        found.setdefault(out,{"output":out,"start":list(start),"via":cursor.copy(),
                            "end":list(stop),"levels":[a,m,z],"order":[pins[i]for i in order]})
    return {"input_order":pins,"transition_paths":paths,"examples":list(found.values()),
            "scope":"枚举多输入先后到达的稳定中间态。出现反例说明不能异步用作无毛刺控制。未见反例也不证明无动态冒险。"}


def plan(brief):
    b,d,table=profile(brief)
    net,depths,count=network(b,table)
    report={"schema":"hardware-gate-exploration-v1","block":"truth","function":"truth",
        "examined":count,"bounds":{"states":60000,"max_gates":b.get("max_gates",6)},
        "depths":depths,"connections":net,"source":d["source"],
        "scope":"按逻辑等价搜索，不对时序、功耗或冒险宣称全局最优。"}
    if not net:
        return [],[report]
    fanout=Counter(k for op in net for k in (op["a"],op["b"]))
    loads={g["out"]:b["board_f"]+d["ci_max_f"]*fanout[g["out"]]+
                     (b["load_f"] if g["out"] in b["outputs"] else 0)for g in net}
    delay=max(depths.values())*d["tpd_max_s"]
    checks=[]
    if max(loads.values())>d["reference_load_f"]+1e-18:
        checks.append("负载超出应用指南参考条件，需实际延迟模型")
    if d["supply_v"]/b["load_ohm"]>d["drive_a"]:
        checks.append("负载电流超出电平保证条件，须重新选驱动")
    if b["sample_s"]<=delay:
        checks.append("最坏传播估算越过采样点")
    if b["edge_s"]>=6e-9 or b["period_s"]<1e-6:
        checks.append("输入条件与原厂传播延迟测试条件不等效")
    report.update(fanout=dict(fanout),loads_f=loads,propagation_screen_s=delay,
                  arrival=transition_witnesses(b,table))
    # The behavioral surrogate cannot verify timing, despite correct steady levels.
    checks.append("组合函数和稳态可核。原厂动态模型、重汇合冒险和异步采样仍待验证。")
    choice={"function":"truth","block":"truth","topology":"NAND2 x "+str(len(net)),
            "connections":net,"laws_digest":fingerprint(d),"settings":{"loads_f":loads,"depths":depths,
            "delay_screen_s":delay,"high_margin_v":b["high_v"]-d["vih_min_v"],
            "low_margin_v":d["vil_max_v"]-b["low_v"]},"confirm":checks,"hard_conflicts":[]}
    return [(choice,)],[report]


def materialize(brief,choice):
    from synthesize import Circuit,source,measure
    import knowledge_use
    b,d,table=profile(brief)
    if fingerprint(d)!=choice["laws_digest"]:
        raise ValueError("门级器件资料版本改变")
    circuit=Circuit(brief)
    circuit.block={"id":"truth","c_tol":.10}
    sections=[]
    gates=d["gates"]
    net=choice["connections"]
    v,ret=d["vcc"],d["gnd"]
    for idx in range(0,len(net),len(gates)):
        names={v:"VCC",ret:"GND"}
        pins={v:b["rail"],ret:"GND"}
        roles={v:"power_in",ret:"power_in"}
        models=[]
        ref=circuit.add("U",dict(kind="IC",mpn=d["mpn"],package=d["package_key"],source=d["source"],pins=pins,choices=d["codes"],
            names=names,pin_roles=roles,models=models,purpose="组合逻辑"))
        cap=circuit.capacitor(b["rail"],"GND",d["bypass_f"],bypass=True)
        circuit.parts[cap]["section"]=ref
        for j,(a,z,y) in enumerate(gates):
            entry=net[idx+j] if idx+j<len(net) else None
            names.update({a:str(j+1)+"A",z:str(j+1)+"B",y:str(j+1)+"Y"})
            roles.update({a:"input",z:"input",y:"output" if entry else "unconnected"})
            pins.update({a:entry["a"] if entry else "GND",z:entry["b"] if entry else "GND",y:entry["out"] if entry else None})
            models.append({"type":"nand2","order":[a,z,y,v,ret],"evidence":d["source"],
                           "threshold":d["supply_v"]/2,"ro":(d["supply_v"]-d["voh_min_v"])/d["drive_a"]})
            sections.append({"ref":ref,"unit":j+1,"inputs":[pins[a],pins[z]],"output":pins[y],
                             "order":[a,z,y],"supply":[v,ret],"bypass":cap,"parked":not entry})
    sources=[source("V",b["rail"],value=b["vcc_v"])]
    span=b["period_s"]
    for key in b["inputs"]:
        levels=[b["high_v"] if t[key] else b["low_v"]for t in table]
        wave=[0,levels[0]]
        for i in range(1,len(levels)):
            wave.extend([i*span,levels[i-1],i*span+b["edge_s"],levels[i]])
        wave.extend([len(levels)*span,levels[-1]])
        sources.append(source("V",key,value=levels[0],pwl=wave,series_ohm=50))
    for k in b["outputs"]:
        sources.append(source("R",k,value=b["load_ohm"]))
    for k,load in choice["settings"]["loads_f"].items():
        if load:
            sources.append(source("C",k,value=load))
    checks=[]
    for i,t in enumerate(table):
        for j,k in enumerate(b["outputs"]):
            checks.append(measure(f"row{i}_{j}",k,"find",at=i*span+b["edge_s"]+b["sample_s"],
               low=b["receiver_high_min_v"] if t[k] else 0,high=b["vcc_v"] if t[k] else b["receiver_low_max_v"]))
    circuit.test("all_vectors",sources,checks,span*len(table),min(b["edge_s"]/3,b["sample_s"]/50))
    g=make_graph(brief,circuit.parts,circuit.tests,[choice])
    g.update(sources=[d["source"]],logic={"gates":sections,"inputs":b["inputs"],"outputs":b["outputs"]},
             firmware=[{"signal":k,"action":"按真值表在输入稳定后采样。组合输出不可直接作为无毛刺时钟。"} for k in b["outputs"]])
    if g["board"].get("layers") in (4,6):
        g["placement_intent"]=knowledge_use.constrain(g)
    return g


def trace(brief,graph,book):
    """Recompute from MPN pin mappings alone. Never use the truth-vector search as verification."""
    verify_graph(graph)
    b,d,rows=profile(brief)
    if graph["brief_sha256"]!=fingerprint(brief) or book["brief_sha256"]!=graph["brief_sha256"]:
        raise ValueError("验收真值与电路来源已变化")
    edges=[]
    idle=0
    for part in graph["parts"].values():
        if part["kind"]!="IC":
            continue
        pin=part["pins"]
        if part["mpn"]!=d["mpn"] or pin[d["vcc"]]!=b["rail"] or pin[d["gnd"]]!="GND":
            raise ValueError("实际门级物料或供电不符")
        if [u["order"] for u in part["models"]]!=[g+[d["vcc"],d["gnd"]] for g in d["gates"]]:
            raise ValueError("模型端口与原厂门单元映射不一致")
        for a,z,t in d["gates"]:
            if pin[t] is None:
                if pin[a]!="GND" or pin[z]!="GND":
                    raise ValueError("余门未固定输入或输出误接")
                idle+=1
            else:
                edges.append((pin[a],pin[z],pin[t]))
    verdicts=[]
    for row in rows:
        volt={k:row[k] for k in b["inputs"]}
        volt.update(GND=0)
        volt[b["rail"]]=1
        todo=list(edges)
        while todo:
            prev=len(todo)
            for a,z,t in list(todo):
                if a in volt and z in volt:
                    if t in volt:
                        raise ValueError("多输出短接或外部输入被驱动")
                    volt[t]=int(not (volt[a] and volt[z]))
                    todo.remove((a,z,t))
            if len(todo)==prev:
                raise ValueError("实际门级存在反馈环或未驱动输入")
        actual={k:volt[k]for k in b["outputs"]}
        verdicts.append({"expected":row,"readback":actual,"matched":all(v==row[k]for k,v in actual.items())})
    ok=all(r["matched"] for r in verdicts)
    docs={(r["id"],r["position"])for r in book["source_pages"] if r["status"]=="page_read"}
    traceable=({("LIBEF20A8142AFDE953",92),("LIB8E2BB60DAFF22FB5",58)}<=docs and
               any(p["status"]=="local_file_verified" and p["title"]=="TI SCBA004E" for p in book["primary"]) and
               any(p["status"]=="local_file_verified" and p["sha256"]==d["sha256"]for p in book["primary"]))
    events=[{"rule":"absolute-max-is-not-operating","action":"checked"if traceable else "needs_evidence",
             "at":d["mpn"],"reason":"按第四页推荐输入范围和电源检查，余门输出留空，输入固定，实脚重建。"},
            {"rule":"simulation-model-coverage","action":"checked" if ok else "revise",
             "at":"truth","reason":f"实脚逻辑重放 {len(rows)} 行，余门 {idle} 个。未测动态脉冲。"}]
    for ref,part in graph["parts"].items():
        if part["kind"]!="IC":
            continue
        bypass=[p for p in graph["parts"].values() if p["kind"]=="C" and p.get("section")==ref and
                p["value"]==d["bypass_f"] and set(p["pins"].values())=={b["rail"],"GND"}]
        events.append({"rule":"decoupling-via-pair","at":ref,"action":"checked" if bypass else "needs_evidence",
                       "reason":"核逐封装旁路、电源网络和就近布置，未证明高频供电阻抗。"})
    skew=transition_witnesses(b,rows)
    for item in skew["examples"]:
        vector=lambda row:"".join(map(str,row))
        events.append({"rule":"pcb-edge-rate","at":item["output"],"action":"report_only",
                       "reason":f'输入按 {"/".join(skew["input_order"])} 排列，{vector(item["start"])} 经 {vector(item["via"])} 到 {vector(item["end"])}，输出可能经历 {item["levels"]}。在末个边沿后按接收时序复验。'})
    return {"schema":"hardware-logic-evidence-v1","arrival":skew,"snapshot":graph["snapshot"],"physical_truth":verdicts,
            "unused_gates":idle,"events":events,"source":d["source"],"origin_verified":traceable}
