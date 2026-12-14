"""Synthesize and reject local component choices from TI topology equations, not a stock BOM."""
from __future__ import annotations

from itertools import product
import math
import re
import unicodedata


# These examples each solve one particular circuit. A document can still be
# explicitly requested for comparison when the associated solver is inapplicable.
METHOD_GUIDES = {"tia-stage": "SBOA220B", "hysteresis": "SNOA997A", "sk-lowpass": "SBOA226"}


def exclusions(positive_text):
    """Return an actionable reason for an explicit topology mismatch, never a design failure."""
    text = unicodedata.normalize("NFKC", positive_text).casefold()
    blocked = {}
    if re.search(r"交流耦合|雪崩|(?<![a-z])apd(?![a-z])|对数放大|光敏(?:电阻|三极管)|光电三极管|"
                 r"photo(?:resistor|transistor)|(?<![a-z])ldr(?![a-z])", text):
        blocked["tia-stage"] = "先核传感器与偏置。分压、集电极负载、雪崩或对数读出不能直接套用线性光电二极管跨阻模型。"
    if re.search(r"非反相(?!输入端)|同相\s*(?:输入的?|型|式)?\s*(?:迟滞|滞回|滞环|施密特)?\s*比较器|"
                 r"比较器.{0,6}同相(?:型|式)|"
                 r"窗口比较|non[- ]?inverting|window comparator", text):
        blocked["hysteresis"] = "按输入极性和输出翻转前的状态重列节点方程。当前双门限模型只用于反相比较器。"
    if re.search(r"高通|带通|带阻|切比雪夫|贝塞尔|多重反馈|非单位增益|多路反馈|"
                 r"chebyshev|bessel|multiple.feedback|high.pass|band.pass", text):
        blocked["sk-lowpass"] = "先识别滤波类型、阶数与反馈拓扑，当前只算二阶等阻单位增益巴特沃斯低通。"
    # A gain may be written either as "2 倍增益" or as "增益 2 倍".
    text = re.sub(r"([+-]?(?:\d+(?:\.\d+)?|\.\d+))\s*(倍|db|×|x)\s*(?:的)?(?:电压|通带)?增益",
                  r"增益 \1\2", text)
    # A different pass-band gain or an explicitly specified Q changes the equations.
    for match in re.finditer(r"(?:(?:增益|(?<![a-z])gain)\s*(?:=|为|取|:|是)?|"
                             r"(?<![a-z0-9])q(?:\s*值\s*(?:=|为|取|:|是)?|\s*(?:=|为|取|:|是)))\s*"
                             r"([+-]?(?:\d+(?:\.\d+)?|\.\d+))\s*(db|倍|v/v|x|×)?(?![a-z0-9.])", text):
        value = float(match[1])
        q_target = match[0].startswith("q")
        if q_target and not math.isclose(value, 1 / math.sqrt(2), abs_tol=.005):
            blocked["sk-lowpass"] = "要求的 Q 与巴特沃斯目标不同。按指定 Q 重新求解，不能直接沿用本方案的电容比。"
        if not q_target and value != (0 if match[2] == "db" else 1):
            blocked["sk-lowpass"] = "通带增益不为 1。若由本级实现须重列传递函数，若单独放大须先分配级间增益。"
    return blocked


def guide_exclusion(row, blocked):
    for key, reason in blocked.items():
        if METHOD_GUIDES[key] in row.get("terms", ()):
            return reason
    return None


# Nominal grids for a local search. Neither a catalogue nor proof of availability.
R_GRID = (100,102,105,107,110,113,115,118,121,124,127,130,133,137,140,143,147,150,154,158,
          162,165,169,174,178,182,187,191,196,200,205,210,215,221,226,232,237,243,249,255,
          261,267,274,280,287,294,301,309,316,324,332,340,348,357,365,374,383,392,402,412,
          422,432,442,453,464,475,487,499,511,523,536,549,562,576,590,604,619,634,649,665,
          681,698,715,732,750,768,787,806,825,845,866,887,909,931,953,976)
C_GRID = (10,11,12,13,15,16,18,20,22,24,27,30,33,36,39,43,47,51,56,62,68,75,82,91)


