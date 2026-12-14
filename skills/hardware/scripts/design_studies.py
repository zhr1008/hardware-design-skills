"""有量纲的工作态备选筛查。复用工程验算脚本，不推断项目输入、采购资格或实物结论。"""
from decimal import Decimal
from hashlib import sha256
from itertools import product
import json
import math
from types import SimpleNamespace

import engineering_checks as checks
import engineering_models as models
import engineering_validation as validation
import linked_studies


def study(title, theme, fields, sweep, values, formula, boundary, refusal):
    return dict(title=title, theme=theme, fields={k: {"name": n, "example": x} for k,n,x in fields},
                sweep=sweep, values=values, formula=formula, boundary=boundary, revisit=refusal)


# example 只供显式示例与工作台。真实设计缺字段直接返回缺口。
STUDIES = {
    "i2c": study("开漏上拉窗口", "open-drain", [
        ("vdd", "上拉电源上限 V",3.6), ("vol", "VOL 保证值 V",0.4), ("sink", "最弱灌电流 mA",3),
        ("rise","上升时间上限 ns",300), ("cap","总线电容上限 pF",200), ("tol","阻值偏差 %",1)],
        "cap",[50,100,150,200,250,300,350,400],
        "Rmin = (VDD − VOL) / IOL　 Rmax = tr / (0.8473 Cb)",
        "集中 RC、30%–70% 上升沿。合并板上和外部并联上拉，核每个从机的保证点与低电平功耗。",
        "无交集先分段、减容或降速。测最远从机的上升沿和最弱器件拉低电平。"),
    "acquire": study("SAR 采样建立", "conversion", [
        ("step","相邻通道阶跃 V",2.5), ("window","有效采集窗 µs",2), ("error","残差预算 µV",50),
        ("source","驱动与开关等效上限 Ω",51), ("cap","等效电容上限 pF",1038), ("tol","串阻偏差 %",1)],
        "window",[0.25,0.5,0.75,1,1.25,1.5,2,3,4],
        "|e| = ΔV exp[−tacq / ((Rs + Rmax) C)]",
        "线性单极点上界示例。抗混叠、采样回踢、通道记忆、基准动态与驱动稳定度仍须独立核验。",
        "先延长采集窗并交替满量程通道。若误差未按指数收敛，检查驱动稳定度、基准和钳位。"),
    "filter": study("抗混叠拓扑比较","filters",[
        ("pass_hz","通带考核点 Hz",1000), ("stop_hz","阻带考核点 Hz",25000), ("loss","通带最大衰减 dB",0.5),
        ("atten","阻带最小衰减 dB",30), ("r","两节标称 R Ω",4700),("c","接地电容 C1 nF",6.8),
        ("rtol","电阻偏差 %",1),("ctol","电容偏差 %",5)],
        "stop_hz",[8000,12000,16000,20000,25000,32000,40000,50000],
        "RC 与单位增益 Sallen–Key。分母 1 + s C1 (R1 + R2) + s² R1 R2 C1 C2",
        "C1 接地、C2 从两电阻中点接输出。低源阻、理想跟随器，独立顶点抽查两个频点，不保证全频段极值。",
        "若二阶才满足抽查，保留缓冲并复核有限带宽、驱动容性负载、偏压和采样窗。可再比较 MFB。"),
    "stub": study("RS-485 支线初筛","si",[
        ("edge","最快驱动上升沿 ns",10),("vf","电缆速度因子",0.66),("length","支线长度 m",0.25)],
        "edge",[3,5,8,10,15,20,30,50,80],
        "Lstub ≤ tr · VF · c / 10",
        "TI SLLA272D 的支线经验初筛。采用最快边沿和实际介质，不把波特率或本式当作总线合规证明。",
        "比较去掉支线前后远端差分波形，复核干线两端匹配、偏置、共模与 TVS 回流。"),
    "rail": study("电源瞬态预算","pdn",[
        ("budget","动态压降预算 mV",30), ("jump","负载阶跃 A",0.6), ("fmin","下限 Hz",1000),
        ("fmax","上限 Hz",10000000),("peak","已知采样最大值 mΩ",62)],
        "jump",[0.1,0.2,0.4,0.6,0.8,1,1.2,1.5],
        "|Ztarget| = ΔVdynamic / ΔI",
        "仅比较给定峰值。稳态、纹波和测量余量先扣除。离散样点无法排除窄带反谐振。",
        "先核激励和探测点。实测阻抗曲线配负载阶跃，定位 VRM 带宽、安装电感和反谐振。"),
    "copper": study("热态铜损与接触","power-path",[
        ("length","有效长度 mm",50), ("width","最窄等效宽度 mm",4), ("thickness","成品铜厚下限 µm",35),
        ("amps","路径电流 A",8), ("temp","铜温 °C",80), ("contact","接触与连接总电阻 mΩ",2),
        ("rho","20 °C 电阻率 nΩ·m",17.24), ("alpha","温度系数 /K",0.00393), ("budget","压降上限 mV",60)],
        "amps",[1,2,4,6,8,10,12,16],
        "R = ρ₂₀ [1 + α(T−20)] L / A　 P = I²R",
        "均匀直流路径，温度是输入。过孔、颈缩、电流拥挤、铜厚偏差另核，不从压降推断载流量。",
        "热稳态四线分段测压降，区分接触和铜损后再决定加宽、压接或并联。"),
    "thermal": study("封装测温与结温","thermal",[
        ("top","壳顶温度上界 °C",88),("psi","适用 ΨJT 上界 K/W",2.3),("watts","芯片耗散上界 W",4),
        ("limit","降额后结温限值 °C",105)],
        "watts",[1,2,3,4,5,6,8,10],
        "Tj ≈ Ttop + ΨJT · P",
        "仅适用于匹配板况、测温位置和稳态功耗。ΨJT 是表征参数，不能以 θJC 或任意 θJA 替代。",
        "用对应工况重测壳顶和芯片耗散。脉冲或重试需瞬态热阻和 SOA，不能仅看稳态。"),
    "fit": study("安装孔与定位台阶","mechanical",[
        ("hole","成品孔径 mm",4.4),("boss","定位台阶 mm",4),("htol","孔径双向偏差 mm",0.1),
        ("btol","台阶双向偏差 mm",0.05),("gap","最小直径间隙 mm",0.1)],
        "hole",[3.6,3.8,4,4.1,4.2,4.3,4.4,4.5],
        "Dmin = 孔径下限 − 台阶上限",
        "单圆孔直径预算，不等于多孔位置度、壳体避让和装配路径。螺纹公称尺寸不代表定位台阶。",
        "只改一处装配尺寸先回查板厂成品孔及定位公差，再读回 STEP 配合和公差链。"),
    "stencil": study("钢网开口与脱模","manufacturing",[
        ("length","开口长 mm",0.4),("width","开口宽 mm",0.2), ("foil","钢网厚度 mm",0.10),
        ("area","项目面积比下限",0.66),("aspect","项目宽厚比严格下限",1.5)],
        "foil",[0.06,0.08,0.09,0.10,0.11,0.12,0.15,0.18],
        "AR = LW / [2t(L + W)]　 宽厚比 = min(L,W) / t",
        "仅矩形直壁。演示阈值非统一标准，应用装配厂确认值。仅装配阶段核钢网及首件。",
        "相同锡膏与印刷参数对比开口或局部阶梯钢网。检查 SPI 转移率、桥连和回流后首件。"),
    "timing": study("同步采样时序预算","mcu",[
        ("available","发射至采样最短间隔 ns",25),("valid","发射至数据有效最大延迟 ns",12),
        ("flight","互连延迟上界 ns",3),("setup","接收建立时间 ns",4),("skew","不利偏斜与抖动 ns",2)],
        "available",[8,12,16,20,25,30,40,50],
        "建立裕量 = 可用间隔 − tCO,max − 传播 − tSU − 不利偏斜",
        "同一传输方向、确定边沿。另算最小延时保持时间。异步跨域、SPI 读返回路径与双向换向要另建时序。",
        "在接收引脚核时钟和数据，用降速、移相与串阻单变量对照，核固件模式与上电默认态。"),
    "measurement": study("测量保护带","bench",[
        ("value","测量读数 V",3.31),("u","扩展不确定度 V",0.03),("min","下限 V",3.2),
        ("max","上限 V",3.4),("confidence","覆盖概率 %",95)],
        "value",[3.15,3.2,3.22,3.25,3.31,3.36,3.39,3.4,3.45],
        "[x − U, x + U] 与限值窗口比较",
        "共用相同单位、测点、工况和不确定度定义。仅重叠时待证，不将保护带跨界自动判为器件失效。",
        "先消除接地环、带宽和探头负载误差。冻结量程和校准信息，用独立测法复核边缘值。"),
}


