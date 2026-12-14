"""Infer linear port behavior, then synthesize signed conductances from physical primitives.

This is NOT an unconstrained nonlinear synthesizer. No component IDs, internal nodes,
op-amp count or circuit names are read from a calibration row. Units are SI.
"""
from __future__ import annotations

from collections import Counter
from fractions import Fraction
from itertools import product
from math import inf, isclose, log10, pi, sqrt, exp
import math

from design_graph import check_fields, fingerprint, name, number


class Infeasible(ValueError):
    """A concrete counterexample to the requested port constraints, not a search timeout."""
    def __init__(self, message, witness):
        super().__init__(message)
        self.witness=witness


def pos(v, label):
    return number(v,label,positive=True)


def pair(v,label):
    if not isinstance(v,list) or len(v)!=2 or number(v[0],label)>=number(v[1],label):
        raise ValueError(label+" 需给两个递增的端点")
    return v


def verify(b):
    check_fields(b,{"inputs","outputs","calibration","window_v","loads","worst_error_v","resistors_ohm",
                    "capacitors_f","r_tol","c_tol","supply","band","settling"},"behavior")
    inputs=b["inputs"]
    outputs=b["outputs"]
    if not isinstance(inputs,dict) or not 1<=len(inputs)<=6 or not isinstance(outputs,list) or not 1<=len(outputs)<=6:
        raise ValueError("一次综合支持 1 到 6 个独立电压输入、1 到 6 个输出")
    names=[*inputs,*outputs,"GND"]
    if b.get("supply"):
        s=b["supply"]
        check_fields(s,{"net","v","headroom_v","max_drive_a"},"supply")
        names.append(s["net"])
        if pos(s["headroom_v"],"摆幅余量")*2>=pos(s["v"],"供电"):
            raise ValueError("供电与头间距冲突")
        pos(s["max_drive_a"],"单元输出静态预算")
    if len({name(k).casefold()for k in names})!=len(names) or any(k.upper().startswith("HX_") for k in names):
        raise ValueError("接口名称重复、与 GND 冲突或占用内部 HX_ 前缀")
    for key,spec in inputs.items():
        check_fields(spec,{"range_v","source_ohm","budget_a","role"},key)
        pair(spec["range_v"],key)
        number(spec["source_ohm"],"源阻",nonnegative=True)
        pos(spec["budget_a"],"允许源电流")
        if spec.get("role","signal") not in ("signal","reference"):
            raise ValueError("输入角色应为 signal 或 reference")
    if not any(v.get("role")!="reference" for v in inputs.values()):
        raise ValueError("必须给出至少一个信号输入")
    data=b["calibration"]
    if not isinstance(data,list) or not len(inputs)<=len(data)<=128:
        raise ValueError("标定表行数不足或超过 128 行")
    for row in data:
        if not isinstance(row,dict) or set(row)!=set(inputs)|set(outputs):
            raise ValueError("每个标定点要独立填写所有端口，不能缺列或夹带内部节点")
        for k,v in row.items():
            number(v,k)
            if k in inputs and not inputs[k]["range_v"][0]<=v<=inputs[k]["range_v"][1]:
                raise ValueError("标定超出端口输入范围 "+k)
    pair(b["window_v"],"接收端允许电压")
    pos(b["worst_error_v"],"总误差")
    if not isinstance(b["loads"],list) or not 1<=len(b["loads"])<=3:
        raise ValueError("每次独立验证 1 到 3 个接收负载")
    for v in b["loads"]:
        check_fields(v,{"ohm","f","error_v"},"load")
        if v["ohm"] is not None:
            pos(v["ohm"],"接收阻抗")
        number(v["f"],"接收电容",nonnegative=True)
        if pos(v["error_v"],"输出误差")>b["worst_error_v"]:
            raise ValueError("标称误差不能超过总误差")
    for k in ("r_tol","c_tol"):
        if not 0<=number(b[k],k)<.5:
            raise ValueError("元件容差为小于 0.5 的比例")
    for k,limit in (("resistors_ohm",32),("capacitors_f",16)):
        if not isinstance(b[k],list) or not (1 if k=="resistors_ohm" else 0)<=len(b[k])<=limit:
            raise ValueError("空阻值集合或超出单次元件预算 "+k)
        for v in b[k]:
            pos(v,k)
    if "band" in b:
        band=b["band"]
        check_fields(band,{"pass_hz","stop_hz","pass_db","stop_db"},"band")
        for k in ("pass_hz","stop_hz","pass_db","stop_db"):
            pos(band[k],k)
        if not band["stop_hz"]>band["pass_hz"]:
            raise ValueError("阻带频点必须高于通带频点")
    if "settling" in b:
        settle=b["settling"]
        check_fields(settle,{"after_s","error_v","transition_s"},"settling")
        for k in ("after_s","error_v","transition_s"):
            pos(settle[k],k)
        if settle["transition_s"]>=settle["after_s"]:
            raise ValueError("阶跃沿长于建立预算")


