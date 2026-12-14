"""跨域验算。每个量保留工程单位、边界和上游输入，任一硬条件不能被其他指标抵消。"""
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import json
import math
from pathlib import Path
from types import SimpleNamespace

import engineering_checks as checks
import engineering_models as models
import circuit_methods


def load():
    file = Path(__file__).resolve().parents[1] / "assets" / "linked-studies.json"
    result = json.loads(file.read_text(encoding="utf-8"))
    if result["schema"] != "hardware-linked-studies-v1" or set(result["studies"]) != set(SOLVERS):
        raise ValueError("联算字段与计算程序不一致")
    return result["studies"]


def fingerprint(value):
    data = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return sha256(data.encode("utf-8")).hexdigest()


def signed_delta(value, limit):
    """只消除二进制浮点末位舍入误差。没有工程余量，严格开区间仍不含端点。"""
    diff=value-limit
    return 0.0 if abs(diff)<=32*math.ulp(max(abs(value),abs(limit))) else diff


def check(p, key, title, value, unit, limit, inputs, *, minimum=False, valid=True, strict=False):
    value, limit = float(value), float(limit)
    if not math.isfinite(value) or not math.isfinite(limit):
        raise ValueError("模型数值越界，请检查单位")
    margin = signed_delta(value,limit) if minimum else signed_delta(limit,value)
    within = margin>0 if strict else margin>=0
    state = ("inside" if within else "outside") if valid else "uncertain"
    required = sorted(set(inputs.split()))
    criteria = {"id":key, "name":title, "unit":unit, "limit":limit, "direction":"min" if minimum else "max",
                "strict":strict,"value":value,"margin":margin,"screen":state,"depends_on":required}
    criteria["signature"] = fingerprint([criteria,{k:getattr(p,k) for k in required}])
    return criteria


def option(label, metrics, **details):
    bad = [item["id"] for item in metrics if item["screen"]=="outside"]
    uncertain = [item["id"] for item in metrics if item["screen"]=="uncertain"]
    flags = len(bad) + len(uncertain)
    return {"choice":label, "value":flags,"unit":"项未满足或待证","limit":0,"direction":"max",
            "margin":-flags,"screen":"outside" if bad else "uncertain" if uncertain else "inside",
            "violations":bad,"unresolved":uncertain,"metrics":metrics,"details":details}


def positive(p, names):
    for name in names.split():
        if getattr(p,name) <= 0:
            raise ValueError(f"{name} 必须为正")


def ordered(p, *ranges):
    for low, high in ranges:
        if getattr(p,low)>getattr(p,high):
            raise ValueError(f"下界 {low} 高于上界 {high}")


def integer(value, label, maximum=1000000):
    if not value.is_integer() or not 1<=value<=maximum:
        raise ValueError(f"{label} 须为 1–{maximum} 的整数")


def adc_chain(p, filters):
    integer(p.bits,"转换位数",32)
    integer(p.channels,"通道数")
    positive(p,"span step lsb rate cap iso")
    if p.lsb>=2**p.bits or p.step>p.span:
        raise ValueError("建立预算或阶跃超出满量程")
    window = 1000/(p.channels*p.rate)-p.dead
    budget = p.span*p.lsb/(2**int(p.bits))*1e6
    r_total = p.source + p.iso*(1+p.rtol/100)
    # 连续工作的每路前滤波与切换后的本地电荷桶分开。末级电容只有上界，
    # 因而通带损耗取最大，阻带不计由它带来的额外好处。
    phase = "channels rate dead"
    steer = "r c ctol rtol"
    acq = "bits span lsb step source iso rtol cap " + phase
    local_drop = 10*math.log10(1+(math.tau*p.pass_hz*r_total*p.cap*1e-12)**2)
    residual = p.step*1e6
    if window>0:
        result=checks.adc(SimpleNamespace(step_v=p.step,acquisition_s=window*1e-6,error_budget_v=budget*1e-6,
                                          resistance_ohm=r_total,capacitance_f=p.cap*1e-12))
        residual=result["residual_v"]*1e6
    rows=[]
    for i,candidate in enumerate(filters(p)):
        metrics=[
            check(p,"nyquist","每路奈奎斯特频率",p.rate*500,"Hz",p.pass_hz,
                  "rate pass_hz",minimum=True,strict=True),
            check(p,"window","有效采集窗",window,"µs",0,phase,minimum=True,strict=True),
            check(p,"passband","通带误差上界",candidate["pass_deviation_db"]+local_drop,
                  "dB",p.loss,steer+" pass_hz source iso cap loss"),
            check(p,"stopband","前置级阻带衰减",candidate["stop_db"],"dB",p.atten,
                  steer+" stop_hz atten",minimum=True),
            check(p,"settling","采样残差",residual,"µV",budget,acq,valid=window>0),
        ]
        label = "单级 RC 加缓冲" if i==0 else candidate["choice"]
        rows.append(option(label,metrics,topology=("buffered_rc","sk_equal","sk_ratio2")[i],
                           window_us=window, settling_budget_uv=budget,series_max_ohm=r_total,local_drop_db=local_drop))
    return rows


