"""Synthesize a buffered low-pass chain against a loaded receiver.

Explore cascades of unity RC and Sallen-Key cells. Each dual amplifier is used
in full. The ideal corner screen, actual circuit netlist and independent nodal
model are deliberately distinct. See design-realization.md for reference pages.
"""
from itertools import product
import math

from design_graph import check_fields, name, number


def cell_response(cell, hz, source, dr=0., dc=0.):
    """At unity gain the returned capacitor is on the first node, not on the output to ground."""
    r,cf,cg=cell
    order=4 if cf else 2
    def response(signs):
        s=1j*math.tau*hz
        a=r*(1+dr*signs[0])+source
        g=cg*(1+dc*signs[1])
        if not cf:
            return 1/(1+s*a*g)
        b=r*(1+dr*signs[2])
        feedback=cf*(1+dc*signs[3])
        return 1/(1+s*(a+b)*g+s*s*a*b*feedback*g)
    corner_values=[(20*math.log10(abs(response(bits))),bits) for bits in product((-1,1),repeat=order)]
    return min(corner_values),max(corner_values),20*math.log10(abs(response((0,)*order)))


def channels(block):
    pairs=[(block["input"],block["output"])]
    extra=block.get("copies",[])
    if not isinstance(extra,list) or len(extra)>5:
        raise ValueError("同规格附加通道上限为 5")
    for pair in extra:
        check_fields(pair,{"input","output"},"同参数通道")
        pairs.append((pair["input"],pair["output"]))
    nets=[name(k) for pair in pairs for k in pair]
    if len(set(nets))!=len(nets) or set(nets)&{"GND",block["supply"]}:
        raise ValueError("独立通道输入、输出和供电不得相互短接")
    return pairs


def explore(b):
    from design_constraints import candidates,tolerance,metric,option
    resistors=candidates(b,"resistors")
    capacitors=candidates(b,"capacitors")
    series=candidates(b,"series")
    dr,dc=tolerance(b,"r_tol"),tolerance(b,"c_tol")
    pairs=channels(b)
    source=number(b["source_ohm"],"源阻",nonnegative=True)
    load=number(b["load_ohm"],"负载",positive=True)
    load_c=number(b["load_f"],"容性负载",nonnegative=True)
    rail=number(b["supply_v"],"电源",positive=True)
    floor=number(b["vin_min_v"],"最低输入",nonnegative=True)
    peak=number(b["vin_max_v"],"最高输入",positive=True)
    reserve=number(b["headroom_v"],"轨端余量",positive=True)
    if peak<=floor or rail<2*reserve:
        raise ValueError("电压范围或轨端余量不成立")
    mask=b["mask"]
    if not isinstance(mask,list) or not 2<=len(mask)<=12:
        raise ValueError("对有源链给 2 至 12 个频率及绝对 dB 界限")
    freqs=[]
    for row in mask:
        check_fields(row,{"hz","min","max"},"频率约束")
        hz=number(row["hz"],"频率",positive=True)
        if hz in freqs or not set(row)&{"min","max"} or row.get("min",-math.inf)>row.get("max",math.inf):
            raise ValueError("频点重复、无判据或限值倒置")
        for k in set(row)&{"min","max"}:
            number(row[k],"幅频限值")
        freqs.append(hz)
    if (len(resistors)*(len(capacitors)+1)*len(capacitors))**2*len(series)>12000:
        raise ValueError("有源两级组合超过 12000，先约束可用阻容系列")
    bank=[(r,f,g) for r in resistors for f in [0.,*capacitors] for g in capacitors]
    def q(cell):
        return .5*math.sqrt(cell[1]/cell[2])
    response={(cell,hz,rs):cell_response(cell,hz,rs,dr,dc)
              for cell in bank for hz in freqs for rs in {source,0.}}
    count=0
    rejected=0
    screened=0
    ranked=[]
    best={}
    topology_records={}
    for first,second in product(bank,repeat=2):
        # Put the lower-Q pair first to limit intermediate gain. No arbitrary Q limit.
        if q(first)>q(second):
            continue
        for isolation in series:
            count+=1
            form="_".join("SK" if c[1] else "RC" for c in (first,second))
            checks=[metric("输入下限余量",floor,"V",low=reserve),
                    metric("输出上限余量",rail-peak,"V",low=reserve)]
            ranges=[]
            for p in mask:
                hz=p["hz"]
                a,bw,z=response[first,hz,source]
                c,d,h=response[second,hz,0.]
                def atten(r):
                    s=1j*math.tau*hz
                    return -20*math.log10(abs(1+r*(1/load+s*load_c)))
                lo=a[0]+c[0]+atten(isolation*(1+dr))
                hi=bw[0]+d[0]+atten(isolation*(1-dr))
                value=z+h+atten(isolation)
                ranges.append({"hz":hz,"low_db":lo,"nominal_db":value,"high_db":hi,
                               "low_corner":[*a[1],*c[1],1],"high_corner":[*bw[1],*d[1],-1]})
                checks.append(metric(f"{hz:g} Hz 标称",value,"dB",p.get("min"),p.get("max")))
                if "min" in p:
                    checks.append(metric(f"{hz:g} Hz 容差下界",lo,"dB",low=p["min"],estimate=True))
                if "max" in p:
                    checks.append(metric(f"{hz:g} Hz 容差上界",hi,"dB",high=p["max"],estimate=True))
            settings={"sections":[list(first),list(second)],"isolation":isolation,"ranges":ranges,
                      "q_nominal":[q(first) or None,q(second) or None]}
            tests=option(b,form,settings,checks,len(pairs)*(7+2*sum(bool(c[1]) for c in (first,second))),
                         "按同版宏模型复核负载与端点，实测过冲、阻带、驱动、串扰和采样回踢。")
            hard=bool(tests["hard_conflicts"])
            rejected+=int(hard)
            screened+=int(not hard and not tests["confirm"])
            quality=(hard,len(tests["hard_conflicts"]),len(tests["confirm"]),-tests["worst_relative_margin"],tests["parts"])
            topology_records[form]=topology_records.get(form,0)+1
            if form not in best or quality<best[form][0]:
                best[form]=quality,tests
            ranked.append((quality,tests))
    order=sorted(best,key=lambda k:best[k][0])
    baseline=best["RC_RC"][1]
    keep=[baseline]+[best[k][1] for k in order if k!="RC_RC"]
    for _,row in sorted(ranked,key=lambda v:v[0]):
        if len(keep)>=10:
            break
        if row not in keep:
            keep.append(row)
    return keep,{"id":b["id"],"function":b["function"],"examined":count,"structures":len(best),
        "counts":topology_records,"within_screen":screened,"bound_conflicts":rejected,
        "representatives":[best[k][1] for k in order],"kept":len(keep),"truncated":len(keep)<count,
        "method":"unity cascade, lower Q first, per-stage independent RC endpoints, real source and load",
        "limitations":"端点基于理想跟随器，不保证区间内部峰值。频域复核使用实际引脚和独立宏模型。"}