def matrix(b):
    """Rational elimination over independently specified observations, including hold-outs."""
    verify(b)
    xs=list(b["inputs"])
    ys=b["outputs"]
    mat=[[Fraction(str(row[n])) for n in xs+ys]for row in b["calibration"]]
    for i,port in enumerate(xs):
        p=max(range(i,len(mat)),key=lambda k:abs(mat[k][i]))
        if not mat[p][i]:
            raise ValueError(f"标定表秩不足。独立改变 {port}，或提供明确基准输入后再求解")
        mat[i],mat[p]=mat[p],mat[i]
        v=mat[i][i]
        mat[i]=[e/v for e in mat[i]]
        for r in range(len(mat)):
            if r!=i and mat[r][i]:
                f=mat[r][i]
                mat[r]=[x-f*y for x,y in zip(mat[r],mat[i])]
    for i,row in enumerate(mat[len(xs):]):
        if any(row):
            raise Infeasible("标定数据不能由同一线性关系解释，检查基准、非线性或量化舍入",
                             {"residuals":[str(v)for v in row[len(xs):]],"basis":"row_reduction"})
    mapping={y:{x:float(mat[i][j+len(xs)]) for i,x in enumerate(xs) if mat[i][j+len(xs)]} for j,y in enumerate(ys)}
    for out,coeff in mapping.items():
        if not coeff or max(abs(k)for k in coeff.values())>1000:
            raise ValueError(out+" 恒为零或病态增益，需单独建模")
        lo,hi=interval(coeff,b)
        if lo<b["window_v"][0]-1e-10 or hi>b["window_v"][1]+1e-10:
            high=hi>b["window_v"][1]
            x={k:v["range_v"][int((coeff.get(k,0)>0)==high)]for k,v in b["inputs"].items()}
            raise Infeasible(out+" 至少一个输入组合超出接收窗口",
                {"output":out,"input_v":x,"target_v":evaluate(coeff,x),"target_range_v":[lo,hi],
                 "window_v":b["window_v"],"reason":"target_outside_receiver"})
    return mapping


def evaluate(coeff,voltages):
    return sum(v*voltages[k]for k,v in coeff.items())


def interval(coeff,b):
    spans=[[gain*x for x in b["inputs"][key]["range_v"]] for key,gain in coeff.items()]
    return sum(map(min,spans)),sum(map(max,spans))


def delta_bound(actual,target,b):
    diff={k:actual.get(k,0)-target.get(k,0) for k in set(actual)|set(target)}
    return max(map(abs,interval(diff,b)))


def laws():
    from knowledge_use import policy
    pack,_,rules,_=policy()
    rec=pack["inference"]
    keys={r["id"] for r in rec["laws"]}
    if (rec.get("schema")!="hardware-port-laws-v1" or len(keys)!=len(rec["laws"]) or
        keys!={"weighted_nodes","source_loading","output_drive","rail_budget","feedback_path"} or
        not all(r["owner"] in rules and r["evidence"] for r in rec["laws"])):
        raise ValueError("端口综合所需的知识规则、负责人或来源不完整")
    return rec