def pullup(p, *, resistance=None, tolerance=None, tcr=None):
    positive(p,"vdd sink rise ohm cap")
    if p.vol>=p.vdd or p.leak>=p.sink*1000 or p.external_tol>=100:
        raise ValueError("电平、并联偏差或灌电流预算无效")
    if not p.parallel and p.external_tol:
        raise ValueError("无并联上拉时额外支路偏差应为零")
    R=lambda v: Fraction(str(v))
    ohm=R(p.ohm if resistance is None else resistance)
    tol=R(p.tol if tolerance is None else tolerance)/100
    drift=R(p.ppm if tcr is None else tcr)*R(p.delta)/1000000
    if not (ohm>0 and 0<=tol<1 and 0<=drift<1):
        raise ValueError("阻值或综合温区条件无效")
    rmin=ohm*(1-tol)*(1-drift)
    rmax=ohm*(1+tol)*(1+drift)
    if p.parallel:
        extlo=R(p.parallel)*(1-R(p.external_tol)/100)
        exthi=R(p.parallel)*(1+R(p.external_tol)/100)
        rmin=1/(1/rmin+1/extlo)
        rmax=1/(1/rmax+1/exthi)
    # 共用原有 I²C 判据，偏差已分到上下界。
    cap=R(p.cap)+R(p.probe)
    lower=(R(p.vdd)-R(p.vol))/(R(p.sink)/1000-R(p.leak)/1000000)
    upper=R(p.rise)*1000/(Fraction(8473,10000)*cap)
    rise=rmax*cap*Fraction(8473,10000)/1000
    sink=(R(p.vdd)-R(p.vol))/rmin*1000+R(p.leak)/1000
    fields="ohm tol ppm delta parallel external_tol"
    sections=[
        check(p,"low","最坏灌电流",sink,"mA",p.sink,fields+" vdd vol leak"),
        check(p,"rise","最坏上升沿",rise,"ns",p.rise,fields+" rise cap probe")
    ]
    return option(f"{float(ohm):.12g} Ω", sections,
                  actual_ohm=[float(rmin),float(rmax)], allowable_ohm=[float(lower),float(upper)],
                  maximum_cap_pf=float(R(p.rise)*1000/(rmax*Fraction(8473,10000))),
                  tolerance_pct=float(tol*100),drift_pct=float(drift*100))


def bus_corners(p, _):
    return [pullup(p)]


def spi_link(p, _):
    positive(p,"mhz duty_min frames")
    integer(p.bits_frame,"每帧时钟数")
    ordered(p,("clk_min","clk_max"),("co_min","co_max"),("ret_min","ret_max"),("duty_min","duty_max"))
    if p.duty_max>=100:
        raise ValueError("发射到采样的比例上界须小于 100%")
    latest=p.clk_max+p.co_max+p.ret_max
    earliest=p.clk_min+p.co_min+p.ret_min
    options=[]
    for divisor in [1,2,4]:
        clock=p.mhz/divisor
        period=1000/clock
        setup=period*p.duty_min/100-latest-p.setup-p.skew
        hold=period*(1-p.duty_max/100)+earliest-p.hold-p.skew
        throughput=1000/(p.bits_frame/clock+p.gap)
        options.append(option(f"原时钟 ÷ {divisor}",[
            check(p,"setup","建立余量",setup,"ns",0,"mhz duty_min clk_max co_max ret_max setup skew",minimum=True),
            check(p,"hold","保持余量",hold,"ns",0,"mhz duty_max clk_min co_min ret_min hold skew",minimum=True),
            check(p,"throughput","有效帧率",throughput,"kframe/s",p.frames,"bits_frame mhz gap frames",minimum=True)
        ],clock_mhz=clock,round_trip_max_ns=latest))
    return options


