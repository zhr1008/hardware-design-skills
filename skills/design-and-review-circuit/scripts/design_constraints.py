"""搜索工作态参数。不从典型值补额定值，不把简化模型当成整板签核。"""
from itertools import product
import math
from design_graph import number, name, check_fields, clean


def positive(block, *names):
    return [number(block[k],k,positive=True) for k in names]


def tolerance(block, field):
    v=number(block[field],field,nonnegative=True)
    if v>=1:
        raise ValueError(field+" 是双向偏差比例，必须小于 1")
    return v


def candidates(block, key):
    series=block[key]
    if not isinstance(series,list) or not 1<=len(series)<=64:
        raise ValueError(key+" 需要 1 到 64 个可选数值")
    return list(dict.fromkeys(number(v,key,positive=True) for v in series))


def assert_order(*values):
    if any(a>=b for a,b in zip(values,values[1:])):
        raise ValueError("需要依次增大的物理边界")


def metric(label, value, unit, low=None, high=None, *, estimate=False):
    value=number(value,label)
    valid=(low is None or value>=low) and (high is None or value<=high)
    return {"name":label,"value":value,"unit":unit,"lower":low,"upper":high,
            "outcome":"inside" if valid else "recheck" if estimate else "outside",
            "basis":"screening_estimate" if estimate else "specified_bound"}


def option(block, topology, settings, checks, cost, experiment):
    violations=[x["name"] for x in checks if x["outcome"]=="outside"]
    gaps=[x["name"] for x in checks if x["outcome"]=="recheck"]
    margin=[]
    for x in checks:
        if x["lower"] is not None:
            margin.append((x["value"]-x["lower"])/max(abs(x["lower"]),1e-12))
        if x["upper"] is not None:
            margin.append((x["upper"]-x["value"])/max(abs(x["upper"]),1e-12))
    return {"block":block["id"],"function":block["function"],"topology":topology,
            "settings":settings,"checks":checks,"hard_conflicts":violations,
            "confirm":gaps,"parts":cost,"worst_relative_margin":min(margin),
            "next_experiment":experiment}


def pwm_voltage(b):
    """矩形脉冲经 RC 或双通道缓冲。直流、载波和建立取不同极差。"""
    v,f,load,error,ripple,deadline,band=positive(
        b,"logic_v","frequency_hz","load_ohm","dc_error_v","ripple_vpp","settle_s","settle_band_v")
    duties=candidates(b,"duties")
    if max(duties)>=1 or min(duties)<=0 or len(duties)<2:
        raise ValueError("PWM 必须给出至少两个开区间 (0,1) 内的占空比")
    rt=tolerance(b,"r_tol")
    ct=tolerance(b,"c_tol")
    source=number(b["source_ohm"],"源阻",nonnegative=True)
    v_os=number(b.get("offset_v",0),"运放失调",nonnegative=True)
    if b.get("driver"):
        positive(b,"supply_v")
        if "offset_v" not in b or b["supply_v"]<=v:
            raise ValueError("缓冲方案要核实每级失调上限及轨内摆幅")
    for r,c in product(candidates(b,"resistors"),candidates(b,"capacitors")):
        rlo,rhi=r*(1-rt),r*(1+rt)
        cmin,cmax=c*(1-ct),c*(1+ct)
        for topology,stages in [("one_rc",1),("two_rc",2),("dual_buffer",2)]:
            buffered=topology=="dual_buffer"
            if buffered and not b.get("driver"):
                continue
            response=1 if buffered else load/(load+stages*rhi+source)
            dc=v*max(duties)*(1-response)+(2*v_os if buffered else 0)
            # 双级对所有谐波的三角不等式上界，sum(1/n³)<1.203。
            # 两个相等的串联无缓冲 RC 暂不借用运放隔离的传函。
            if stages==1:
                tau=(rlo*load/(rlo+load))*cmin
                swing=v*math.tanh(1/(4*f*tau))
                remaining=v*math.exp(-deadline/((rhi+source)*cmax))
            else:
                omega=math.tau*f*rlo*cmin
                swing=(4*v/math.pi)*1.203/max(omega**2,1e-24)
                tau=(rhi+source)*cmax
                if buffered:
                    ratio=deadline/tau
                    remaining=v*(1+ratio)*math.exp(-ratio)
                else:
                    remaining=v*1.171*math.exp(-deadline/(2.619*tau))
                    # 静态不利加载、有限输出阻抗及实际容差交给网表复查。
            bound=remaining+dc+swing
            checks=[
                metric("直流幅值误差",dc,"V",high=error,estimate=True),
                metric("稳态峰峰纹波",swing,"Vpp",high=ripple,estimate=True),
                metric("截止时间后的偏差预算",bound,"V",high=band,estimate=True),
                metric("驱动器峰值电流上界",v/rlo,"A",high=positive(b,"drive_a")[0],estimate=True)]
            yield option(b,topology,{"r":r,"c":c},checks,6 if buffered else stages*2,
                         "先测 50% 纹波，再比较低高占空的平均值。单独改变负载和源阻，检查饱和与恢复。")