def materialize(circuit,b,settings,source,measure):
    rail=b["supply"]
    connected=channels(b)
    groups=[]
    for ch,(start,finish) in enumerate(connected,1):
        varied=[]
        current=start
        amps={"vdd":rail,"gnd":"GND"}
        for letter,cell in zip(("a","b"),settings["sections"]):
            r,feedback,grounded=cell
            prefix=f"{ch}_{letter}"
            junction=circuit.node(prefix+"_in")
            out=circuit.node(prefix+"_out")
            first=circuit.node(prefix+"_lead") if feedback else junction
            varied.append(circuit.resistor(current,first,r,purpose="滤波输入"))
            varied.append(circuit.capacitor(junction,"GND",grounded))
            if feedback:
                varied.append(circuit.resistor(first,junction,r,purpose="二阶积分"))
                varied.append(circuit.capacitor(first,out,feedback))
            amps.update({"plus_"+letter:junction,"minus_"+letter:out,"out_"+letter:out})
            current=out
        varied.append(circuit.resistor(current,finish,settings["isolation"],purpose="容性负载隔离"))
        circuit.device(amps)
        decouple=circuit.capacitor(rail,"GND",b["bypass_f"],bypass=True)
        circuit.parts[decouple]["tolerance"]=b.get("bypass_tol",.1)
        groups.append(varied)
    hz=[row["hz"] for row in b["mask"]]
    grid=[round(v*1000) for v in hz]
    if any(abs(v*1000-m)>1e-6 for v,m in zip(hz,grid)):
        raise ValueError("有源频率网格为 1 mHz，改用独立 AC 试验")
    start,stop=min(grid),max(grid)
    step=math.gcd(*(v-start for v in grid))
    points=1+(stop-start)//step
    if points==2:
        points=3
    if not 3<=points<=20000:
        raise ValueError("离散频率不在有界采样格内，请拆分试验")
    corners=[("nom",None)]
    for side in ("low","high"):
        def closeness(i):
            edge="min" if side=="low" else "max"
            if edge not in b["mask"][i]:
                return math.inf
            actual=settings["ranges"][i][side+"_db"]
            return abs(b["mask"][i][edge]-actual)
        limiting=min(range(len(hz)),key=closeness)
        if math.isfinite(closeness(limiting)):
            corners.append((side,settings["ranges"][limiting][side+"_corner"]))
    for active,(_,output) in enumerate(connected):
        drives=[source("V",rail,value=b["supply_v"])]
        for j,(vin,receive) in enumerate(connected):
            drives.append(source("V",vin,value=(b["vin_max_v"]+b["vin_min_v"])/2,
                                 ac=1 if j==active else 0,series_ohm=b["source_ohm"]))
            drives.append(source("R",receive,value=b["load_ohm"]))
            if b["load_f"]:
                drives.append(source("C",receive,value=b["load_f"]))
        for label,bits in corners:
            factors={}
            if bits:
                for ref,sign in zip(groups[active],bits,strict=True):
                    factors[ref]=1+sign*circuit.parts[ref]["tolerance"]
            measures=[measure(f"band_{i}",output,"db",at=f["hz"],low=f.get("min"),high=f.get("max"))
                      for i,f in enumerate(b["mask"])]
            circuit.test(f"path{active+1}_{label}",drives,measures,max(hz),1,
                         mode="ac",start=min(hz),points=points,factors=factors,
                         condition={"independent":"unity-followers","channel":active+1,"corner":label})
    # Small-signal AC cannot establish rail headroom. Check both ends at DC after settling.
    for key,v in (("floor",b["vin_min_v"]),("ceiling",b["vin_max_v"])):
        drives=[source("V",rail,value=b["supply_v"])]
        limits=[]
        for j,(vin,receive) in enumerate(connected):
            drives.extend([source("V",vin,value=v,series_ohm=b["source_ohm"]),
                           source("R",receive,value=b["load_ohm"])])
            if b["load_f"]:
                drives.append(source("C",receive,value=b["load_f"]))
            tol=number(b["dc_error_v"],"直流容许误差",positive=True)
            limits.append(measure(f"receiver_{j}",receive,"find",at=.0008,low=v-tol,high=v+tol))
        circuit.test(key,drives,limits,.001,2e-6)
