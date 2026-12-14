"""Bounded topology synthesis from transfer masks, independent of use case and part numbers.

Forward solution uses ABCD matrices. Validate the selected physical graph independently in
ngspice. Discrete frequencies and endpoint corners do not prove an entire response envelope.
"""
from itertools import product
import math
from design_graph import check_fields, number


def validate(spec):
    for key in ("source_ohm","load_ohm"):
        number(spec[key],key,positive=True)
    if spec.get("input")==spec.get("output"):
        raise ValueError("传输试验的输入输出必须不同")
    depth=spec["max_parts"]
    if type(depth) is not int or not 1<=depth<=5:
        raise ValueError("工作态单次探索 1 至 5 个元件")
    samples=spec["mask"]
    if not isinstance(samples,list) or not 1<=len(samples)<=8:
        raise ValueError("频率模板需要 1 至 8 个频点")
    points=set()
    for row in samples:
        check_fields(row,{"hz","min_db","max_db"},"频率目标")
        hz=number(row["hz"],"频率",positive=True)
        if hz in points or not set(row).intersection({"min_db","max_db"}):
            raise ValueError("每个频点只出现一次且至少有一个边界")
        points.add(hz)
        lo=number(row.get("min_db",-400),"增益下界")
        hi=number(row.get("max_db",400),"增益上界")
        if hi<lo:
            raise ValueError("电压增益上、下界矛盾")
    options=[]
    for kind,key in (("R","resistors"),("C","capacitors"),("L","inductors")):
        if key not in spec:
            continue
        tag=kind.lower()+"_tol"
        tol=number(spec[tag],tag,nonnegative=True)
        if tol>=1 or not isinstance(spec[key],list) or not spec[key]:
            raise ValueError("候选值集合或器件容差无效")
        for value in dict.fromkeys(spec[key]):
            options.append((kind,number(value,key,positive=True),tol))
    # Bound total calculations before expanding combinations. No silent random subsampling.
    count=sum(len(options)**n * 2**n * len(samples) for n in range(1,depth+1))
    if not options or count>1_800_000:
        raise ValueError("传输模板为空或组合过多，请缩小分档、频点或元件数量")
    return depth,options


def transfer(ladder,frequency,source,load,signs):
    a,b,c,d=1.,source,0.,1.
    jw=complex(0,math.tau*frequency)
    for i,(kind,value,span) in enumerate(ladder):
        v=value*(1+span*signs[i])
        z=v if kind=="R" else 1/(jw*v) if kind=="C" else jw*v
        if i%2:
            # ABCD multiplied by the parallel branch [1,0;1/Z,1].
            a,c=a+b/z,c+d/z
        else:
            # Series branch [1,Z;0,1].
            b,d=b+a*z,d+c*z
    magnitude=abs(a+b/load)
    return -20*math.log10(max(1e-24,magnitude))


def evaluate(spec,constructor,measure):
    depth,options=validate(spec)
    load,source=spec["load_ohm"],spec["source_ohm"]
    for n in range(1,depth+1):
        signs=list(product((-1,1),repeat=n))
        for ladder in product(options,repeat=n):
            checks=[]
            corners=[]
            for target in spec["mask"]:
                hz=target["hz"]
                samples=[transfer(ladder,hz,source,load,case) for case in signs]
                for field,select in (("min_db",min),("max_db",max)):
                    if field not in target:
                        continue
                    value=select(samples)
                    corner=signs[samples.index(value)]
                    lower=field=="min_db"
                    checks.append(measure(str(hz)+" Hz "+("最低" if lower else "最高")+"增益",value,"dB",
                                          low=target[field] if lower else None,high=target[field] if not lower else None,
                                          estimate=True))
                    corners.append({"hz":hz,"gain_db":value,"signs":list(corner),"limit":target[field],
                                    "side":"min" if lower else "max"})
            settings={"elements":[{"connection":"shunt" if i%2 else "series","kind":k,"value":v,"tol":t}
                                  for i,(k,v,t) in enumerate(ladder)],
                      "corner_checks":corners,"corners_per_point":len(signs)}
            shape="_".join(("p" if i%2 else "s")+entry[0] for i,entry in enumerate(ladder))
            yield constructor(spec,shape,settings,checks,n,
                              "独立 SPICE 重建实际引脚和负载，在每个最差离散角点复验。另扫带内峰值、有效容值、ESR 和偏置。")


def materialize(circuit,b,settings,source,measure):
    elements=settings["elements"]
    later=sum(el["connection"]=="series" for el in elements)
    current=b["input"]
    refs=[]
    for i,element in enumerate(elements):
        kind=element["kind"]
        if element["connection"]=="series":
            later-=1
            target=circuit.node("n"+str(i)) if later else b["output"]
        else:
            target="GND"
        part={"kind":kind,"value":element["value"],"pins":[current,target],"tolerance":element["tol"],
              "package":b.get(kind.lower()+"_package",kind+"0603"),"purpose":"离散频响综合"}
        refs.append(circuit.add(kind,part))
        if element["connection"]=="series":
            current=target
    for i,point in enumerate(settings["corner_checks"]):
        f=point["hz"]
        factors={ref:1+s*el["tol"] for ref,s,el in zip(refs,point["signs"],elements)}
        lower=point["side"]=="min"
        limit=point["limit"]
        circuit.test("edge"+str(i),[source("V",b["input"],value=0,ac=1,series_ohm=b["source_ohm"]),
                     source("R",b["output"],value=b["load_ohm"])],
                     [measure("gain",b["output"],"db",at=f,low=limit if lower else None,
                              high=limit if not lower else None)],1.5*f,1,start=f/2,mode="ac",points=3,
                     factors=factors,condition="端点组合复验 "+str(f)+" Hz")