def rail_thermal(p, _):
    positive(p,"vin_min vin_max vout board_rth alt_rth dropout amps")
    ordered(p,("vin_min","vin_max"))
    if p.vout_tol>=100 or p.vout>=p.vin_max:
        raise ValueError("仅支持正压降 LDO，复核输入和输出范围")
    vin_device=p.vin_min-(p.amps+p.iq/1000)*p.path/1000
    v_high=p.vout*(1+p.vout_tol/100)
    v_low=p.vout*(1-p.vout_tol/100)
    heat=(p.vin_max-v_low)*p.amps+p.vin_max*p.iq/1000
    voltage="vin_min vout vout_tol amps iq path dropout"
    thermal="vin_max vout vout_tol amps iq ambient limit"
    choices=[]
    for key,label in (("board_rth","现有散热路径"),("alt_rth","备选散热路径")):
        rth=getattr(p,key)
        choices.append(option(label,[
            check(p,"headroom","稳压器可用压差",vin_device-v_high,"V",p.dropout,voltage,minimum=True),
            check(p,"junction","结温估计",p.ambient+rth*heat,"°C",p.limit,thermal+" "+key),
        ],pin_min_v=vin_device,power_max_w=heat,required_rth_max=(p.limit-p.ambient)/heat))
    return choices


def buck_stage(p, _):
    positive(p,"vin_min vin_max vout amps freq freq_max ind cap imax isat loss ripple ton toff")
    ordered(p,("vin_min","vin_max"),("freq","freq_max"),("light","amps"))
    if p.vout>=p.vin_min:
        raise ValueError("Buck 连续降压模型要求输出低于最低输入")
    delta=p.vout*(1-p.vout/p.vin_max)/(p.ind*p.freq)*1000
    peak=p.amps+delta/2
    valley=p.light-delta/2
    is_ccm=p.amps>delta/2
    ripple=delta*(p.esr+1e6/(8*p.freq*p.cap))
    loss=(p.amps**2+delta**2/12)*p.dcr/1000
    t_on=p.vout/p.vin_max*1e6/p.freq_max
    t_off=(1-p.vout/p.vin_min)*1e6/p.freq_max
    field="vin_max vout ind freq"
    return [option("连续降压级",[
        check(p,"ccm","轻载电流谷值",valley,"A",0,field+" light",minimum=True,strict=True),
        check(p,"current_limit","电感峰值对限流",peak,"A",p.imax,field+" amps imax",valid=is_ccm),
        check(p,"saturation","电感峰值对饱和",peak,"A",p.isat,field+" amps isat",valid=is_ccm),
        check(p,"ripple","稳态纹波预算",ripple,"mVpp",p.ripple,field+" amps cap esr ripple",valid=is_ccm),
        check(p,"copper","电感绕组铜损",loss,"W",p.loss,field+" amps dcr loss",valid=is_ccm),
        check(p,"on","最短导通时间",t_on,"ns",p.ton,"vin_max vout freq_max ton",minimum=True),
        check(p,"off","最短关断时间",t_off,"ns",p.toff,"vin_min vout freq_max toff",minimum=True)
    ],delta_a=delta,peak_a=peak,load_min_for_ccm_a=delta/2,
                  model_note="轻载低于 CCM 边界须换模式重算，不能推断芯片损坏。")]


def pad_stack(p, _):
    ordered(p,("gap_min","gap_max"),("strain_min","strain_max"))
    positive(p,"area conduct gap_min thickness")
    if p.strain_min<=0 or p.strain_max>=100 or p.thickness<=p.tol:
        raise ValueError("导热垫厚度下界和压缩后厚度均须为正")
    strain_lo=100*(1-p.gap_max/(p.thickness-p.tol))
    strain_hi=100*(1-p.gap_min/(p.thickness+p.tol))
    contact = signed_delta(strain_lo,p.strain_min)>=0 and signed_delta(strain_hi,p.strain_max)<=0
    path=p.gap_max*1000/(p.conduct*p.area)
    temp=p.base_temp+p.watts*(path+p.other_rth)
    mech="thickness tol gap_max gap_min strain_min strain_max"
    return [option("单垫片热路",[
        check(p,"contact","压缩下界",strain_lo,"%",p.strain_min,"gap_max thickness tol strain_min",minimum=True),
        check(p,"pressure","压缩上界",strain_hi,"%",p.strain_max,"gap_min thickness tol strain_max"),
        check(p,"temperature","条件结温估计",temp,"°C",p.limit,
              mech+" area conduct watts other_rth base_temp limit",valid=contact)
    ],pad_rth_if_contact=path,contact_within_range=contact,
                  nominal_thickness_window_mm=[p.gap_max/(1-p.strain_min/100)+p.tol,
                                               p.gap_min/(1-p.strain_max/100)-p.tol])]