def current_voltage(b):
    lo,hi,surge,target,err,ceiling,load,f,atten,t,ratio=positive(
        b,"current_min_a","current_max_a","overrange_a","full_scale_v","full_scale_tol",
        "ceiling_v","load_ohm","reject_hz","attenuation_db","settle_s","settle_fraction")
    assert_order(lo,hi)
    if surge<hi or max(err,ratio)>=1:
        raise ValueError("最大电流、量程和建立误差范围无效")
    rt=tolerance(b,"r_tol")
    ct=tolerance(b,"c_tol")
    derate=positive(b,"max_utilization")[0]
    if derate>1:
        raise ValueError("降额后允许利用率不能超过 1")
    for n,r,rs,c in product([1,2],candidates(b,"shunts"),candidates(b,"resistors"),candidates(b,"capacitors")):
        low=r*(1-rt)/n
        high=r*(1+rt)/n
        small=low*load/(load+low+rs*(1+rt))
        large=high*load/(load+high+rs*(1-rt))
        tau_min=1/(1/(low+rs*(1-rt))+1/load)*c*(1-ct)
        tau_max=1/(1/(high+rs*(1+rt))+1/load)*c*(1+ct)
        gain_min=10*math.log10(1+(math.tau*f*tau_min)**2)
        checks=[
            metric("满量程最低值",hi*small,"V",low=target*(1-err)),
            metric("满量程最高值",hi*large,"V",high=target*(1+err)),
            metric("过量程最高电压",surge*large,"V",high=ceiling),
            metric("一阶抑制",gain_min,"dB",low=atten),
            metric("阶跃建立",tau_max*math.log(1/ratio),"s",high=t)]
        worst_power=(surge*high)**2/(r*(1-rt))
        settings={"shunt":r,"count":n,"r":rs,"c":c,"min_w":worst_power/derate,
                  "nominal_ohm":r/n*load/(load+r/n+rs)}
        yield option(b,"single_shunt" if n==1 else "parallel_shunt",settings,checks,2+n,
                     "用四线法核分流压降，先测满量程和过量程，再接真实采样负载。并联时分开检查热漂移与走线均流。")