def nearest(value, series, count=3):
    if not math.isfinite(value) or value <= 0:
        raise ValueError("无法由当前目标反求正的标称值")
    decade = math.floor(math.log10(value)) - (len(str(series[0])) - 1)
    grid = (float(f"{x * 10.0 ** n:.12g}") for n in (decade-1, decade, decade+1) for x in series)
    return sorted(grid, key=lambda x: (abs(math.log(x / value)), x))[:count]


def fraction(value):
    if not 0 <= value < 100:
        raise ValueError("偏差百分数须在 [0,100) 内")
    return value / 100


def order(options):
    # Always preserve the failed alternatives and their exact worst cases.
    return sorted(options, key=lambda r: ({"inside":0, "uncertain":1, "outside":2}[r["screen"]],
                                          len(r["violations"]), r["details"]["cost"]))


def tia(p, _):
    from linked_studies import check, option, ordered, positive
    positive(p,"imax_ua span_req headroom gbw_khz band_khz")
    ordered(p, ("cf_min_pf","cf_max_pf"))
    t, u = fraction(p.rtol), fraction(p.ctol)
    ci = math.fsum([p.cj_pf, p.cd_pf, p.ccm_pf, p.stray_pf])
    if ci <= 0:
        raise ValueError("必须计入实际输入电容")
    err = p.dc_err_mv * .001
    rmin = 1000*p.span_req / (p.imax_ua*(1-t))
    rmax = 1000*(p.headroom-err) / (p.imax_ua*(1+t))
    rows = []
    for r in nearest((rmin+max(0,rmax))/2,R_GRID):
        ra,rb = r*(1-t), r*(1+t)
        k = 2*math.pi*ra*p.gbw_khz*1e-6
        # k C^2 - C - Ci > 0. Lower bound from stability, upper from feedback pole.
        lower = ((1+math.sqrt(1+4*k*ci))/(2*k)-p.cf_min_pf)/(1-u)
        upper = (1e6/(2*math.pi*rb*p.band_khz)-p.cf_max_pf)/(1+u)
        centre = math.sqrt(max(0, lower)*max(0, upper))
        if not centre:
            centre = max(lower, upper*.75, .01)
        for cf in nearest(centre,C_GRID):
            ca,cb=cf*(1-u)+p.cf_min_pf,cf*(1+u)+p.cf_max_pf
            bandwidth = 1e6/(2*math.pi*rb*cb)
            gbw = 1e6*(ci+ca)/(2*math.pi*ra*ca**2)
            rows.append(option(f"Rf {r:g} kΩ · Cf {cf:g} pF",[
                check(p,"span","最小跨度",p.imax_ua*ra/1000,"V",p.span_req,"imax_ua rtol span_req",minimum=True),
                check(p,"swing","最大偏移含直流误差",p.imax_ua*rb/1000+err,"V",p.headroom,
                      "imax_ua rtol dc_err_mv headroom"),
                check(p,"pole","反馈极点下界",bandwidth,"kHz",p.band_khz,
                      "rtol ctol cf_max_pf band_khz",minimum=True),
                check(p,"gbw","简化模型所需 GBW",gbw,"kHz",p.gbw_khz,
                      "rtol ctol cj_pf cd_pf ccm_pf stray_pf cf_min_pf gbw_khz",strict=True)
            ], rf_kohm=r, cf_pf=cf, ci_pf=ci, actual_cf_pf=[ca,cb], nominal_r_kohm=[rmin,rmax],
               nominal_cf_pf=[max(0,lower),upper], cost=abs(math.log(cf/centre))+abs(r-(rmin+rmax)/2)/rmin,
               topology="单向光电流，Rf 与 Cf 并联，非反相端由低阻偏置驱动"))
    return order(rows)


def threshold(vref, source, r1, r2, rf):
    return (vref/r1+source/rf)/(1/r1+1/r2+1/rf)


