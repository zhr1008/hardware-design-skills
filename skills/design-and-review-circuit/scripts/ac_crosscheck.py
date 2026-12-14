"""Independent small-signal calculation for explicit, linear RLC pin graphs.

Nodal solution does not parse any SPICE deck. Absolute phasors are referenced to GND.
Only actual sweep sample locations can serve as independent numerical evidence.
"""
import math


def solve(graph,test,f):
    nets={net:i for i,net in enumerate(n for n in graph["nets"] if n!="GND")}
    sources=[s for s in test["sources"] if s["kind"]=="V"]
    regime=test["condition"].get("independent") if isinstance(test.get("condition"),dict) else None
    general=regime=="conductance_network" and bool(graph.get("channels"))
    active=regime=="unity-followers" or general
    followers=[]
    if active:
        for ref,part in graph["parts"].items():
            if part["kind"] in ("R","L","C","PORT","TP"):
                continue
            if not part.get("models"):
                raise ValueError(ref+" 缺少有源物理映射")
            for unit in part["models"]:
                if unit["type"] in ("inverter","buffer"):
                    ip,out,rail,negative=[part["pins"][pad] for pad in unit["order"]]
                    quiet={s["pos"]:s for s in sources if s.get("neg","GND")=="GND" and not s.get("ac")
                           and not s.get("series_ohm") and not s.get("pulse") and not s.get("pwl")}
                    if negative!="GND" or ip not in quiet or rail not in quiet or abs(quiet[ip]["dc"]-unit["threshold"])<.4:
                        raise ValueError("数字支路没有独立固定的静态工作点，不能简化交流复算")
                    continue
                if (unit["type"] not in ("opamp","subckt") or len(unit["order"])!=5 or
                        (unit["type"]=="subckt" and unit.get("ports")!=["IN+","IN-","VCC","VEE","OUT"])):
                    raise ValueError(ref+" 不符合独立单位增益反馈复算前提")
                ip,im,rail,negative,out=[part["pins"][pad] for pad in unit["order"]]
                if ((not general and out!=im) or out==ip or ip==im or negative!="GND"
                        or rail in (out,ip,"GND",im) or out=="GND"):
                    raise ValueError(ref+" 反馈拓扑已变更")
                if general and im!=out and not any(
                        p["kind"]=="R" and set(p["pins"].values())=={out,im} for p in graph["parts"].values()):
                    raise ValueError(ref+" 无独立负反馈电阻")
                followers.append((ip,im,out))
    n=len(nets)+len(sources)+len(followers)
    if n>128:
        raise ValueError("独立复算仅适用于不超过 128 个未知数的线性网络")
    a=[[0j]*(n+1) for _ in range(n)]
    def stamp(k,x,y,value):
        weight={"R":lambda:1/value,"C":lambda:1j*math.tau*f*value,
                "L":lambda:1/(1j*math.tau*f*value)}[k]()
        for p,q in ((x,y),(y,x)):
            if p!="GND":
                row=a[nets[p]]
                row[nets[p]]+=weight
                if q!="GND":
                    row[nets[q]]-=weight
    for ref,item in graph["parts"].items():
        if item["kind"] in ("PORT","TP"):
            continue
        if item["kind"] not in ("R","C","L"):
            if active:
                for unit in item["models"]:
                    if unit["type"] in ("inverter","buffer"):
                        # With both the input and supply AC grounded, only output resistance remains.
                        stamp("R",item["pins"][unit["order"][1]],"GND",unit["ro"])
                continue
            raise ValueError("含有源器件，独立线性复算不适用")
        stamp(item["kind"],*item["pins"].values(),item["value"]*test.get("factors",{}).get(ref,1))
    k=len(nets)
    for s in test["sources"]:
        x,y=s["pos"],s.get("neg","GND")
        amp=s.get("ac",0)
        if s["kind"]=="V":
            for p,sgn in ((x,1),(y,-1)):
                if p!="GND":
                    a[nets[p]][k]+=sgn
                    a[k][nets[p]]+=sgn
            a[k][k]-=s.get("series_ohm",0)
            a[k][n]=amp
            k+=1
        elif s["kind"]=="I":
            for p,sgn in ((x,-1),(y,1)):
                if p!="GND":
                    a[nets[p]][n]+=sgn*amp
        else:
            stamp(s["kind"],x,y,s["value"])
    # Ideal op amp: output is the unknown branch current. Enforce V+ = V- at its pins.
    for ip,im,out in followers:
        a[nets[out]][k]=1
        a[k][nets[im]]=1
        if ip!="GND":
            a[k][nets[ip]]=-1
        k+=1
    for col in range(n):
        pivot=max(range(col,n),key=lambda m:abs(a[m][col]))
        if abs(a[pivot][col])<1e-18:
            raise ValueError("独立频域复算矩阵奇异，检查参考电位和浮动端")
        a[col],a[pivot]=a[pivot],a[col]
        row=a[col]
        div=row[col]
        for i in range(col,n+1):
            row[i]/=div
        for m,other in enumerate(a):
            if m==col or other[col]==0:
                continue
            scale=other[col]
            for i in range(col,n+1):
                other[i]-=scale*row[i]
    return {"GND":0j,**{name:a[idx][n] for name,idx in nets.items()}}