STUDIES.update(linked_studies.load())


def point(name, value, limit, unit, *, lower=False, state=None):
    margin = value - limit if lower else limit - value
    return {"choice":name, "value":float(value), "limit":float(limit), "direction":"min" if lower else "max",
            "unit":unit, "margin":float(margin), "screen":state or ("inside" if margin >= 0 else "outside")}


def model(fn, **kwargs):
    return fn({k:str(v) for k,v in kwargs.items()}, {})


def filter_options(p):
    if p.pass_hz >= p.stop_hz or max(p.rtol,p.ctol) >= 100:
        raise ValueError("检查频率次序和百分比")
    rows = []
    for ratio,label in [(0,"单级 RC"),(1,"二阶等值电容"),(2,"二阶 C2 = 2 C1")]:
        losses = []
        for a,b,d,e in product((-1,1),repeat=4):
            x,y = (p.r*(1+v*p.rtol/100) for v in (a,b))
            u,v = (p.c*1e-9*(1+z*p.ctol/100) for z in (d,e))
            def db(freq):
                w = math.tau*freq
                return 20*math.log10(math.hypot(1-w*w*x*y*u*v*ratio, w*(x+y if ratio else x)*u))
            losses.append((db(p.pass_hz),db(p.stop_hz)))
        # 两端增益起伏均计入通带误差。只评抽查点，非严格全区间 WCCA。
        ripple = max(abs(v[0]) for v in losses)
        stop = min(v[1] for v in losses)
        row = point(label, min(p.loss-ripple, stop-p.atten), 0, "dB", lower=True)
        row.update(pass_deviation_db=ripple, stop_db=stop)
        rows.append(row)
    return rows