def harness(p, _):
    positive(p,"vin need amps length area rho terminal wire heat")
    integer(p.contacts,"回路接触界面")
    # 以等效铜截面复用铜损模型。每股为矩形等效截面，不由截面推导允许载流量。
    _,path=models.copper(dict(length_mm=str(2*p.length*1000),width_mm=str(p.area),
                              finished_copper_um="1000",current_a=str(p.amps),copper_temp_c=str(p.temp),
                              rho20_ohm_m=str(Decimal(str(p.rho))*Decimal("1e-9")),alpha_per_k=str(p.alpha),
                              contact_ohm=str(p.contacts*p.contact/1000),maximum_drop_v=str(p.vin)),{})
    return [option("去回线及接点",[
        check(p,"at_load","末端电压",p.vin-float(path["total_drop_v"]),"V",p.need,
              "vin need amps length area rho alpha temp contacts contact",minimum=True),
        check(p,"wire","导体电流",p.amps,"A",p.wire,"amps wire"),
        check(p,"terminal","满配端子电流",p.amps,"A",p.terminal,"amps terminal"),
        check(p,"contact","单个接触界面损耗",p.amps**2*p.contact/1000,"W",p.heat,"amps contact heat")
    ],wire_w=float(path["copper_loss_w"]),contacts_w=float(path["contact_loss_w"]),
                  loop_ohm=float(path["total_drop_v"])/p.amps)]


def rf_link(p, _):
    positive(p,"frequency distance")
    arg=4*math.pi*p.distance*p.frequency*1e6/299792458
    if arg<=1:
        raise ValueError("实际距离不能用该自由空间远场近似")
    loss=20*math.log10(arg)
    eirp=p.tx+p.gain_tx-p.loss_tx
    rx=eirp+p.gain_rx-p.loss_rx-loss-p.allowance
    return [option("视距筛查",[
        check(p,"link_margin","接收余量",rx-p.sensitivity,"dB",p.reserve,
              "tx gain_tx loss_tx gain_rx loss_rx distance frequency allowance sensitivity reserve",minimum=True),
        check(p,"eirp","等效全向辐射功率",eirp,"dBm",p.eirp,"tx gain_tx loss_tx eirp")
    ],free_space_db=loss,receiver_dbm=rx)]


