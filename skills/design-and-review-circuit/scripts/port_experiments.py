"""Generate tests from the port contract, independently of which wiring won."""
from __future__ import annotations

import math
from itertools import product

from design_graph import fingerprint


def points(b):
    keys=list(b["inputs"])
    spans=[p["range_v"] if p.get("role")!="reference" else [sum(p["range_v"])/2]
           for p in b["inputs"].values()]
    # Alternate extremes so the common-mode edge and differential reversals are both present.
    order=list(product(*spans))
    data=[]
    while order:
        data.append(dict(zip(keys,order.pop(0))))
        if order:
            data.append(dict(zip(keys,order.pop())))
    return data


def voltage(weights,values):
    return sum(v*values[k]for k,v in weights.items())


def experiments(b,choice):
    from synthesize import source,measure
    grid=points(b)
    gains=choice["target"]
    active=bool(choice["driver"])
    outputs=list(b["outputs"])
    settings=b.get("settling")
    edge=settings["transition_s"] if settings else 1e-6
    check_at=settings["after_s"] if settings else 50e-6
    period=max(100e-6,check_at*3,edge*10)
    def fixture(load):
        external=[]
        if active:
            external.append(source("V",b["supply"]["net"],value=b["supply"]["v"]))
        for key in outputs:
            if load["ohm"] is not None:
                external.append(source("R",key,value=load["ohm"]))
            if load["f"]:
                external.append(source("C",key,value=load["f"]))
        return external
    tests=[]
    def table(index,load,values,tag,transient=False):
        # Start at the centre bias used for small-signal analysis, then step to
        # every requested corner. Never discard a failed cold-start test.
        centre={n:sum(s["range_v"])/2 for n,s in b["inputs"].items()}
        values=[centre,*values]
        entries=fixture(load)
        for sig,cfg in b["inputs"].items():
            waveform=[0.0,values[0][sig]]
            for p,vals in enumerate(values[1:],1):
                waveform.extend([period*p,values[p-1][sig],period*p+edge,vals[sig]])
            waveform.extend([period*len(values),values[-1][sig]])
            entries.append(source("V",sig,value=values[0][sig],pwl=waveform,series_ohm=cfg["source_ohm"]))
        metrics=[]
        comparisons=[]
        for p,vals in enumerate(values):
            for col,y in enumerate(outputs):
                target=voltage(gains[y],vals)
                low=max(target-load["error_v"],b["window_v"][0])
                high=min(target+load["error_v"],b["window_v"][1])
                ref=f"v{p}_{col}"
                metrics.append(measure(ref,y,"find",at=period*(p+.9),low=low,high=high))
                if p>1 and transient:
                    interval=[p*period+check_at,period*(p+.95)]
                    for typ in ("min","max"):
                        test=f"{typ}{p}_{col}"
                        metrics.append(measure(test,y,typ,interval=interval,low=b["window_v"][0],high=b["window_v"][1]))
                        comparisons.append([test,ref,settings["error_v"]])
        tests.append({"id":f"port{index}_{tag}","sources":entries,"stop":period*len(values),
                      "step":min(period/240,edge/5,check_at/80),"metrics":metrics,
                      "condition":{"vectors":values,"initial_bias":"range_centres","post_settle":comparisons,"edge_s":edge,
                                   "period_s":period,"load":load,"goal_sha256":fingerprint(gains)}})
    for i,load in enumerate(b["loads"],1):
        step=min(8,max(1,128//len(outputs)))
        for j in range(0,len(grid),step):
            table(i,load,grid[j:j+step],f"box{j}")
        if settings:
            # Exercise the largest required transition at each output, using the target signs.
            changes=[]
            for y,w in gains.items():
                pair=[{n:(sum(v["range_v"])/2 if v.get("role")=="reference" else
                          v["range_v"][int((w.get(n,0)>0)==high)])for n,v in b["inputs"].items()}
                      for high in (False,True)]
                if pair[0]!=pair[1] and pair not in changes and list(reversed(pair)) not in changes:
                    changes.append(pair)
            for j,pair in enumerate(changes):
                table(i,load,[*pair,pair[0]],f"step{j}",True)
        if not b.get("band"):
            continue
        spec=b["band"]
        for column,(key,x) in enumerate(b["inputs"].items()):
            if x.get("role")=="reference":
                continue
            entries=fixture(load)
            for sig,cfg in b["inputs"].items():
                entries.append(source("V",sig,value=sum(cfg["range_v"])/2,
                                      ac=1 if key==sig else 0,series_ohm=cfg["source_ohm"]))
            metrics=[]
            for j,(label,row) in enumerate(gains.items()):
                if key not in row:
                    continue
                g=20*math.log10(abs(row[key]))
                metrics.append(measure(f"low_{j}",label,"db",at=spec["pass_hz"],
                                       low=g-spec["pass_db"],high=g+spec["pass_db"]))
                metrics.append(measure(f"high_{j}",label,"db",at=spec["stop_hz"],high=g-spec["stop_db"]))
            if metrics:
                tests.append({"id":f"port{i}_frequency{column}","sources":entries,"mode":"ac",
                    "metrics":metrics,"start":spec["pass_hz"],"stop":spec["stop_hz"],"points":201,"step":1,
                    "condition":{"independent":"conductance_network" if active else "passive",
                                 "load":load,"excited":key,"goal_sha256":fingerprint(gains)}})
    if len(tests)>48:
        raise ValueError("全部负载和边沿超过 48 个实验，须分组重跑，不截短工况")
    return tests


def settling_report(test,native):
    condition=test.get("condition",{})
    pairs=condition.get("post_settle",[]) if isinstance(condition,dict) else []
    if not pairs:
        return None
    result=[]
    for measured,reference,cap in pairs:
        records=native.get("measurements",{})
        if any(key not in records or records[key].get("value") is None for key in (measured,reference)):
            return {"status":"needs_evidence","missing":[measured,reference]}
        delta=abs(float(records[measured]["value"])-float(records[reference]["value"]))
        result.append({"measured":measured,"steady":reference,"delta_v":delta,"budget_v":cap,"within":delta<=cap})
    return {"status":"pass" if all(v["within"]for v in result) else "fail","checks":result,
            "scope":"相同负载的全窗 min/max 对末值。只核模型和离散时间步。"}