def solve(key, p):
    if key in linked_studies.SOLVERS:
        return linked_studies.SOLVERS[key](p, filter_options)
    D = lambda x: Decimal(str(x))
    if key == "filter":
        return filter_options(p)
    if key == "i2c":
        rows = []
        # 普通阻值能满足时保留简洁的候选。若没有，再按公差收缩后的连续区间检索 E96。
        preferred=[220,330,470,680,820,1000,1100,1200,1300,1500,1600,1800,2000,2200,2400,2700,3000,
                   3300,3600,3900,4300,4700,5100,5600,6200,6800,7500,8200,9100,10000,12000,15000,22000,47000]
        for r in preferred:
            state, out = model(models.i2c,vdd_max_v=p.vdd,vol_max_v=p.vol,iol_min_a=D(p.sink)/1000,
                               rise_max_s=D(p.rise)/10**9,bus_cap_max_f=D(p.cap)/10**12,r_ohm=r,tolerance=D(p.tol)/100)
            low,high = map(float,out["window_ohm"])
            a,b = map(float,out["selected_ohm"])
            worst = min(1-low/a, 1-b/high)*100
            row = point(f"{r} Ω",worst,0,"%",lower=True,state="inside" if state=="pass" else "outside")
            row.update(window_ohm=[low,high], rise_ns=0.8473*b*p.cap/1000,
                       sink_ma=(p.vdd-p.vol)/a*1000)
            rows.append(row)
        if not any(row["screen"]=="inside" for row in rows):
            bound_lo=out["window_ohm"][0]/(1-models.quantity(str(p.tol))/100)
            bound_hi=out["window_ohm"][1]/(1+models.quantity(str(p.tol))/100)
            if bound_lo<=bound_hi:
                # IEC 常用精密标称系列。没有命中时输出连续可行域，不把非标值当成在售件。
                precision=(100,102,105,107,110,113,115,118,121,124,127,130,133,137,140,143,
                           147,150,154,158,162,165,169,174,178,182,187,191,196,200,205,210,
                           215,221,226,232,237,243,249,255,261,267,274,280,287,294,301,309,
                           316,324,332,340,348,357,365,374,383,392,402,412,422,432,442,453,
                           464,475,487,499,511,523,536,549,562,576,590,604,619,634,649,665,
                           681,698,715,732,750,768,787,806,825,845,866,887,909,931,953,976)
                decades=range(math.floor(math.log10(float(bound_lo)))-2,
                               math.floor(math.log10(float(bound_hi)))-1)
                for power in decades:
                    for base in precision:
                        val=Decimal(base).scaleb(power)
                        if bound_lo<=val<=bound_hi:
                            a,b=float(val)*(1-p.tol/100),float(val)*(1+p.tol/100)
                            worst=max(0,min(1-low/a,1-b/high)*100)
                            row=point(f"{float(val):.12g} Ω",worst,0,"%",lower=True)
                            row.update(window_ohm=[low,high],rise_ns=0.8473*b*p.cap/1000,
                                       sink_ma=(p.vdd-p.vol)/a*1000,series="E96")
                            rows.append(row)
                if not any(row["screen"]=="inside" for row in rows):
                    for row in rows:
                        row["continuous_window_ohm"]=[float(bound_lo),float(bound_hi)]
        return sorted(rows,key=lambda r:-r["margin"])[:5]
    if key == "acquire":
        if p.tol >= 100:
            raise ValueError("阻值偏差须小于 100%")
        rows = []
        for r in (22,47,100,150,220,330):
            v = checks.adc(SimpleNamespace(step_v=p.step, acquisition_s=p.window*1e-6,
                error_budget_v=p.error*1e-6,resistance_ohm=p.source+r*(1+p.tol/100),capacitance_f=p.cap*1e-12))
            row = point(f"{r} Ω",v["residual_v"]*1e6,p.error,"µV")
            row.update(tau_ns=v["tau_s"]*1e9)
            rows.append(row)
        return rows
    if key == "stub":
        v = validation.rs485_stub(SimpleNamespace(rise_ns=D(p.edge),velocity_factor=D(p.vf),length_m=D(p.length)))
        return [point("支线长度",D(p.length),v["maximum_length_m"],"m")]
    if key == "rail":
        v=checks.pdn(SimpleNamespace(delta_v=D(p.budget)/1000,delta_i_a=D(p.jump),
                                     fmin_hz=D(p.fmin),fmax_hz=D(p.fmax),sweep=None))
        return [point("阻抗采样峰值",D(p.peak),D(v["target_ohm"])*1000,"mΩ")]
    if key == "copper":
        _,v=model(models.copper,length_mm=p.length,width_mm=p.width,finished_copper_um=p.thickness,
                  current_a=p.amps,copper_temp_c=p.temp,rho20_ohm_m=D(p.rho)/10**9,alpha_per_k=p.alpha,
                  contact_ohm=D(p.contact)/1000,maximum_drop_v=D(p.budget)/1000)
        row=point("热态总压降",float(v["total_drop_v"]*1000),p.budget,"mV")
        row.update(copper_w=float(v["copper_loss_w"]),contact_w=float(v["contact_loss_w"]))
        return [row]
    if key == "thermal":
        v=validation.junction(SimpleNamespace(top_c=(D(p.top),)*2,psi_c_per_w=(D(p.psi),)*2,
                                               power_w=(D(p.watts),)*2,limit_c=D(p.limit)))
        return [point("结温估计",v["interval"][1],D(p.limit),"°C")]
    if key == "fit":
        state,v=model(models.mount_fit,hole_min_mm=D(p.hole)-D(p.htol),hole_max_mm=D(p.hole)+D(p.htol),
                      boss_min_mm=D(p.boss)-D(p.btol),boss_max_mm=D(p.boss)+D(p.btol),min_gap_mm=p.gap)
        return [point("直径间隙下界",float(v["diametral_gap_mm"][0]),p.gap,"mm",lower=True,
                      state={"pass":"inside","fail":"outside","indeterminate":"uncertain"}[state])]
    if key == "stencil":
        _,v=model(models.stencil,length_mm=p.length,width_mm=p.width,thickness_mm=p.foil,
                  minimum_area_ratio=p.area,minimum_aspect_exclusive=p.aspect)
        return [point("面积比",float(v["area_ratio"]),p.area,"",lower=True),
                point("宽厚比（严格大于）",float(v["aspect_ratio"]),p.aspect,"",lower=True,
                      state="inside" if v["aspect_ratio"]>D(p.aspect) else "outside")]
    if key == "timing":
        return [point("最坏延迟",sum(D(v) for v in [p.valid,p.flight,p.setup,p.skew]),D(p.available),"ns")]
    if key == "measurement":
        state,v=models.guardband(dict(value=str(p.value),expanded_uncertainty=str(p.u),minimum=str(p.min),
                                     maximum=str(p.max),unit="V",coverage_probability=D(p.confidence)/100),{})
        a,b=map(float,v["interval"])
        return [point("最近边界裕量",min(a-p.min,p.max-b),0,"V",lower=True,
                      state={"pass":"inside","fail":"outside","indeterminate":"uncertain"}[state])]
    raise ValueError("未知计算主题")