def hysteresis(p, _):
    from linked_studies import check, option, ordered, positive
    positive(p,"fall_v rise_v ref_lo hi_lo r2_k")
    ordered(p, ("ref_lo","ref_hi"), ("hi_lo","hi_hi"), ("lo_lo","lo_hi"), ("cm_lo","cm_hi"))
    if not p.lo_hi < p.fall_v < p.rise_v < min(p.hi_lo, p.ref_lo):
        raise ValueError("要求低态上限 < 下降门限 < 上升门限 < 基准与高态下限")
    rt=fraction(p.rtol)
    ref,voh,vol=(p.ref_lo+p.ref_hi)/2,(p.hi_lo+p.hi_hi)/2,(p.lo_lo+p.lo_hi)/2
    low,high=p.fall_v,p.rise_v
    # Eliminate R1 using the low state. At the upper threshold solve for R4.
    def r1_for(r4):
        return (ref-low)/(low/p.r2_k+(low-vol)/r4)
    lo,hi=p.r2_k*1e-12,p.r2_k*1e12
    def predicted(r4):
        return threshold(ref,voh,r1_for(r4),p.r2_k,r4+p.pull_k)
    if not predicted(lo)>high>predicted(hi):
        raise ValueError("反馈比超出可求解范围")
    for _ in range(96):
        m=(lo+hi)/2
        if predicted(m)>high:
            lo=m
        else:
            hi=m
    rows=[]
    for r1,r4 in product(nearest(r1_for(hi),R_GRID),nearest(hi,R_GRID)):
        rising,falling=[],[]
        for r1a,r2a,r4a in product(*[(r*(1-rt),r*(1+rt))for r in (r1,p.r2_k,r4)]):
            for rpu,ve,vh in product((p.pull_k*(1-rt),p.pull_k*(1+rt)),(p.ref_lo,p.ref_hi),(p.hi_lo,p.hi_hi)):
                rising.append(threshold(ve,vh,r1a,r2a,r4a+rpu))
            for ve,vl in product((p.ref_lo,p.ref_hi),(p.lo_lo,p.lo_hi)):
                falling.append(threshold(ve,vl,r1a,r2a,r4a))
        err=p.err_mv*.001
        h=(min(rising)-err,max(rising)+err)
        l=(min(falling)-err,max(falling)+err)
        # Independent upper/lower envelopes need not occur at the same temperature.
        # A separated pair is sufficient. Overlap requires coupled corner analysis.
        margin=(h[0]-l[1])*1000
        exact=(p.ref_lo==p.ref_hi and not rt)
        base="rtol ref_lo ref_hi r2_k err_mv"
        up=base+" hi_lo hi_hi pull_k"
        down=base+" lo_lo lo_hi"
        both=base+" hi_lo hi_hi pull_k lo_lo lo_hi"
        rows.append(option(f"R1 {r1:g} kΩ · R4 {r4:g} kΩ",[
            check(p,"rising","输入上升翻低最差误差",max(abs(x-high) for x in h)*1000,"mV",p.band_mv,
                  up+" rise_v band_mv"),
            check(p,"falling","输入下降翻高最差误差",max(abs(x-low) for x in l)*1000,"mV",p.band_mv,
                  down+" fall_v band_mv"),
            check(p,"gap","两包络间最小净迟滞",margin,"mV",p.noise_mv,both+" noise_mv",minimum=True,strict=True,
                  valid=margin>p.noise_mv or exact),
            check(p,"cm_min","低端门限",min(h[0],l[0]),"V",p.cm_lo,both+" cm_lo",minimum=True),
            check(p,"cm_max","高端门限",max(h[1],l[1]),"V",p.cm_hi,both+" cm_hi")
        ], r1_kohm=r1, r2_kohm=p.r2_k, r4_kohm=r4, pullup_kohm=p.pull_k, rising_v=list(h), falling_v=list(l),
           ideal_kohm=[r1_for(hi),hi], output="open_drain" if p.pull_k else "push_pull",
           cost=abs(threshold(ref,voh,r1,p.r2_k,r4+p.pull_k)-high)+abs(threshold(ref,vol,r1,p.r2_k,r4)-low)))
    return order(rows)


def factor(q):
    # Positive root for |H(jw)|^2 = 1/2. Rationalized for very small Q.
    a=1-1/(2*q*q)
    b=math.hypot(a,1)
    return math.sqrt(a+b if a>=0 else 1/(b-a))