def devices(brief):
    """Only use physically mapped channels. Unsupported identities cannot inherit another MPN's limits."""
    profiles=laws()["device_limits"]
    b=brief["behavior"]
    for code,d in brief.get("devices",{}).items():
        mpn=d.get("mpn")
        known=profiles.get(mpn)
        if not known:
            continue
        primitive=known["primitive"]
        if (d.get("package")!=known["package_key"] or d.get("names")!=known["names"] or
                any(any(v.get(k)!=primitive.get(k) for k in ("name","sha256","dialect","file"))
                    for v in d.get("models",[]))):
            raise Infeasible("技术库的封装、引脚名称或模型指纹不符，需先复核器件资料",
                             {"device":code,"mpn":mpn,"expected_sha256":primitive["sha256"]})
        order=[v["order"]for v in d["models"]]
        if (order!=known["model_units"] or any(v.get("mpn")!=mpn or v.get("ports")!=["IN+","IN-","VCC","VEE","OUT"]
                                              or v.get("type")!="subckt" for v in d["models"])):
            raise Infeasible("器件型号、结构或物理模型端口不对应",{"device":code,"mpn":mpn,"order":order})
        rail=b["supply"]["v"]
        if not known["rail_v"][0]<=rail<=known["rail_v"][1]:
            continue
        if not math.isclose(rail,known["characterized_at_v"]):
            continue
        yield code,known


def nearest(values,v):
    return min(values,key=lambda t:abs(1-t/v))


def ratio_choices(weights,resistors):
    """Choose a scale, then quantise conductances, not input voltages."""
    if not weights:
        yield {}
        return
    largest=max(weights.values())
    seen=set()
    for base in resistors:
        network={n:nearest(resistors,base*largest/g)for n,g in weights.items()}
        key=tuple(network.values())
        if key in seen:
            continue
        seen.add(key)
        yield network


def skeletons(coeff,b):
    # Vout = (1 + Rf*sum(G-)) * sum(G+*Vin)/sum(G+) - Rf*sum(G-*Vin)
    # A port may disappear, reverse its sign or join the other side on the next problem.
    values=sorted(set(b["resistors_ohm"]))
    pos_side={k:v for k,v in coeff.items() if v>0}
    neg_side={k:-v for k,v in coeff.items() if v<0}
    p=sum(pos_side.values())
    m=sum(neg_side.values())
    if not neg_side and p<=1+1e-10:
        w=dict(pos_side)
        if p<1-1e-10:
            w["GND"]=1-p
        for group in ratio_choices(w,values):
            yield {"active":False,"plus":group,"minus":{},"rf":0,"direct":None}
    if not b.get("supply"):
        return
    min_noise=max(p,1+m)
    # Extra grounded conductances give independent scale choices on the two nodes.
    for gain in (min_noise,min_noise+.5,min_noise+1):
        add=dict(pos_side)
        sub=dict(neg_side)
        if gain-p>1e-10:
            add["GND"]=gain-p
        if gain-1-m>1e-10:
            sub["GND"]=gain-1-m
        direct=next(iter(add)) if len(add)==1 else None
        positives=[{}] if direct else list(ratio_choices(add,values))
        negatives=[{}] if not sub else list(ratio_choices({"*":1,**sub},values))
        for a,n in product(positives,negatives):
            yield {"active":True,"plus":a,"minus":{k:v for k,v in n.items()if k!="*"},
                   "rf":n.get("*",0),"direct":direct}


def coefficients(row):
    if row.get("direct") is not None:
        resistance=0.0
        plus={row["direct"]:1.0}
    else:
        resistance=1/sum(1/v for v in row["plus"].values())
        plus={k:resistance/r for k,r in row["plus"].items()}
    gain=1+row["rf"]*sum(1/v for v in row["minus"].values())
    coeff={k:v*gain for k,v in plus.items() if k!="GND"}
    for k,v in row["minus"].items():
        if k!="GND":
            coeff[k]=coeff.get(k,0)-row["rf"]/v
    return coeff,gain,resistance,{k:v for k,v in plus.items()if k!="GND"}


def loaded(row,load,internal=None):
    coeff,gain,r,cm=internal or coefficients(row)
    series=row["series"]+(0 if row["active"] else r)
    factor=1.0 if load["ohm"] is None else load["ohm"]/(load["ohm"]+series)
    time_constant=series*factor*(row["shunt"]+load["f"])
    return {k:v*factor for k,v in coeff.items()},gain*factor,time_constant