def run(key, values, *, example=False):
    if key not in STUDIES:
        raise ValueError("选择计算主题：" + ", ".join(STUDIES))
    spec = STUDIES[key]
    unknown = values.keys()-spec["fields"].keys()
    if unknown:
        raise ValueError("不支持的参数：" + ", ".join(sorted(unknown)))
    raw = {k:v["example"] for k,v in spec["fields"].items()} if example else {}
    raw.update(values)
    data = {}
    for k,x in raw.items():
        if isinstance(x,bool):
            raise ValueError("参数必须为有限数值")
        v = float(x)
        if not math.isfinite(v) or abs(v)>1e15 or (0<abs(v)<1e-15):
            raise ValueError("超出模型数值范围")
        signed = {"min","max","value","temp","top","limit","ambient","base_temp",
                  "gain_tx","gain_rx","tx","sensitivity","eirp"}
        if k not in signed and v<0:
            raise ValueError(f"{k} 不应为负")
        if k in ("temp","top","limit","base_temp","ambient") and v<=-273.15:
            raise ValueError("温度低于物理下界")
        if k in ("c","r","pass_hz","stop_hz","available","step","confidence") and not v:
            raise ValueError(f"{k} 需要正数")
        data[k] = v
    missing = {k:v["name"] for k,v in spec["fields"].items() if k not in data}
    result = {"model":key,"input_kind":"example" if example else "provided","inputs":data,
              "missing":missing,"boundary":spec["boundary"],"invalidate_if_outside":spec["revisit"],
              "formula":spec["formula"],"physical_validation":False}
    if missing:
        return {**result,"status":"needs_inputs","candidates":[]}
    rows = solve(key, SimpleNamespace(**data))
    if key == "stencil":
        inside = all(r["screen"]=="inside" for r in rows)
    else:
        inside = any(r["screen"]=="inside" for r in rows)
    status = "within_model" if inside else ("indeterminate" if any(r["screen"]=="uncertain" for r in rows)
                                           else "revisit_model_or_design")
    if rows[0].get("continuous_window_ohm"):
        status="seek_other_nominal"
        result["invalidate_if_outside"]="连续窗口有解。先核其他系列、并联等效值和采购证据，再决定是否改总线。"
    stamp=[key, data, rows, spec["formula"], example]
    if key in linked_studies.SOLVERS:
        result["windows"]=linked_studies.design_window(key,SimpleNamespace(**data),rows)
        stamp.extend([result["windows"],spec["boundary"]])
    body = json.dumps(stamp,sort_keys=True,allow_nan=False)
    return {**result,"status":status,"candidates":rows,
            "snapshot":sha256(body.encode()).hexdigest()}