def compare(graph,test,values):
    out=[]
    for metric in test["metrics"]:
        f=metric["at"]
        sample=(f-test["start"])*(test["points"]-1)/(test["stop"]-test["start"])
        if not math.isclose(sample,round(sample),abs_tol=1e-9):
            raise ValueError("量测频率不在扫频样点，禁止用插值掩盖高 Q 峰值")
        v=solve(graph,test,f)
        amp=abs(v[metric["net"]]-v[metric.get("minus","GND")])
        if metric["op"]=="db" and amp==0:
            raise ValueError("零幅值不能按有限 dB 作判据")
        expected=20*math.log10(amp) if metric["op"]=="db" else amp
        native=float(values[metric["id"]]["value"])
        ok=math.isclose(expected,native,rel_tol=1.1e-5,abs_tol=2e-7)
        if not math.isfinite(expected) or not math.isfinite(native):
            raise ValueError("频域结果不是有限数值")
        within=metric.get("min",-math.inf)<=expected<=metric.get("max",math.inf)
        details={}
        if (isinstance(test.get("condition"),dict) and
            test["condition"].get("independent") in ("unity-followers","conductance_network")):
            if metric["op"]!="db":
                raise ValueError("单位增益对照只支持明确 dB 判据")
            # Different model fidelity. Both values must pass the original limits;
            # the extra discrepancy budget is a screening criterion, not a datasheet limit.
            details={"comparison":"ideal_vcvs_vs_macromodel","delta_db":abs(native-expected),
                     "review_above_db":.5,"pointwise_equal":ok}
            if test["condition"]["independent"]=="conductance_network":
                if not graph.get("channels"):
                    raise ValueError("缺少实际电导网络")
                # Single-pole bandwidth is absent from the ideal DC loop model.
                # An upper-only stopband still has to pass on both physical and ideal graphs.
                details["comparison"]="pin_KCL_vs_macromodel"
                if "min" not in metric and metric["at"]==test["stop"]:
                    details["review_above_db"]=6.0
            ok=details["delta_db"]<=details["review_above_db"]
        out.append({"id":metric["id"],"hz":f,"analytic":expected,"native":native,"agrees":ok,"within":within,**details})
    return out


def endpoint_scan(graph):
    """Explore all tolerance endpoints for a small linear network without prescribed corners."""
    from itertools import product
    ac=[t for t in graph["tests"] if t.get("mode")=="ac" and not t.get("factors")]
    linear=all(p["kind"] in {"R","L","C","PORT","TP"} for p in graph["parts"].values())
    varied={ref:p["tolerance"] for ref,p in graph["parts"].items() if p.get("tolerance")}
    if not ac or not linear or not varied:
        return None
    points=sum(len(t["metrics"]) for t in ac)
    if len(varied)>10 or 2**len(varied)*points>6144 or len(graph["nets"])>24:
        return {"status":"scope_limit","tested":0,"ranges":[]}
    ranges=[]
    total=0
    for test in ac:
        for metric in test["metrics"]:
            samples=[]
            for signs in product((-1,1),repeat=len(varied)):
                factors={ref:1+s*varied[ref] for ref,s in zip(varied,signs)}
                v=solve(graph,{**test,"factors":factors},metric["at"])
                magnitude=abs(v[metric["net"]]-v[metric.get("minus","GND")])
                x=20*math.log10(max(1e-100,magnitude)) if metric["op"]=="db" else magnitude
                samples.append((x,factors))
            total+=len(samples)
            lo=min(samples,key=lambda row:row[0])
            hi=max(samples,key=lambda row:row[0])
            margins=(lo[0]-metric.get("min",-math.inf),metric.get("max",math.inf)-hi[0])
            worst=lo if margins[0]<margins[1] else hi
            ranges.append({"test":test["id"],"id":metric["id"],"hz":metric["at"],"min":lo[0],
                           "max":hi[0],"factors":worst[1],"inside":min(margins)>=0})
    return {"status":"inside_endpoints" if all(row["inside"] for row in ranges) else "corner_counterexample",
            "tested":total,"ranges":ranges,"scope":"分立独立端点组合。未证明端点之间的极值、批次、相关性或连续频带。"}
