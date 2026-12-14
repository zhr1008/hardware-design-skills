"""Build independent nodal experiments for three bounded analogue design methods."""
from itertools import product
import math
from types import SimpleNamespace

A0 = 100000.0  # deliberately visible test assumption, not a device specification


def opamp(lines, plus, minus, gbw):
    pole_cap = A0 / (2 * math.pi * gbw * 1000)
    lines.extend([f"Eamp raw 0 {plus} {minus} {A0:g}", "Rdom raw pole 1k",
                  f"Cdom pole 0 {pole_cap:.15g}", "Eout out 0 pole 0 1"])


def transfer(model, p, d):
    if model == "tia-stage":
        cf = (d["cf_pf"] + (p.cf_min_pf + p.cf_max_pf) / 2) * 1e-12
        ci = sum((p.cj_pf,p.cd_pf,p.ccm_pf,p.stray_pf))*1e-12
        rf = d["rf_kohm"] * 1000
        gbw = p.gbw_khz * 1000
        circuit = ["Iin 0 in DC 0 AC 1u", f"Rfb out in {rf:.15g}", f"Cfb out in {cf:.15g}", f"Cin in 0 {ci:.15g}"]
        opamp(circuit, "0", "in", gbw)
        def response(s, a):
            return -1e-6*a / (s*ci + (1+a)*(1/rf+s*cf))
        return circuit, gbw, p.band_khz*1000, response, "输入 1 µA 交流，最大 Ci，反馈寄生取中点。未测直流、噪声、过载和实际环路。"
    if model != "sk-lowpass":
        raise ValueError("没有对应实验")
    ra=(p.r_k+p.source_k)*1000
    rb=p.r_k*1000
    cf, cg=d["cf_nf"]*1e-9,d["cg_nf"]*1e-9
    gbw = p.gbw_mhz*1e6
    circuit=["Vin in 0 DC 0 AC 1",f"Ra in mid {ra:.15g}",f"Rb mid sense {rb:.15g}",
             f"Cf mid out {cf:.15g}", f"Cg sense 0 {cg:.15g}"]
    opamp(circuit, "sense", "out", gbw)
    def response(s, a):
        gain=a/(1+a)
        return gain/(1+s*(cg*(ra+rb)+ra*cf*(1-gain))+s*s*ra*rb*cf*cg)
    return circuit, gbw, p.target_hz, response, "输入 1 V 交流，源阻上界，标称阻容。不含有限输出阻抗、限幅及压摆率。"


def dc_states(p, d):
    # Solve the voltage extremes in the real circuit, not just its nominal resistors.
    # Thevenin equivalents are used only by the independent analytic path.
    lines = ["Vtest dummy 0 0", "Rdummy dummy 0 1k"]
    expected = {}
    corners = (1-p.rtol/100, 1+p.rtol/100) if p.rtol else (1,)
    for state in ("hi","lo"):
        for corner,sign in (("low",-1),("high",1)):
            vo=getattr(p,state+("_lo" if sign<0 else "_hi"))
            ref=p.ref_lo if sign<0 else p.ref_hi
            extra=corners if state=="hi" and p.pull_k else (1,)
            for i,(t1,t2,t4,tp) in enumerate(product(corners,corners,corners,extra)):
                key=state+corner+str(i)
                r1,r2,r4=(d[n]*1000*t for n,t in (("r1_kohm",t1),("r2_kohm",t2),("r4_kohm",t4)))
                rp=p.pull_k*1000*tp if state=="hi" else 0
                lines.extend([f"Vref{key} ref{key} 0 {ref:.15g}", f"Vsrc{key} v{key} 0 {vo:.15g}",
                              f"Ra{key} ref{key} th{key} {r1:.15g}", f"Rb{key} th{key} 0 {r2:.15g}"])
                if rp:
                    lines.append(f"Rp{key} v{key} o{key} {rp:.15g}")
                lines.append(f"Rf{key} {'o' if rp else 'v'}{key} th{key} {r4:.15g}")
                lines.append(f".measure dc {key} FIND v(th{key}) AT=0.5")
                rth=r1*r2/(r1+r2)
                expected[key]=(ref*r2/(r1+r2)*(r4+rp) + vo*rth)/(rth+r4+rp)
    lines.append(".dc Vtest 0 1 0.25")
    return lines, expected, "V", .00002, "输入翻转前两态，扫电阻独立角点及电源同向上下界。外加输入误差另计，未测内部迟滞、延时及噪声。"


def deck(work, candidate):
    key=work["model"]
    p=SimpleNamespace(**work["inputs"])
    d=candidate["details"]
    if key=="hysteresis":
        lines, expected, unit, error, scope=dc_states(p,d)
        assumptions={}
    else:
        lines, gbw, f, response, scope=transfer(key,p,d)
        expected={}
        for name,ratio in (("before",.1),("design",1),("after",10)):
            freq=f*ratio
            s=2j*math.pi*freq
            a=A0/(1+s*A0/(2*math.pi*gbw))
            expected[name]=20*math.log10(abs(response(s,a)))
            lines.append(f".measure ac {name} FIND vdb(out) AT={freq:.15g}")
        lines.append(f".ac dec 40 {f*.01:.15g} {f*100:.15g}")
        unit,error="dBV",.002
        assumptions={"open_loop_dc":A0,"gbw_hz":gbw,"test_hz":f}
    lines=["Bounded independent circuit model "+key,".save all",*lines,".end",""]
    if not all(math.isfinite(x) for x in expected.values()):
        raise ValueError("实验数值超出可用范围")
    spec={"schema":"hardware-spice-input-v1","netlist":"experiment.cir","model_files":[],
          "measurements":{k:{"unit":unit,"min":x-error,"max":x+error} for k,x in expected.items()}}
    return "\n".join(lines),spec,dict(expected=expected,unit=unit,numeric_tolerance=error,scope=scope,assumptions=assumptions)
