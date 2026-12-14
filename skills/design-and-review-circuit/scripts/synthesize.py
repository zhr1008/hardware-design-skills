"""A physical graph can originate from independent functions, explicit parts, or both."""
from copy import deepcopy
from itertools import product, islice
import math

from design_graph import check_fields, make_graph, name, number, validate_brief
from design_constraints import explore

COMMON={"id","function","input","output","supply","r_tol","resistors","driver","capacitors","c_tol","alternatives",
        "r_package","c_package","source","tests","note"}
FIELDS={
    "active_chain":{"source_ohm","load_ohm","load_f","supply_v","vin_min_v","vin_max_v","headroom_v",
                    "bypass_f","bypass_tol","series","mask","copies","pinmap","dc_error_v"},
    "response_mask":{"source_ohm","load_ohm","max_parts","mask","inductors","l_tol","l_package"},
    "pwm_voltage":{"logic_v","frequency_hz","load_ohm","load_f","dc_error_v","ripple_vpp","settle_s",
                   "settle_band_v","duties","source_ohm","offset_v","supply_v","drive_a","edge_s","pinmap"},
    "current_voltage":{"current_min_a","current_max_a","overrange_a","full_scale_v","full_scale_tol",
                       "ceiling_v","load_ohm","reject_hz","attenuation_db","settle_s","settle_fraction",
                       "max_utilization","shunts","shunt_package"},
    "logic_driver":{"vin_low_max","vin_high_min","external_current_a","load_low_max","load_high_min",
                    "absolute_max_v","vol_max","voh_min","sink_a","load_f","delay_s","edge_s","supply_max_v",
                    "supply_min_v","vt_fall_min","vt_rise_max","reset_leak_a","control_max_a","series",
                    "bias","pinmap","frequency_hz","bypass_f","min_frequency_hz","max_frequency_hz","control_high_max_v"},
    "biased_input":{"supply_min_v","supply_max_v","sink_a","cap_f","rise_s","vih","leak_a","pulses_per_rev"},
    "attenuate":{"input_v","input_max_v","target_v","accuracy","ceiling_v","load_ohm","max_bias_a"},
    "gain":{"gain","accuracy","input_max_v","supply_v","headroom_v","pinmap","bypass_f"},
    "lowpass":{"pass_hz","stop_hz","loss_db","attenuation_db"},
    "indicator":{"supply_min_v","supply_max_v","vf_min","vf_max","current_min_a","current_max_a","pinmap"},
}


def source(kind,positive,negative="GND",value=None,**params):
    entry={"kind":kind,"pos":positive,"neg":negative,**params}
    if value is not None:
        entry["value" if kind in ("R","L","C") else "dc"]=value
    return entry


def measure(key,net,op,*,low=None,high=None,at=None,interval=None):
    result={"id":key,"net":net,"op":op}
    if low is not None:
        result["min"]=low
    if high is not None:
        result["max"]=high
    if at is not None:
        result["at"]=at
    if interval:
        result.update({"from":interval[0],"to":interval[1]})
    return result