def scale(row,signs,tol):
    it=iter(signs)
    def factor(value):
        return value*(1+tol*next(it)) if value else 0
    return {**row,"plus":{k:factor(v)for k,v in row["plus"].items()},
            "minus":{k:factor(v)for k,v in row["minus"].items()},
            "rf":factor(row["rf"]),"series":factor(row["series"])}


def burden(row,b):
    """Use a supply-independent bound on a shared driver, not four independent ideal sources."""
    span=[x for v in b["inputs"].values() for x in v["range_v"]]
    lo,hi=min(0,min(span)),max(span)
    limit={}
    for key,s in b["inputs"].items():
        largest=max(abs(s["range_v"][0]-hi),abs(s["range_v"][1]-lo))
        # A direct high-impedance connection still sees the specified bias model separately.
        limit[key]=sum(largest/(side[key]*(1-b["r_tol"])) for side in
                       (row["plus"],row["minus"]) if key in side)
    return limit


def count(row):
    return len(row["plus"])+len(row["minus"])+sum(bool(row[k])for k in ("rf","series","shunt"))


def envelope(row,goal,b,profile):
    """Enumerate the receiver and resistor endpoints per row. Driver loading is added across rows later."""
    n=len(row["plus"])+len(row["minus"])+bool(row["rf"])+bool(row["series"])
    if n>10:
        raise ValueError("单输出独立电阻超过十只，须拆段并重新分配误差")
    peak=0
    worst=None
    sensitivity={k:0 for k in goal}
    max_drive=0
    limits=[inf,-inf]
    for pattern in product((-1,1),repeat=n):
        corner=scale(row,pattern,b["r_tol"])
        model=coefficients(corner)
        off=profile["offset_v_25c"] if row["active"] else 0
        for load in b["loads"]:
            coeff,gain,_=loaded(corner,load,model)
            error=delta_bound(coeff,goal,b)+gain*off
            if error>peak:
                peak=error
                worst={"resistor_signs":list(pattern),"load_ohm":load["ohm"]}
            for k in goal:
                sensitivity[k]=max(sensitivity[k],abs(coeff.get(k,0)))
            low,high=interval(coeff,b)
            limits=[min(limits[0],low-gain*off),max(limits[1],high+gain*off)]
            if row["active"]:
                cm=interval(model[3],b)
                oc=interval(model[0],b)
                min_v=b["supply"]["headroom_v"]
                max_v=b["supply"]["v"]-min_v
                if min(cm[0]-off,oc[0]-model[1]*off)<min_v or max(cm[1]+off,oc[1]+model[1]*off)>max_v:
                    return None
                diff={k:model[0].get(k,0)-model[3].get(k,0)for k in goal}
                feedback=(max(map(abs,interval(diff,b)))+off*(model[1]+1))/corner["rf"] if corner["rf"] else 0
                max_drive=max(max_drive,feedback+max(map(abs,(low,high)))/(load["ohm"] or inf))
    return {"resistor_vectors":2**n,"worst":worst,"static_v":peak,"source_gain":sensitivity,
            "receiver_span_v":limits,"output_drive_a":max_drive}