def logic_driver(b):
    low,high,imax,vlo,vhi,vlim,vol,voh,drive,cin,delay,edge=positive(
        b,"vin_low_max","vin_high_min","external_current_a","load_low_max","load_high_min","absolute_max_v",
        "vol_max","voh_min","sink_a","load_f","delay_s","edge_s")
    assert_order(low,high)
    assert_order(vlo,vhi,vlim)
    smin,smax,vfall,vrise=positive(b,"supply_min_v","supply_max_v","vt_fall_min","vt_rise_max")
    assert_order(smin,smax)
    assert_order(vfall,vrise)
    rt=tolerance(b,"r_tol")
    leakage=number(b["reset_leak_a"],"复位漏电上界",nonnegative=True)
    for series,bias in product(candidates(b,"series"),candidates(b,"bias")):
        rmax=series*(1+rt)
        checks=[
            metric("有效频率",number(b["frequency_hz"],"时钟",positive=True),"Hz",
                   low=b.get("min_frequency_hz"),high=b.get("max_frequency_hz")),
            metric("输入低阈值",low,"V",high=vfall),
            metric("输入高阈值",high,"V",low=vrise),
            metric("控制复位默认态",leakage*bias*(1+rt),"V",high=vfall),
            metric("上游引脚负担",number(b.get("control_high_max_v",smax),"上游最高输出",positive=True)/(bias*(1-rt)),
                   "A",high=positive(b,"control_max_a")[0]),
            metric("接收端低电平",vol+imax*rmax,"V",high=vlo),
            metric("接收端高电平",voh,"V",low=vhi),
            metric("电源高端",smax,"V",high=vlim),
            metric("下拉能力",imax,"A",high=drive),
            metric("传播与沿估计",delay+4.61*(rmax+vol/drive)*cin,"s",high=edge,estimate=True)]
        yield option(b,"inverting_push_pull",{"series":series,"bias":bias},checks,4,
                     "复位时检查输出默认电平。输入反相编码，在接收端看低平台和负载改变后的边沿，掉电回灌另测。")


def biased_input(b):
    vmin,vmax,current,cap,time,threshold=positive(
        b,"supply_min_v","supply_max_v","sink_a","cap_f","rise_s","vih")
    assert_order(vmin,vmax)
    leak=number(b["leak_a"],"输入漏电",nonnegative=True)
    rt=tolerance(b,"r_tol")
    for r in candidates(b,"resistors"):
        rmax=r*(1+rt)
        checks=[
            metric("上拉电流",vmax/(r*(1-rt)),"A",high=current),
            metric("高电平",vmin-rmax*leak,"V",low=threshold),
            metric("达到七成电平的静态余量",.3*vmin-rmax*leak,"V",low=1e-12)]
        if .3*vmin>rmax*leak:
            checks.append(metric("30%–70% 恢复时间",math.log((.7*vmin-rmax*leak)/(.3*vmin-rmax*leak))*rmax*cap,
                                 "s",high=time,estimate=True))
        yield option(b,"bias_pullup",{"r":r},checks,1,
                     "输出低电平看最坏灌流，释放后测含探头和线缆的上升沿，按真实脉冲数换算。")


def scale(b):
    vin,peak,target,err,ceiling,load,bias=positive(
        b,"input_v","input_max_v","target_v","accuracy","ceiling_v","load_ohm","max_bias_a")
    if vin>peak or err>=1 or target>=vin:
        raise ValueError("衰减范围、电压或精度定义错误")
    tolerance_r=tolerance(b,"r_tol")
    for top,bottom in product(candidates(b,"resistors"),repeat=2):
        low=1/(1+top*(1+tolerance_r)*(1/(bottom*(1-tolerance_r))+1/load))
        high=1/(1+top*(1-tolerance_r)*(1/(bottom*(1+tolerance_r))+1/load))
        checks=[metric("最低输出",vin*low,"V",low=target*(1-err)),
                metric("最高输出",vin*high,"V",high=target*(1+err)),
                metric("过压输入",peak*high,"V",high=ceiling),
                metric("静态电流",peak*(1-low)/(top*(1-tolerance_r)),"A",high=bias)]
        yield option(b,"loaded_divider",{"top":top,"bottom":bottom},checks,2,
                     "最小负载及掉电状态核接收端电流，回查钳位、漏电和输入阻抗。")


def gain(b):
    target,accuracy,peak,supply,headroom=positive(
        b,"gain","accuracy","input_max_v","supply_v","headroom_v")
    if target<=1 or accuracy>=1:
        raise ValueError("同相级增益应大于 1，精度是比例")
    rt=tolerance(b,"r_tol")
    for fb,rg in product(candidates(b,"resistors"),repeat=2):
        minimum=1+fb*(1-rt)/(rg*(1+rt))
        maximum=1+fb*(1+rt)/(rg*(1-rt))
        checks=[metric("增益下界",minimum,"V/V",low=target*(1-accuracy)),
                metric("增益上界",maximum,"V/V",high=target*(1+accuracy)),
                metric("输出最高要求",peak*maximum,"V",high=supply-headroom)]
        yield option(b,"noninverting",{"fb":fb,"rg":rg},checks,4,
                     "验证负载阶跃、输出余量、噪声增益、输入共模和稳定度。")