class Circuit:
    def __init__(self,brief):
        self.brief=brief
        self.parts=deepcopy(brief.get("parts",{}))
        self.tests=deepcopy(brief.get("tests",[]))
        for ref,info in brief.get("ports",{}).items():
            if not isinstance(info,dict) or "kind" in info:
                raise ValueError(f"{ref} 端口需给出 pins 等字段，不能覆盖类型")
            self.parts[ref]={"kind":"PORT",**deepcopy(info)}
        self.block={}

    def add(self,letter,item):
        i=1
        while letter+str(i) in self.parts:
            i+=1
        ref=letter+str(i)
        self.parts[ref]={**item,"block":self.block["id"]}
        return ref

    def resistor(self,a,b,value,*,package=None,rating=None,purpose=""):
        row={"kind":"R","value":value,"pins":[a,b],"tolerance":self.block["r_tol"],
             "package":package or self.block.get("r_package","R0603"),"purpose":purpose}
        if rating is not None:
            row["min_rating"]={"watts":rating}
        return self.add("R",row)

    def capacitor(self,a,b,value,*,bypass=False):
        return self.add("C",{"kind":"C","value":value,"pins":[a,b],
                             "tolerance":self.block.get("c_tol",0.2),
                             "package":self.block.get("c_package","C0603"),
                             "purpose":"电源去耦" if bypass else "滤波"})

    def device(self,signals):
        b=self.block
        pins=b["pinmap"]
        if not isinstance(pins,dict) or set(signals)!=set(role for role in pins.values() if role is not None):
            raise ValueError(f"{b['id']} 物理映射须覆盖 {sorted(signals)}")
        wiring={pad:signals[key] if key is not None else None for pad,key in pins.items()}
        device=self.brief["devices"][b["driver"]]
        expected={"logic_driver":[["in","out","vdd","gnd"]],
                  "active_chain":[["plus_a","minus_a","vdd","gnd","out_a"],
                                  ["plus_b","minus_b","vdd","gnd","out_b"]],
                  "pwm_voltage":[["plus_a","minus_a","vdd","gnd","out_a"],
                                 ["plus_b","minus_b","vdd","gnd","out_b"]],
                  "gain":[["in+","in-","vdd","gnd","out"]],
                  "indicator":[["anode","cathode"]]}[b["function"]]
        models=device.get("models",[])
        if models and [[pins[num] for num in unit["order"]] for unit in models]!=expected:
            raise ValueError(f"{b['id']} 的功能脚位与独立模型端口顺序不一致")
        return self.add("D" if device["kind"] in ("D","LED") else "U",{"id":b["driver"],"pins":wiring})

    def test(self,key,sources,metrics,stop,step,**more):
        self.tests.append({"id":self.block["id"]+"_"+key,"sources":sources,"stop":stop,
                           "step":step,"metrics":metrics,**more})

    def node(self,suffix):
        return name(self.block["id"]+"_"+suffix,"内部网络")

    def pwm(self,topology,s):
        b=self.block
        vin,out,vcc=b["input"],b["output"],b.get("supply")
        r,c=s["r"],s["c"]
        first=out if topology=="one_rc" else self.node("first")
        vary=[self.resistor(vin,first,r),self.capacitor(first,"GND",c)]
        if topology=="two_rc":
            vary.extend([self.resistor(first,out,r),self.capacitor(out,"GND",c)])
        buffered=topology=="dual_buffer"
        if buffered:
            mid,second=self.node("drive"),self.node("second")
            self.device({"plus_a":first,"minus_a":mid,"out_a":mid,"plus_b":second,
                         "minus_b":out,"out_b":out,"vdd":vcc,"gnd":"GND"})
            vary.extend([self.resistor(mid,second,r),self.capacitor(second,"GND",c)])
            self.capacitor(vcc,"GND",1e-7,bypass=True)
        period=1/b["frequency_hz"]
        edge=number(b["edge_s"],"PWM 边沿",positive=True)
        levels=sorted(set(b["duties"]))
        amplitude=b["logic_v"]
        if edge>=min(levels[0],1-levels[-1])*period:
            raise ValueError("PWM 边沿比最短有效脉宽长")
        n=max(40,math.ceil(b["settle_s"]/period)+8)
        if n>480:
            raise ValueError("测试窗超过 480 个载波周期，请改为独立分段实验")
        end=n*period
        fixed=[source("R",out,value=b["load_ohm"])]
        if b.get("load_f"):
            fixed.append(source("C",out,value=b["load_f"]))
        if buffered:
            fixed.append(source("V",vcc,value=b["supply_v"]))
        # 有限 PWM 源阻作为外部刺激一部分。图中不增加虚构的设计电阻。
        def stimulus(**waveform):
            return fixed+[source("V",vin,**waveform,series_ohm=b["source_ohm"])]
        def factors(sign):
            return {ref:1+sign*self.parts[ref]["tolerance"] for ref in vary}
        accuracy=b["dc_error_v"]
        last=(period*(n-6),end)
        for index,duty in enumerate(levels):
            target=amplitude*duty
            pulse=[0,amplitude,0,edge,edge,period*duty-edge,period]
            metrics=[measure("dc_mean",out,"avg",low=target-accuracy,high=target+accuracy,interval=last),
                     measure("ripple",out,"pp",high=b["ripple_vpp"],interval=last)]
            self.test("drive"+str(index),stimulus(pulse=pulse),metrics,end,period/80,
                      factors=factors(-1),condition="最小 RC 载波纹波角")
        # 脉宽在周期边界变化。测量带覆盖若干周期，不用一次恰好过零的采样证明建立。
        points=[]
        for i in range(2*n):
            duty=levels[0] if i<n else levels[-1]
            base=i*period
            points.extend([base,0,base+edge,amplitude,base+duty*period,amplitude,base+duty*period+edge,0])
        target=levels[-1]*amplitude
        band=b["settle_band_v"]
        observed=(end+b["settle_s"],2*end)
        metrics=[measure("late_min",out,"min",low=target-band,interval=observed),
                 measure("late_max",out,"max",high=target+band,interval=observed)]
        self.test("step",stimulus(pwl=points),metrics,2*end,period/80,
                  factors=factors(1),condition="最大 RC 占空切换恢复角")

    def shunt(self,s):
        b=self.block
        vin,out=b["input"],b["output"]
        for _ in range(s["count"]):
            self.resistor(vin,"GND",s["shunt"],package=b["shunt_package"],rating=s["min_w"],purpose="分流采样")
        self.resistor(vin,out,s["r"])
        self.capacitor(out,"GND",s["c"])
        load=source("R",out,value=b["load_ohm"])
        lo,hi=b["current_min_a"],b["current_max_a"]
        delay=b["settle_s"]
        target=b["full_scale_v"]
        low=target*(1-b["full_scale_tol"])
        high=target*(1+b["full_scale_tol"])
        switched=[0,lo,delay,lo,delay+delay/10000,hi,3*delay,hi,3.001*delay,b["overrange_a"],5*delay,b["overrange_a"]]
        expected=s["nominal_ohm"]*hi
        delta=expected*b["settle_fraction"]
        self.test("load",[source("I","GND",vin,value=lo,pwl=switched),load],
                  [measure("fs",out,"find",at=2.9*delay,low=low,high=high),
                   measure("settled_min",out,"min",low=expected-delta,interval=(2*delay,2.9*delay)),
                   measure("settled_max",out,"max",high=expected+delta,interval=(2*delay,2.9*delay)),
                   measure("over",out,"max",high=b["ceiling_v"],interval=(3*delay,5*delay))],
                  5*delay,delay/250)
        frequency=b["reject_hz"]
        self.test("noise",[source("I","GND",vin,value=lo,ac=1/s["nominal_ohm"]),load],
                  [measure("attenuated",out,"db",at=frequency,high=-b["attenuation_db"])],
                  frequency*1.5,1,mode="ac",start=frequency/2,points=3,
                  condition="小信号输入按低频转阻归一化，1 V 为基准")

    def logic(self,s):
        b=self.block
        vin,out,vcc=b["input"],b["output"],b["supply"]
        internal=self.node("raw")
        self.resistor(vin,"GND",s["bias"],purpose="复位默认下拉")
        self.resistor(internal,out,s["series"],purpose="输出隔离")
        self.device({"in":vin,"out":internal,"vdd":vcc,"gnd":"GND"})
        self.capacitor(vcc,"GND",b["bypass_f"],bypass=True)
        period=1/number(b["frequency_hz"],"频率",positive=True)
        start=b["edge_s"]
        # The available sampling window spans 0.45 cycles, not 0.25.
        if start>=period*.45:
            raise ValueError("允许沿时间与周期不相容")
        pulse=[b["vin_low_max"],b["vin_high_min"],period/4,period/10000,period/10000,period/2,period]
        def load(v):
            return [source("V",vcc,value=v),source("R",vcc,out,v/b["external_current_a"]),
                    source("C",out,value=b["load_f"])]
        for key,v in [("lowrail",b["supply_min_v"]),("highrail",b["supply_max_v"])]:
            self.test(key,load(v)+[source("V",vin,value=pulse[0],pulse=pulse)],
                      [measure("low",out,"max",high=b["load_low_max"],interval=(period*1.25+start,period*1.70)),
                       measure("high",out,"min",low=b["load_high_min"],interval=(period*1.75+start,period*2.20)),
                       measure("absolute",out,"max",high=b["absolute_max_v"]+1e-10,interval=(period,period*2.25))],
                      period*2.5,min(period/1000,start/25))
        self.test("reset",load(b["supply_min_v"])+[source("I","GND",vin,b["reset_leak_a"])],
                  [measure("default_high",out,"min",low=b["load_high_min"],interval=(period,2*period))],
                  2*period,period/100)

    def add_block(self,b,option):
        start_test=len(self.tests)
        self.block=b
        k=b["function"]
        s=option["settings"]
        vin=b.get("input")
        out=b["output"]
        if k=="active_chain":
            import active_chain
            active_chain.materialize(self,b,s,source,measure)
        elif k=="response_mask":
            import response_search
            response_search.materialize(self,b,s,source,measure)
        elif k=="pwm_voltage":
            self.pwm(option["topology"],s)
        elif k=="current_voltage":
            self.shunt(s)
        elif k=="logic_driver":
            self.logic(s)
        elif k=="biased_input":
            self.resistor(b["supply"],out,s["r"],purpose="开集电极上拉")
            t=b["rise_s"]
            v=b["supply_min_v"]
            # 以最大 R、C 和漏电验证释放后的高电平。低端最大负担单独按保证值验算。
            r=list(self.parts)[-1]
            current=v/(s["r"]*(1+b["r_tol"]))
            self.test("release",[source("V",b["supply"],value=v),source("C",out,value=b["cap_f"]),
                      source("I",out,value=current,pwl=[0,current,t,current,t*1.001,b["leak_a"],6*t,b["leak_a"]])],
                      [measure("released",out,"find",low=b["vih"],at=5*t),
                       measure("rise",out,"rise",low=0,high=t)|{"trigger":.3*v,"target":.7*v,"unit":"s"}],
                      6*t,t/200,factors={r:1+b["r_tol"]})
        elif k=="attenuate":
            self.resistor(vin,out,s["top"])
            self.resistor(out,"GND",s["bottom"])
            for key,v in [("normal",b["input_v"]),("high",b["input_max_v"])]:
                target=b["target_v"]
                self.test(key,[source("V",vin,value=v),source("R",out,value=b["load_ohm"])],
                          [measure("voltage",out,"find",at=1e-5,
                                   low=target*(1-b["accuracy"]) if key=="normal" else None,
                                   high=target*(1+b["accuracy"]) if key=="normal" else b["ceiling_v"])],2e-5,1e-7)
        elif k=="gain":
            feedback=self.node("fb")
            self.resistor(out,feedback,s["fb"])
            self.resistor(feedback,"GND",s["rg"])
            self.device({"in+":vin,"in-":feedback,"out":out,"vdd":b["supply"],"gnd":"GND"})
            self.capacitor(b["supply"],"GND",b["bypass_f"],bypass=True)
            peak=b["input_max_v"]
            self.test("gain",[source("V",vin,value=peak),source("V",b["supply"],value=b["supply_v"])],
                      [measure("output",out,"find",low=peak*b["gain"]*(1-b["accuracy"]),
                               high=peak*b["gain"]*(1+b["accuracy"]),at=0.0009)],1e-3,1e-6)
        elif k=="lowpass":
            self.resistor(vin,out,s["r"])
            self.capacitor(out,"GND",s["c"])
            self.test("filter",[source("V",vin,value=0,ac=1)],
                      [measure("passband",out,"db",at=b["pass_hz"],low=-b["loss_db"]),
                       measure("stopband",out,"db",at=b["stop_hz"],high=-b["attenuation_db"])],
                      b["stop_hz"],1,start=b["pass_hz"],points=3,mode="ac")
        elif k=="indicator":
            self.resistor(vin,out,s["r"],rating=s["min_w"])
            self.device({"anode":out,"cathode":"GND"})
            for suffix,v in [("low",b["supply_min_v"]),("high",b["supply_max_v"])]:
                self.test(suffix,[source("V",vin,value=v)],
                          [measure("resistor_drop",vin,"find",low=s["r"]*b["current_min_a"],
                                   high=s["r"]*b["current_max_a"],at=9e-4)|{"minus":out}],1e-3,1e-6)
        if b.get("tests")=="external":
            del self.tests[start_test:]


