"""只从经过复算的数值创建实验。电路边界、激励与测量单位逐项声明。"""
import math
from pathlib import Path
import json


def experiment(title, commands, measurements):
    lines = [title, ".temp 25", ".options reltol=1e-8 abstol=1e-13 vntol=1e-11", ".save all", *commands, ".end", ""]
    spec = {"schema":"hardware-spice-input-v1", "netlist":"experiment.cir", "model_files":[],
            "measurements":measurements}
    return "\n".join(lines), spec


def acquisition(p, candidate):
    """前置级已建立后，对本地采样端施加最坏残阶跃。"""
    d=candidate["details"]
    t=d["window_us"]*1e-6
    total_cap=p["cap"]*1e-12
    r=p["iso"]*(1+p["rtol"]/100)
    step=p["step"]
    commands=[f"Vstep vin 0 DC {step:.15g}",f"R3 vin node {r:.15g}"]
    if p["source"]:
        commands.append(f"Rsource node adc {p['source']:.15g}")
    else:
        commands[1]=f"R3 vin adc {r:.15g}"
    commands+= [f"C3 adc 0 {total_cap:.15g} IC=0",
                "Berror residual 0 V=abs(V(vin)-V(adc))*1e6",
                f".tran {t/4000:.15g} {t*1.05:.15g} 0 {t/4000:.15g} uic",
                f".measure tran settling FIND v(residual) AT={t:.15g}"]
    return experiment("SAR worst residual step at the selected acquisition window",commands,
                      {"settling":{"min":0,"max":d["settling_budget_uv"],"unit":"uV"}})


def frequency(p, topology):
    """闭环理想单位增益。每种接法分别抽查所有公差顶点的两个限值点。"""
    from itertools import product
    lines=["Vinput vin 0 DC 0 AC 1"]
    specs={}
    for i, signs in enumerate(product((-1,1),repeat=2 if topology=="buffered_rc" else 4)):
        x,y,z,w = signs if len(signs)==4 else (signs[0],1,signs[1],1)
        r1=p["r"]*(1+x*p["rtol"]/100)
        r2=p["r"]*(1+y*p["rtol"]/100)
        c1=p["c"]*1e-9*(1+z*p["ctol"]/100)
        c2=p["c"]*1e-9*(1+w*p["ctol"]/100)*(2 if topology=="sk_ratio2" else 1)
        if topology=="buffered_rc":
            lines.append(f"R1x{i} vin sense{i} {r1:.15g}")
        else:
            lines.extend([f"R1x{i} vin mid{i} {r1:.15g}", f"R2x{i} mid{i} sense{i} {r2:.15g}",
                          f"C2x{i} mid{i} buf{i} {c2:.15g}"])
        lines.extend([f"C1x{i} sense{i} 0 {c1:.15g}", f"Ebuf{i} buf{i} 0 sense{i} 0 1"])
        for kind,freq,limits in [("pass",p["pass_hz"],{"min":-p["loss"],"max":p["loss"]}),
                                 ("stop",p["stop_hz"],{"max":-p["atten"]})]:
            name=f"{kind}_v{i}"
            lines.append(f".measure ac {name} FIND vdb(buf{i}) AT={freq:.15g}")
            specs[name]={"unit":"dB",**limits}
    lines.append(f".ac lin 3 {p['pass_hz']:.15g} {p['stop_hz']:.15g}")
    return experiment("Ideal buffered front filter only - tolerance vertices",lines,specs)


def bus(p):
    """两个独立测试夹具，分别检查最慢上升电阻和最坏拉低电阻，不叠加不可共存的角点。"""
    voltage=p["vdd"]
    commands=[f"Vbus supply 0 DC {voltage:.15g}", f"Vsense low 0 DC {p['vol']:.15g}",
              f"Iother 0 low DC {p['leak']*1e-6:.15g}"]
    for sign,tag in ((1,"high"),(-1,"low")):
        r=p["ohm"]*(1+sign*p["tol"]/100)*(1+sign*p["ppm"]*p["delta"]/1e6)
        commands.append(f"Rmain{tag} supply {tag} {r:.15g}")
        if p["parallel"]:
            second=p["parallel"]*(1+sign*p["external_tol"]/100)
            commands.append(f"Rexternal{tag} supply {tag} {second:.15g}")
    cap=(p["cap"]+p["probe"])*1e-12
    t=p["rise"]*1e-9
    commands.extend([f"Cequiv high 0 {cap:.15g} IC=0",
                     f".tran {t/4000:.15g} {t*3:.15g} 0 {t/4000:.15g} uic",
                     f".measure tran trise TRIG v(high) VAL={0.3*voltage:.15g} RISE=1 "
                     f"TARG v(high) VAL={0.7*voltage:.15g} RISE=1",
                     f".measure tran sink FIND i(Vsense) AT={t:.15g}"])
    return experiment("Open drain - independent high and low corners",commands,
                      {"trise":{"unit":"s","min":0,"max":t},
                       "sink":{"unit":"A","min":0,"max":p["sink"]*1e-3}})


def decks(study, selected):
    p=study["inputs"]
    if study["model"]=="adc-chain":
        return {"filter":frequency(p,selected["details"]["topology"]),
                "acquisition":acquisition(p,selected)}
    if study["model"]=="bus-corners":
        return {"pullup":bus(p)}
    raise ValueError("当前模型不支持网表输出")


def compare(measurements, candidate, kind):
    values={k:float(v["value"]) for k,v in measurements.items() if v.get("status") in ("pass","fail")}
    if len(values)!=len(measurements) or not values or not all(map(math.isfinite,values.values())):
        raise ValueError("量测有缺失或非有限数")
    metrics={m["id"]:m for m in candidate["metrics"]}
    if kind=="filter":
        # 原生端对照的是前滤波器本身。采样端附加上界在解析判定中单列。
        tests=[("passband",max(abs(v) for k,v in values.items() if k.startswith("pass_")),
                metrics["passband"]["value"]-candidate["details"]["local_drop_db"],0.001),
               ("stopband",min(-v for k,v in values.items() if k.startswith("stop_")),metrics["stopband"]["value"],0.001)]
    elif kind=="acquisition":
        expected=metrics["settling"]["value"]
        tests=[("settling",values["settling"],expected,max(0.0001,abs(expected)*0.0001))]
    else:
        tests=[("rise",values["trise"]*1e9,metrics["rise"]["value"],max(0.0001,metrics["rise"]["value"]*0.0001)),
               ("low",values["sink"]*1e3,metrics["low"]["value"],max(0.00001,metrics["low"]["value"]*0.0001))]
    return [{"id":key,"unit":metrics[key]["unit"],"measured":measured,"calculated":calculated,
             "numerical_tolerance":band,"agrees":abs(measured-calculated)<=band}
            for key,measured,calculated,band in tests]