def lowpass(b):
    fpass,fstop,loss,atten=positive(b,"pass_hz","stop_hz","loss_db","attenuation_db")
    assert_order(fpass,fstop)
    rt=tolerance(b,"r_tol")
    ct=tolerance(b,"c_tol")
    for r,c in product(candidates(b,"resistors"),candidates(b,"capacitors")):
        loss_max=10*math.log10(1+(math.tau*fpass*r*c*(1+rt)*(1+ct))**2)
        rejection_min=10*math.log10(1+(math.tau*fstop*r*c*(1-rt)*(1-ct))**2)
        yield option(b,"one_rc",{"r":r,"c":c},[
            metric("通带衰减",loss_max,"dB",high=loss,estimate=True),
            metric("阻带衰减",rejection_min,"dB",low=atten,estimate=True)],2,
            "按实际源阻和接收端负载复算，负载改变传函时用全网表响应推翻未加载筛查。")


def indicator(b):
    vmin,vmax,vfmin,vfmax,low,high=positive(
        b,"supply_min_v","supply_max_v","vf_min","vf_max","current_min_a","current_max_a")
    rt=tolerance(b,"r_tol")
    assert_order(low,high)
    if vmin>vmax or vfmin>vfmax:
        raise ValueError("供电或正向压降范围颠倒")
    for r in candidates(b,"resistors"):
        maximum=(vmax-vfmin)/(r*(1-rt))
        minimum=(vmin-vfmax)/(r*(1+rt))
        yield option(b,"indicator_series",{"r":r,"min_w":maximum**2*r*(1-rt)},[
            metric("最大灯电流",maximum,"A",high=high),
            metric("最低灯电流",minimum,"A",low=low)],2,
            "按实物亮度等级与温度测正向压降，驱动端输出压降须保留。")


def response_mask(b):
    import response_search
    return response_search.evaluate(b,option,metric)


GENERATORS={"response_mask":response_mask,"pwm_voltage":pwm_voltage,"current_voltage":current_voltage,"logic_driver":logic_driver,
            "biased_input":biased_input,"attenuate":scale,"gain":gain,"lowpass":lowpass,"indicator":indicator}


def explore(block, cap=8):
    name(block["id"],"功能块编号")
    if block.get("function") not in GENERATORS:
        raise ValueError("未知功能，请用 parts + tests 表达实际电路。可选 "+", ".join(GENERATORS))
    options=list(GENERATORS[block["function"]](block))
    if not options:
        raise ValueError("参数空间为空")
    def rank(item):
        return (len(item["hard_conflicts"]),len(item["confirm"]),item["parts"],-item["worst_relative_margin"])
    ranked=sorted(options,key=rank)
    # 对照最简单的一个真实候选。每个结构先保留一个代表，避免被同一拓扑的阻容组合挤掉。
    baseline=min(options,key=lambda v:(v["parts"],rank(v)))
    if block["function"]=="response_mask" and block["max_parts"]>=2:
        baseline=min((row for row in options if row["parts"]>=2),key=lambda v:(v["parts"],rank(v)))
    best={}
    for item in ranked:
        best.setdefault(item["topology"],item)
    reduced=[baseline]+[x for x in best.values() if x is not baseline]
    short=(reduced+[x for x in ranked if x not in reduced])[:cap]
    summary={"id":block["id"],"function":block["function"],"examined":len(options),
             "structures":len(best),"within_screen":sum(not x["hard_conflicts"] and not x["confirm"] for x in options),
             "bound_conflicts":sum(bool(x["hard_conflicts"]) for x in options),
             "representatives":list(best.values()),"kept":len(short),"truncated":len(short)<len(options)}
    return short,summary