DEVICE_BOUNDARIES={
    "logic_driver":{"vol_max","voh_min","sink_a","delay_s","vt_fall_min","vt_rise_max","reset_leak_a"},
    "pwm_voltage":{"offset_v"},"gain":{"headroom_v"},"indicator":{"vf_min","vf_max"}}


def choices_for_driver(block,brief):
    """Interleave real devices. Do not copy one supplier's limits to an alternate."""
    if block["function"]=="active_chain":
        if block.get("alternatives"):
            raise ValueError("不同双运放用各自管脚表和模型独立比较，不能移植原厂模型")
        import active_chain
        return active_chain.explore(block)
    values,report=explore(block)
    branches=block.get("alternatives",[])
    if not branches:
        return values,report
    kind=block["function"]
    if not isinstance(branches,list) or len(branches)>6 or kind not in DEVICE_BOUNDARIES or not block.get("driver"):
        raise ValueError("替代项须绑定已有有源级，可同时比较至多六个额外器件")
    report["devices"]=[]
    used={block["driver"]}
    all_sets=[values]
    for branch in branches:
        check_fields(branch,{"driver","limits","pinmap","open"},"有源替代")
        key=name(branch["driver"],"替代器件")
        if key in used or key not in brief["devices"]:
            raise ValueError("替代器件未登记或重复")
        used.add(key)
        device=brief["devices"][key]
        limits=branch["limits"]
        if (not isinstance(limits,dict) or set(limits)!=DEVICE_BOUNDARIES[kind]
                or not device.get("mpn") or not device.get("source")):
            raise ValueError("替代器件须重新绑定所有受影响的原厂限值、型号、页码及依据")
        if not isinstance(branch.get("open"),list) or any(not isinstance(v,str) or not v for v in branch["open"]):
            raise ValueError("替代器件需明确待复核差异")
        adjusted={**block,**limits,"driver":key,"pinmap":branch["pinmap"]}
        other,review=explore(adjusted)
        ranked=[]
        for entry in other:
            if kind=="pwm_voltage" and entry["topology"]!="dual_buffer":
                continue
            entry["device_candidate"]=key
            entry["confirm"]+=branch["open"]
            ranked.append(entry)
        report["devices"].append({"id":key,"mpn":device["mpn"],"source":device["source"],
            "open":branch["open"],"examined":review["examined"],"conflicts":review["bound_conflicts"]})
        all_sets.append(ranked)
    return [group[i] for i in range(max(map(len,all_sets))) for group in all_sets if i<len(group)],report