def row_candidates(target,b,profile):
    counters=Counter()
    good=[]
    values=sorted(set(b["resistors_ohm"]))
    band=b.get("band")
    caps=[0,*sorted(set(b["capacitors_f"]))] if band else [0]
    resistors=values if band else [0]
    for base in skeletons(target,b):
        counters["node_assignments"]+=1
        if base["active"] and not profile:
            counters["no_model"]+=1
            continue
        model=coefficients(base)
        if delta_bound(model[0],target,b)>b["worst_error_v"]*2:
            counters["ratio_error"]+=1
            continue
        # A passive network already has a Thevenin resistance. Never add a redundant
        # series resistor unless the frequency mask actually requires it.
        series_set=resistors if base["active"] else [0]
        if base["active"] and not band:
            series_set=[0] if not any(c["f"] for c in b["loads"]) else values
        for series,cap in product(series_set,caps):
            row={**base,"series":series,"shunt":cap}
            counters["terminated_networks"]+=1
            if row["active"] and not series and (cap or any(c["f"]for c in b["loads"])):
                counters["direct_capacitive_drive"]+=1
                continue
            reason=None
            errors=[]
            for load in b["loads"]:
                approx,gain,tau=loaded(row,load,model)
                err=delta_bound(approx,target,b)
                errors.append(err)
                if err>load["error_v"]:
                    reason="dc_error"
                    break
                if band:
                    if not tau:
                        reason="no_shaping"
                        break
                    for key,w in target.items():
                        ratio=abs(approx.get(key,0)/w)
                        if ratio<1e-12:
                            reason="wrong_port"
                            break
                        def level(f,t):
                            return 20*log10(ratio/sqrt(1+(2*pi*f*t)**2))
                        # A robust prescreen, followed by actual multichannel AC and step tests.
                        if max(abs(level(band["pass_hz"],tau*(1+q*b["c_tol"]))) for q in (-1,1))>band["pass_db"]:
                            reason="pass_band"
                            break
                        if level(band["stop_hz"],tau*(1-b["c_tol"])) > -band["stop_db"]:
                            reason="stop_band"
                            break
                if reason:
                    break
                if b.get("settling") and tau:
                    cfg=b["settling"]
                    limits=interval(approx,b)
                    if (limits[1]-limits[0])*exp(-(cfg["after_s"]-cfg["transition_s"])/tau)>cfg["error_v"]:
                        reason="settling"
                        break
            if reason:
                counters[reason]+=1
                continue
            currents=burden(row,b)
            if any(v>b["inputs"][k]["budget_a"] for k,v in currents.items()):
                counters["driver_budget"]+=1
                continue
            good.append((max(errors),row,currents))
    # Bound the WCCA evaluation, retaining both active and passive realizations.
    verified=[]
    for stage in (False,True):
        shortlist=[t for t in good if t[1]["active"]==stage]
        shortlist.sort(key=lambda t:(common_error(target,t[1],b),count(t[1]),t[0],sum(t[2].values())))
        for nominal,row,draw in shortlist[:24]:
            corner=envelope(row,target,b,profile)
            if not corner or (stage and corner["output_drive_a"]>b["supply"]["max_drive_a"]):
                counters["amplifier_budget"]+=1
                continue
            if corner["static_v"]>b["worst_error_v"]:
                counters["corner_review"]+=1
                continue
            verified.append({"edges":row,"cm_leak_v_v":common_error(target,row,b),"dc_nominal_max_v":nominal,"corner":corner,"source_current_a":draw})
        counters["deferred_wcca"]+=max(0,len(shortlist)-24)
    counters["surviving_networks"]=len(verified)
    return verified,dict(counters)


def common_error(target,row,b):
    """Equal inputs should cancel in balanced measurements, before ADC attenuation."""
    signals=[k for k,v in b["inputs"].items() if v.get("role")!="reference"]
    planned=sum(target.get(k,0) for k in signals)
    if abs(planned)>1e-12:
        return 0.0
    weights=coefficients(row)[0]
    return abs(sum(weights.get(k,0) for k in signals))


def score(rows):
    return (max((r["cm_leak_v_v"]for r in rows),default=0),
            sum(count(r["edges"]) for r in rows),
            max((r["dc_nominal_max_v"] for r in rows),default=0),
            sum(r["corner"]["static_v"] for r in rows),
            sum(sum(r["source_current_a"].values()) for r in rows))


def scope(b,rows):
    currents={k:sum(row["source_current_a"][k] for row in rows) for k in b["inputs"]}
    misses=[]
    total={}
    for key,d in b["inputs"].items():
        if currents[key]>d["budget_a"]:
            misses.append("源负载包络 "+key)
    for key,r in zip(b["outputs"],rows):
        box=r["corner"]
        shift=sum(currents[x]*b["inputs"][x]["source_ohm"]*v for x,v in box["source_gain"].items())
        total[key]=box["static_v"]+shift
        if total[key]>b["worst_error_v"]:
            misses.append("总误差包络 "+key)
        lo,hi=box["receiver_span_v"]
        if lo-shift<b["window_v"][0] or hi+shift>b["window_v"][1]:
            misses.append("接收窗口包络 "+key)
    return currents,total,misses