def design_window(key,p,rows):
    """反算可以调整的区间。只解所列物理约束，其他维度仍逐项验算。"""
    def bound(title,unit,lo,hi,note,*,strict_lo=False,strict_hi=False,impossible=False):
        if any(x is not None and not math.isfinite(x) for x in (lo,hi)):
            raise ValueError("反算结果非有限值，核单位及范围")
        comparison=signed_delta(hi,lo) if hi is not None else None
        empty=impossible or (hi is not None and (comparison<0 or comparison==0 and (strict_lo or strict_hi)))
        return {"name":title,"unit":unit,"lower":lo,"upper":hi,"strict_lower":strict_lo,
                "strict_upper":strict_hi,"empty":empty,"condition":note}
    details=rows[0]["details"]
    if key in circuit_methods.SOLVERS:
        return circuit_methods.windows(key, p, rows[0], bound)
    if key=="bus-corners":
        # 实际总上拉窗口反解单支路标称值，低、高角分别使用外部支路下、上限。
        low,high=details["allowable_ohm"]
        drift=details["drift_pct"]/100
        rl=(1-p.tol/100)*(1-drift)
        rh=(1+p.tol/100)*(1+drift)
        lo=low/rl
        hi=high/rh
        impossible=False
        if p.parallel:
            weak=p.parallel*(1+p.external_tol/100)
            strong=p.parallel*(1-p.external_tol/100)
            impossible=strong<=low
            if not impossible:
                lo=(low*strong/(strong-low))/rl
            hi=None if weak<=high else high*weak/(weak-high)/rh
        return [bound("板上上拉标称值","Ω",lo,hi,
                      "外部上拉本身已太强，先拆除或增大外部阻值。" if impossible else
                      "已计温漂、公差、并联支路和附加电容。连续区间需再落到真实料号。",
                      impossible=impossible),
                bound("板线电容上限","pF",0,details["maximum_cap_pf"]-p.probe,
                      "固定现有标称阻值，已扣除探头。只约束上升时间。",strict_lo=True)]
    if key=="adc-chain":
        settling_s=details["series_max_ohm"]*p.cap*1e-12*max(0,math.log(p.step*1e6/details["settling_budget_uv"]))
        cost=p.dead+settling_s*1e6
        return [bound("每路采样速率","kS/s",2*p.pass_hz/1000,1000/(p.channels*cost) if cost>0 else None,
                      "按基带连续前滤波。只约束采集残差和奈奎斯特下限，另核混叠、吞吐和滤波。",
                      strict_lo=True,strict_hi=not settling_s)]
    if key=="spi-link":
        setup_ns=(details["round_trip_max_ns"]+p.setup+p.skew)*100/p.duty_min
        hold_ns=(p.hold+p.skew-p.clk_min-p.co_min-p.ret_min)*100/(100-p.duty_max)
        min_period=max(setup_ns,hold_ns,0)
        active=1000/p.frames-p.gap
        return [bound("可用时钟频率","MHz",p.bits_frame/active if active>0 else 0,
                      1000/min_period if min_period else None,
                      "帧间空闲已用尽周期。" if active<=0 else "建立、保持、吞吐取交集，再核首位及芯片分频能力。",
                      impossible=active<=0)]
    if key=="rail-thermal":
        required=p.vout*(1+p.vout_tol/100)+p.dropout+(p.amps+p.iq/1000)*p.path/1000
        return [bound("源端最低电压","V",required,p.vin_max,"同时保留已有高输入热角。"),
                bound("有效热阻","K/W",0,details["required_rth_max"],"最坏功耗与局部环境温度不变。",strict_lo=True)]
    if key=="buck-stage":
        delta=min(2*(min(p.imax,p.isat)-p.amps),2*p.light,p.ripple/(p.esr+1e6/(8*p.freq*p.cap)))
        if p.dcr:
            delta=min(delta,math.sqrt(max(0,12*(p.loss*1000/p.dcr-p.amps**2))))
        limit=p.vout*(1-p.vout/p.vin_max)*1000/(p.freq*delta) if delta>0 else 0
        return [bound("热态有效电感","µH",limit,None,
                      "在频率、DCR、ESR 和有效电容不变时，受纹波、CCM、峰流和铜损约束。换料须联动重算。",
                      strict_lo=delta==2*p.light,impossible=delta<=0),
                bound("开关频率上限","kHz",p.freq,min(p.vout/p.vin_max*1e6/p.ton,
                      (1-p.vout/p.vin_min)*1e6/p.toff),"只核最短导通、关断与给定最低频率。")]
    if key=="pad-stack":
        return [bound("垫片标称厚度","mm",*details["nominal_thickness_window_mm"],
                      "按装配极差和压缩要求取交集，不代替接触压力及板弯验收。")]
    if key=="harness":
        drop=(p.vin-p.need)/p.amps-p.contacts*p.contact/1000
        max_length=drop*p.area/(2*p.rho*1e-3*(1+p.alpha*(p.temp-20)))
        return [bound("允许单程线长","m",0,max_length,"按往返导体与老化接点反算，载流和单接点温升另核。",strict_lo=True)]
    if key=="rf-link":
        need=p.sensitivity+p.reserve+details["free_space_db"]+p.allowance-p.gain_rx+p.loss_rx
        return [bound("所需 EIRP","dBm",need,p.eirp,
                      "在当前距离与接收端预算下，和项目上限取交集。空集应改布置、天线或链路目标。")]
    raise ValueError("未知联算对象")


SOLVERS={**circuit_methods.SOLVERS, "adc-chain":adc_chain, "spi-link":spi_link, "bus-corners":bus_corners, "rail-thermal":rail_thermal,
         "buck-stage":buck_stage, "pad-stack":pad_stack, "harness":harness, "rf-link":rf_link}