def plan(brief):
    validate_brief(brief)
    if "behavior" in brief:
        if brief["behavior"].get("domain")=="logic":
            from logic_synthesis import plan as infer
        else:
            from port_synthesis import plan as infer
        return infer(brief)
    identifiers=set()
    choices=[]
    counts=[]
    for block in brief.get("blocks",[]):
        kind=block.get("function")
        check_fields(block,COMMON|FIELDS.get(kind,set()),"功能边界")
        tag=name(block["id"],"功能块 ID")
        if tag.casefold() in identifiers:
            raise ValueError("功能块 ID 重复")
        identifiers.add(tag.casefold())
        if block.get("tests","auto") not in ("auto","external"):
            raise ValueError("功能块 tests 仅支持 auto 或 external")
        if "driver" in block and block["driver"] not in brief.get("devices",{}):
            raise ValueError("找不到有物理脚位依据的有源器件定义")
        options,summary=choices_for_driver(block,brief)
        choices.append(options)
        counts.append(summary)
    used=set()
    for row in brief.get("search",[]):
        check_fields(row,{"refs","values"},"search")
        refs=row["refs"]
        if not isinstance(refs,list) or not refs or len(refs)!=len(set(refs)):
            raise ValueError("扫值必须给唯一的位号")
        for ref in refs:
            if (ref not in brief.get("parts",{}) or brief["parts"][ref].get("kind") not in ("R","C","L")
                    or ref in used or brief["parts"][ref].get("mpn")):
                raise ValueError(f"{ref} 不是可调无源位号或已绑定固定型号")
            used.add(ref)
        if not isinstance(row["values"],list) or not 1<=len(row["values"])<=48:
            raise ValueError("每个可调组限 1 至 48 个值")
        choices.append([{"tune":refs,"value":number(value,"连续改值",positive=True)} for value in row["values"]])
    if not choices:
        return [()],counts
    # 先逐维扰动，再进入组合。受限搜索不能宣称全局最优。
    baseline=tuple(values[0] for values in choices)
    trials=[baseline]
    # Combine feasible local choices before spending the whole budget moving
    # one dial at a time on a system with several failing baseline blocks.
    if len(choices)>1:
        def local_rank(row):
            return (bool(row.get("hard_conflicts")),len(row.get("hard_conflicts",[])),
                    len(row.get("confirm",[])),-row.get("worst_relative_margin",0),row.get("parts",0))
        jointly=tuple(min(options,key=local_rank) for options in choices)
        if jointly!=baseline:
            trials.append(jointly)
        for index,options in enumerate(choices):
            if len(options)<2 or jointly==baseline:
                continue
            alt=sorted(options,key=local_rank)[1]
            trial=(*jointly[:index],alt,*jointly[index+1:])
            if trial not in trials:
                trials.append(trial)
    for step in range(1,max(map(len,choices))):
        for col,options in enumerate(choices):
            if step<len(options):
                row=list(baseline)
                row[col]=options[step]
                if tuple(row) not in trials:
                    trials.append(tuple(row))
    for candidate in islice(product(*choices),256):
        if candidate not in trials:
            trials.append(candidate)
    return trials[:256],counts