def plan(brief):
    b=brief["behavior"]
    matrix_rows=matrix(b)
    edges={port for row in matrix_rows.values() for port in row}
    orphan=set(b["inputs"])-edges
    if orphan:
        raise ValueError("标定表未使用输入 "+", ".join(sorted(orphan))+"。请明确是否为测试或保留端。")
    supply=b.get("supply")
    terminals={v for p in brief.get("ports",{}).values()
               for v in (p["pins"].values() if isinstance(p["pins"],dict) else p["pins"]) if v}
    needed=set(b["inputs"])|set(b["outputs"])|{"GND"}
    if supply:
        needed.add(supply["net"])
    if terminals!=needed:
        raise ValueError("端口与边界不一致 "+str(sorted(terminals^needed)))
    sessions=list(devices(brief)) if supply else [(None,None)]
    if not sessions:
        raise ValueError("缺受支持、对应供电工况和封装的器件模型，不能套用其他型号的假设")
    choices=[]
    status=[]
    for driver,profile in sessions:
        paths=[[]]
        aggregate=Counter()
        output_bounds={}
        units=len(profile["model_units"]) if profile else 1
        for out,target in matrix_rows.items():
            options,stats=row_candidates(target,b,profile)
            output_bounds[out]=stats
            bucket={}
            for path in paths:
                for candidate in options:
                    new=path+[candidate]
                    n=sum(x["edges"]["active"] for x in new)
                    errs=scope(b,new)[2]
                    for err in errs:
                        aggregate[err]+=1
                    bucket.setdefault((n,bool(errs)),[]).append(new)
            paths=[]
            for _,v in sorted(bucket.items()):
                paths.extend(sorted(v,key=score)[:10])
        spare_bias=next((k for k,s in b["inputs"].items() if s.get("role")=="reference"
                         and s["range_v"][0]>0 and supply and s["range_v"][1]<supply["v"]),None)
        for rows in paths:
            n=sum(s["edges"]["active"] for s in rows)
            if not n and supply or n%units and spare_bias is None:
                aggregate["未分配电源或未用单元缺安全偏置"]+=1
                continue
            currents,errors,gaps=scope(b,rows)
            packages=(n+units-1)//units
            code="/".join(("A" if a["edges"]["active"] else "P")+
                          str(len(a["edges"]["plus"]))+"-"+str(len(a["edges"]["minus"]))for a in rows)
            choices.append({"function":"port_equations","block":"equations","topology":code,"driver":driver,
                "settings":{"packages":packages,"spare":packages*units-n,"bias":spare_bias,
                            "source_current_bound_a":currents,"error_bound_v":errors},
                "target":matrix_rows,"networks":dict(zip(matrix_rows,rows)),"laws_digest":fingerprint(laws()),
                "hard_conflicts":[],"confirm":gaps,
                "worst_relative_margin":1-max(errors.values())/b["worst_error_v"]})
        status.append({"device":driver,"per_output":output_bounds,"joint_exclusions":dict(aggregate),
                       "joint_states":len(paths)})
    def rank(c):
        cfg=c["settings"]
        return (bool(c["confirm"]),len(c["confirm"]),cfg["packages"],cfg["spare"],
                *score(list(c["networks"].values())))
    choices.sort(key=rank)
    # Keep at least one distinct wiring per surviving class before minor re-tunings.
    first={}
    for c in choices:
        first.setdefault((c["driver"],c["topology"],bool(c["confirm"])),c)
    ordered=[*first.values(),*(c for c in choices if c not in first.values())]
    ordered.sort(key=lambda c:bool(c["confirm"]))
    report={"schema":"hardware-port-exploration-v1","block":"equations","function":"port_equations",
            "origin":"calibration","matrix":matrix_rows,"calibration_sha256":fingerprint(b["calibration"]),
            "profiles":status,"surviving":len(ordered),"distinct_connections":len(first),
            "examined":sum(s["node_assignments"] for r in status for s in r["per_output"].values()),
            "laws":laws()["laws"],"scope":"每路筛选独立电导及接收 RC，聚合同源负载。同类最多留十条中间路径，有界搜索不证明全局最优。"}
    return [(c,) for c in ordered], [report]