def sk(p, _):
    from linked_studies import check, option, ordered, positive
    positive(p,"target_hz q_min q_max r_k gbw_mhz sr_vus peak_v")
    ordered(p, ("q_min","q_max"))
    t,u,ft=map(fraction,(p.rtol,p.ctol,p.freq_tol))
    q0=1/math.sqrt(2)
    if not p.q_min<=q0<=p.q_max:
        raise ValueError("此方法以二阶巴特沃斯为目标；其他 Q 请用对应传递函数综合")
    centre=1e6/(2*math.pi*p.target_hz*p.r_k)
    a=(p.r_k*(1-t),p.r_k*(1+t)+p.source_k)
    b=(p.r_k*(1-t),p.r_k*(1+t))
    rows=[]
    for cf,cg in product(nearest(centre*math.sqrt(2),C_GRID),nearest(centre/math.sqrt(2),C_GRID)):
        f=(cf*(1-u),cf*(1+u))
        g=(cg*(1-u),cg*(1+u))
        def q(x,y,c,d):
            return math.sqrt(x*y*c/d)/(x+y)
        def pole(x,y,c,d):
            return 1e6/(2*math.pi*math.sqrt(x*y*c*d))
        qlo=min(q(x,y,f[0],g[1]) for x,y in product(a,b))
        qhi=.5*math.sqrt(f[1]/g[0])  # Ra = Rb is reachable for Rs = 0.
        f0lo,f0hi=pole(a[1],b[1],f[1],g[1]),pole(a[0],b[0],f[0],g[0])
        f3lo,f3hi=f0lo*factor(qlo),f0hi*factor(qhi)
        actual=[pole(*c)*factor(q(*c)) for c in product(a,b,f,g)]
        flo,fhi=p.target_hz*(1-ft),p.target_hz*(1+ft)
        params="r_k source_k rtol ctol"
        gbw=100*p.target_hz/1e6
        rows.append(option(f"Cf {cf:g} nF · Cg {cg:g} nF",[
            check(p,"q_low","Q 下界",qlo,"",p.q_min,params+" q_min",minimum=True),
            check(p,"q_high","Q 上界",qhi,"",p.q_max,params+" q_max"),
            check(p,"band_low","−3 dB 频率下界",f3lo,"Hz",flo,params+" target_hz freq_tol",minimum=True,
                  valid=f3lo>=flo or min(actual)<flo),
            check(p,"band_high","−3 dB 频率上界",f3hi,"Hz",fhi,params+" target_hz freq_tol",
                  valid=f3hi<=fhi or max(actual)>fhi),
            check(p,"gbw_guide","原厂示例 GBW 初筛值",gbw,"MHz",p.gbw_mhz,"target_hz gbw_mhz",
                  valid=gbw<=p.gbw_mhz),
            check(p,"slew","满幅正弦压摆率需求",2*math.pi*p.target_hz*p.peak_v/1e6,"V/µs",
                  p.sr_vus,"target_hz peak_v sr_vus")
        ], cf_nf=cf,cg_nf=cg,r_kohm=p.r_k, pole_hz=[f0lo,f0hi],q=[qlo,qhi],
           f3_envelope_hz=[f3lo,f3hi], f3_reachable_corners_hz=[min(actual),max(actual)],
           cost=abs(math.log(pole(p.r_k,p.r_k,cf,cg)/p.target_hz))+abs(.5*math.sqrt(cf/cg)-q0)))
    return order(rows)


SOLVERS={"tia-stage":tia, "hysteresis":hysteresis, "sk-lowpass":sk}


def windows(key, p, first, bound):
    d=first["details"]
    if key=="tia-stage":
        return [bound("标称反馈电阻","kΩ",*d["nominal_r_kohm"],"按最大单向光电流、误差和上端线性余量。"),
                bound("标称外加反馈电容","pF",*d["nominal_cf_pf"],
                      f"只适用于 Rf={d['rf_kohm']:g} kΩ。下限按简化稳定条件，含反馈寄生。",strict_lo=True)]
    if key=="hysteresis":
        return [bound("下降目标区间","V",p.fall_v-p.band_mv*.001,p.fall_v+p.band_mv*.001,"输入下降，翻转前输出低。"),
                bound("上升目标区间","V",p.rise_v-p.band_mv*.001,p.rise_v+p.band_mv*.001,"输入上升，翻转前输出高。")]
    return [bound("目标 −3 dB 频率","Hz",p.target_hz*(1-p.freq_tol/100),p.target_hz*(1+p.freq_tol/100),
                  "自然频率不必等于 −3 dB 点。包络越界而未找到实际越界点时须补证。")]