def realize(brief,combination):
    if "behavior" in brief:
        if brief["behavior"].get("domain")=="logic":
            from logic_synthesis import materialize
        else:
            from port_synthesis import materialize
        choice,=combination
        return materialize(brief,choice)
    assembly=Circuit(brief)
    blocks=brief.get("blocks",[])
    for block,choice in zip(blocks,combination):
        if choice.get("device_candidate"):
            matches=[v for v in block["alternatives"] if v["driver"]==choice["device_candidate"]]
            if len(matches)!=1:
                raise ValueError("替代分支无法唯一定位")
            branch=matches[0]
            block={**block,**branch["limits"],"driver":branch["driver"],"pinmap":branch["pinmap"]}
        assembly.add_block(block,choice)
    for row in combination[len(blocks):]:
        for ref in row["tune"]:
            assembly.parts[ref]["value"]=row["value"]
    if any(b.get("tests")=="external" for b in blocks) and not brief.get("tests"):
        raise ValueError("external 表示由工程提供整链试验，未找到 tests")
    # 单功能激励也保留其他在用功能的供电。显式整机 tests 的供电由试验设计者控制。
    rails={}
    for b,option in zip(blocks,combination):
        rail=b.get("supply")
        if not rail or (b["function"]=="pwm_voltage" and option["topology"]!="dual_buffer"):
            continue
        if b.get("supply_v"):
            low=high=b["supply_v"]
        elif "supply_min_v" in b:
            low,high=b["supply_min_v"],b["supply_max_v"]
        else:
            continue
        other=rails.get(rail,(low,high))
        rails[rail]=(max(low,other[0]),min(high,other[1]))
        if rails[rail][0]>rails[rail][1]:
            raise ValueError(f"{rail} 的功能块供电边界无交集")
    for test in assembly.tests[len(brief.get("tests",[])):]:
        active={s["pos"]:s for s in test["sources"] if s["kind"]=="V"}
        for rail,(low,high) in rails.items():
            if rail not in active:
                test["sources"].append(source("V",rail,value=low))
            elif not low<=active[rail].get("dc",low)<=high:
                raise ValueError(f"{rail} 的局部试验超出了共用电源边界")
        # A companion front end must not be left floating during another block's
        # trial. Do not touch user-defined whole-board stimuli.
        for block in blocks:
            if block.get("tests")=="external" or block["function"] not in ("active_chain","logic_driver"):
                continue
            if test["id"].startswith(block["id"]+"_"):
                continue
            if block["function"]=="active_chain":
                import active_chain
                for vin,out in active_chain.channels(block):
                    if vin not in active and vin in {net for p in brief.get("ports",{}).values()
                                                    for net in (p["pins"].values() if isinstance(p["pins"],dict) else p["pins"])}:
                        quiet=(block["vin_min_v"]+block["vin_max_v"])/2
                        test["sources"].append(source("V",vin,value=quiet,series_ohm=block["source_ohm"]))
                        active[vin]=test["sources"][-1]
                        test["sources"].append(source("R",out,value=block["load_ohm"]))
                        if block["load_f"]:
                            test["sources"].append(source("C",out,value=block["load_f"]))
            elif test.get("mode")=="ac" and block["input"] not in active:
                inputs=assembly.parts.values()
                external={net for item in inputs if item.get("kind")=="PORT"
                         for net in (item["pins"].values() if isinstance(item["pins"],dict) else item["pins"])}
                if block["input"] in external:
                    test["sources"].append(source("V",block["input"],value=block["vin_low_max"]))
                    active[block["input"]]=test["sources"][-1]
                    test["sources"].append(source("C",block["output"],value=block["load_f"]))
    result=make_graph(brief,assembly.parts,assembly.tests,list(combination))
    if result["board"].get("layers") in (4,6):
        import knowledge_use
        result["placement_intent"]=knowledge_use.constrain(result)
    result["sources"]=brief.get("evidence",[])
    result["firmware"]=[]
    for block in blocks:
        if block["function"]=="logic_driver":
            result["firmware"].append({"signal":block["input"],"action":
                f'反相推挽。{block["input"]} 高对应 {block["output"]} 低。低有效时负载有效占空比等于输入高占空比，'
                f'高有效负载取 D_{block["input"]} = 1 − D_{block["output"]}。输入高阻且下拉有效时，输出高，低有效负载不动作。复位态另核。'})
        if block["function"]=="biased_input" and "pulses_per_rev" in block:
            count=number(block["pulses_per_rev"],"每圈脉冲数",positive=True)
            result["firmware"].append({"signal":block["output"],"action":
                f'单一极性计数。RPM = 60 × f_{block["output"]} / {count:g} = {60/count:g} × f_{block["output"]}。采样窗 T 秒取 N 个同向沿时，RPM = {60/count:g} × N / T。'})
    return result