def materialize(brief,choice):
    from synthesize import Circuit
    from design_graph import make_graph
    from port_experiments import experiments
    import knowledge_use
    b=brief["behavior"]
    if choice.get("laws_digest")!=fingerprint(laws()) or choice["target"]!=matrix(b):
        raise ValueError("综合方法或标定矩阵已改变，不复用旧候选")
    circuit=Circuit(brief)
    circuit.block={"id":"equations","r_tol":b["r_tol"],"c_tol":b["c_tol"]}
    next_amp=0
    channels=[]
    driver=choice["driver"]
    package=None
    if driver:
        profile=next((p for d,p in devices(brief)if d==driver),None)
        if not profile:
            raise ValueError("模型限值与器件不再对应")
        units=profile["model_units"]
        rail=b["supply"]["net"]
    def new_ic():
        wiring={}
        roles={}
        for ip,im,power,gnd,op in units:
            wiring.update({power:rail,gnd:"GND"})
            roles.update({power:"power_in",gnd:"power_in",op:"output",ip:"input",im:"input"})
        ref=circuit.add("U",{"id":driver,"pins":wiring,"pin_roles":roles,"purpose":"线性运算与驱动"})
        decoupling=circuit.capacitor(rail,"GND",profile["bypass_f"],bypass=True)
        circuit.parts[decoupling]["tolerance"]=.1
        circuit.parts[decoupling]["section"]=ref
        return ref,decoupling
    for index,output in enumerate(b["outputs"],1):
        row=choice["networks"][output]["edges"]
        key=f"HX_{index}"
        raw=key+"_DRV" if row["series"] else output
        state={"output":output,"raw":raw,"positive":[],"negative":[],"active":row["active"],
               "feed":None,"isolate":None,"shunt":None,"coefficients":choice["target"][output]}
        plus=row["direct"] or (key+"_P" if row["active"] else raw)
        minus=key+"_N" if row["rf"] else raw
        if row["active"]:
            if next_amp%len(units)==0:
                package,bypass=new_ic()
            pins=units[next_amp%len(units)]
            i,j,_,_,k=pins
            circuit.parts[package]["pins"].update({i:plus,j:minus,k:raw})
            state.update(driver=package,bypass=bypass,unit=next_amp%len(units)+1,
                         pin_order=pins,positive_net=plus,negative_net=minus)
            next_amp+=1
        def resistor(a,z,v,role):
            ref=circuit.resistor(a,z,v,purpose=role)
            circuit.parts[ref]["section"]=output
            return ref
        for net,value in row["plus"].items():
            state["positive"].append(resistor(net,plus,value,"同相权重" if row["active"] else "无源权重"))
        for net,value in row["minus"].items():
            state["negative"].append(resistor(net,minus,value,"反相权重"))
        if row["rf"]:
            state["feed"]=resistor(raw,minus,row["rf"],"局部负反馈")
        if row["series"]:
            state["isolate"]=resistor(raw,output,row["series"],"输出隔离")
        if row["shunt"]:
            state["shunt"]=circuit.capacitor(output,"GND",row["shunt"])
            circuit.parts[state["shunt"]]["section"]=output
        channels.append(state)
    if driver and next_amp%len(units):
        for u in range(next_amp%len(units),len(units)):
            n=f"HX_PARK_{u}"
            i,j,_,_,k=units[u]
            bias=choice["settings"]["bias"]
            if not bias:
                raise ValueError("未用单元缺少线性区基准")
            circuit.parts[package]["pins"].update({i:bias,j:n,k:n})
            channels.append({"parked":True,"unit":u+1,"pin_order":units[u],"driver":package,"bypass":bypass,
                   "active":True,"positive_net":bias,"negative_net":n,"raw":n,"output":n,
                   "positive":[],"negative":[],"feed":None,"isolate":None,"shunt":None})
    tests=experiments(b,choice)
    result=make_graph(brief,circuit.parts,tests,[choice])
    receivers=[]
    for out in b["outputs"]:
        jacks=[f"{ref}.{pin}"for ref,pin in result["nets"][out] if result["parts"][ref]["kind"]=="PORT"]
        receivers.append({"signal":out,"terminals":jacks,"window_v":b["window_v"],
            "action":"复核 "+"、".join(jacks)+" 的 ADC 满量程、参考地、采样建立、切换残量和固件单位。不得把接收端 RC 达标当作采样电容已建立。"})
    result.update(channels=channels,sources=brief.get("evidence",[]),firmware=receivers)
    if result["board"].get("layers") in (4,6):
        result["placement_intent"]=knowledge_use.constrain(result)
    return result
