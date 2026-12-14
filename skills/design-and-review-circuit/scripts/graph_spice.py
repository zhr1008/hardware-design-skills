"""Pin graph to restricted, numeric test benches. Run via the existing ngspice adapter."""
from __future__ import annotations

import json
import math
from pathlib import Path
import re
import shutil
import time

from design_graph import PASSIVE, check_fields, digest, fingerprint, name, number, verify_graph
import run_spice

SOURCE_KEYS = {"kind","pos","neg","dc","ac","pulse","pwl","value","label","series_ohm"}
METRIC_KEYS = {"id","net","minus","op","at","from","to","min","max","unit","target","trigger","source","reason"}
EXPERIMENT_KEYS = {"id","sources","mode","stop","step","start","points","metrics","factors","temp","condition"}
MODEL_KEYS = {"type","order","name","file","sha256","dialect","mpn","evidence","threshold",
              "ro","gain","r_on","r_off","vf","is","n","beta","vto","kp"}


def fmt(x):
    return f"{number(x,'数值'):.15g}"


def node(net, domain):
    if net not in domain:
        raise ValueError(f"测试夹具引用了图中不存在的网络 {net}")
    return "0" if net=="GND" else "n_"+name(net)


def include(unit, item, folder, models):
    if not folder:
        raise ValueError("选择了原厂模型，须提供本地 --models 目录和已核文件")
    filename = run_spice.path_name(unit["file"])
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*\.(lib|mod|cir|sp|sub)",filename,re.I):
        raise ValueError("模型必须是本地纯文本网表文件")
    path=Path(folder)/filename
    if (path.is_symlink() or not path.is_file() or path.resolve().parent!=Path(folder).resolve()
            or path.stat().st_size>8_000_000 or digest(path)!=unit.get("sha256")):
        raise ValueError(f"{filename} 不存在、过大或原厂文件摘要不符")
    if not unit.get("mpn") or unit.get("mpn")!=item.get("mpn") or not unit.get("evidence"):
        raise ValueError("厂商模型必须绑定所用完整型号及对应证据")
    model=name(unit["name"],"模型名")
    content=path.read_text(encoding="utf-8-sig")
    lines=content.splitlines()
    ports=None
    for line in lines:
        source=line.strip()
        if not source or source[0]=="*":
            continue
        keyword=source.split()[0].lower()
        if (keyword.startswith(".") and keyword not in
                {".subckt",".ends",".param",".func",".model",".global",".temp"}):
            raise ValueError(f"外部模型内不接受额外分析、命令或再包含 {filename}")
        if re.search(r"(?i)(?:file\s*=|[\x00\x60]|\$\{|\.control|\b(?:shell|codemodel|source)\s+)", source):
            raise ValueError("原厂文件含未审查的控制或外部操作")
        if re.match(rf"(?i)^\.subckt\s+{re.escape(model)}\s+",source):
            if ports is not None:
                raise ValueError("重复的子电路定义")
            ports=re.split(r"(?i)\s+params?:|\s+[A-Za-z_]\w*=",source)[0].split()[2:]
    if not ports or len(ports)!=len(unit["order"]):
        raise ValueError("子电路名、端口数与引脚顺序不匹配")
    if unit.get("ports") is not None and unit["ports"]!=ports:
        raise ValueError("厂商 .SUBCKT 端口表与声明不一致")
    if unit.get("dialect","native") not in ("native","ps"):
        raise ValueError("只支持 native 或 ps 模型")
    entry={"file":filename,"sha256":unit["sha256"],"dialect":unit.get("dialect","native")}
    if filename.casefold() in models and models[filename.casefold()]!=entry:
        raise ValueError("同名模型的文件或兼容模式冲突")
    models[filename.casefold()]=entry
    return model,ports


def device_lines(ref,item,models,folder,factor):
    pins=item["pins"]
    wire=lambda pin:"0" if pins[pin]=="GND" else "n_"+name(pins[pin])
    kind=item["kind"]
    if kind in ("PORT","TP"):
        return [],[]
    if kind in PASSIVE:
        a,b=map(wire,pins)
        return [f"{kind}d_{ref} {a} {b} {fmt(item['value']*factor)}"],[]
    if not item.get("models"):
        raise ValueError(f"{ref} 缺少仿真模型，不会隐式跳过")
    output=[]
    coverage=[]
    for index,unit in enumerate(item["models"],1):
        key=ref+"_"+str(index)
        check_fields(unit,MODEL_KEYS|{"ports"},ref+".models")
        family=unit["type"]
        if family=="nand2" and len(unit["order"])==5 and pins[unit["order"][2]] is None:
            if any(pins[k]!="GND" for k in unit["order"][:2]):
                raise ValueError(f"{ref} 余门输入未固定")
            coverage.append({"ref":ref,"type":family,"pins":unit["order"],"fidelity":"parked_output_nc"})
            continue
        nodes=list(map(wire,unit["order"]))
        expected={"nand2":5,"inverter":4,"buffer":4,"opamp":5,"npn":3,"pnp":3,"nmos":3,"pmos":3,"diode":2}
        if family in expected and len(nodes)!=expected[family]:
            raise ValueError(f"{ref} 的 {family} 管脚数不符")
        info={"ref":ref,"type":family,"pins":unit["order"],"fidelity":"approximation"}
        if family=="subckt":
            target,ports=include(unit,item,folder,models)
            output.append("Xd_"+key+" "+" ".join(nodes)+" "+target)
            info.update(fidelity="external_subcircuit",ports=ports,sha256=unit["sha256"],
                        mpn=item["mpn"],evidence=unit["evidence"])
        elif family=="nand2":
            a,b,y,p,n=nodes
            mid=fmt(number(unit["threshold"],ref+" 切换阈值",positive=True))
            ro=fmt(number(unit["ro"],ref+" 输出阻抗",positive=True))
            expr="*".join(f"(1+tanh((v({net},{n})-{mid})/0.03))" for net in (a,b))
            output.extend([f"Bg_{key} ia_{key} {n} V=v({p},{n})*(1-0.25*{expr})",
                           f"Rg_{key} ia_{key} {y} {ro}"])
            info["excludes"]="固定阈值稳态近似。传播、重汇合冒险、动态供电、保护及异步时序未覆盖。"
        elif family in ("inverter","buffer"):
            # 引脚顺序为输入、输出、正电源、负电源。阈值为相对负电源的 V。
            vin,vout,vcc,gnd=nodes
            ro=number(unit["ro"],ref+" 输出阻抗",positive=True)
            threshold=number(unit["threshold"],ref+" 切换阈值",positive=True)
            sign="-" if family=="inverter" else "+"
            output += [
                f"Bb_{key} ia_{key} {gnd} V=v({vcc},{gnd})*0.5*(1{sign}tanh((v({vin},{gnd})-{fmt(threshold)})/0.02))",
                f"Rb_{key} ia_{key} {vout} {fmt(ro)}",
                f"Rbias_{key} {vin} {gnd} 1e12"]
            info["excludes"]="固定切换阈值和端口电阻。未覆盖迟滞、片内保护、动态供电和传播延迟。"
        elif family=="opamp":
            plus,minus,vcc,gnd,out=nodes
            gain=number(unit.get("gain",100000),ref+" 直流增益",positive=True)
            ro=number(unit.get("ro",5),ref+" 输出阻抗",positive=True)
            output += [f"Ba_{key} ia_{key} {gnd} V=min(max({fmt(gain)}*v({plus},{minus}),0),v({vcc},{gnd}))",
                       f"Ra_{key} ia_{key} {out} {fmt(ro)}"]
            info["excludes"]="限幅静态受控源，未验证 GBW、压摆、失调、输出电流和稳定性。"
        elif family in ("diode","npn","pnp","nmos","pmos"):
            # 仅有来源的内建参数模型。物理脚号顺序在 order 明示，禁止套用封装默认顺序。
            if not unit.get("evidence"):
                raise ValueError(f"{ref} 需要模型参数依据")
            data=" ".join(nodes)
            if family=="diode":
                params=f"is={fmt(unit['is'])} n={fmt(unit['n'])}"
                output.extend([f"Dd_{key} {data} m_{key}",f".model m_{key} D ({params})"])
            elif family in ("npn","pnp"):
                params=f"is={fmt(unit['is'])} bf={fmt(unit['beta'])}"
                output.extend([f"Qd_{key} {data} m_{key}",f".model m_{key} {family} ({params})"])
            else:
                params=f"level=1 kp={fmt(unit['kp'])} vto={fmt(unit['vto'])}"
                output.extend([f"Md_{key} {data} {nodes[-1]} m_{key} w=1u l=1u",
                               f".model m_{key} {family} ({params})"])
            info["excludes"]="简化器件模型，未覆盖批次、开关寄生和热耦合。"
        else:
            raise ValueError(f"无法验证的模型 {family}")
        coverage.append(info)
    return output,coverage


def fixture_lines(entries, nets):
    if not isinstance(entries,list) or not entries or len(entries)>128:
        raise ValueError("实验需要激励与负载定义")
    lines=[]
    driven=set()
    for i,row in enumerate(entries):
        check_fields(row,SOURCE_KEYS,"实验激励")
        p=node(row["pos"],nets)
        n=node(row.get("neg","GND"),nets)
        if p==n:
            raise ValueError("激励或负载短接到同一网络")
        typ=row["kind"]
        if typ not in ("I","V","R","L","C"):
            raise ValueError("夹具只接受数字电源和无源负载")
        if typ=="V":
            pair=tuple(sorted((p,n)))
            if pair in driven:
                raise ValueError("两个理想电压源直接并联")
            driven.add(pair)
        if "series_ohm" in row:
            series=number(row["series_ohm"],"信号源电阻",nonnegative=True)
            if typ!="V":
                raise ValueError("只有电压源可在夹具中附加串阻")
            if series:
                lines.append(f"Rsource{i} src{i} {p} {fmt(series)}")
                p=f"src{i}"
        prefix=f"{typ}f{i} {p} {n} "
        if typ in PASSIVE:
            if any(k in row for k in ("dc","ac","pulse","pwl")):
                raise ValueError("无源负载不能同时给激励")
            lines.append(prefix+fmt(number(row["value"],"测试负载",positive=True)))
            continue
        if ("pulse" in row and "pwl" in row) or not set(row).intersection({"dc","ac","pulse","pwl"}) or "value" in row:
            raise ValueError("需要明确独立源的 dc、ac 或波形")
        signal="DC "+fmt(row.get("dc",0))
        if "ac" in row:
            signal+=" AC "+fmt(row["ac"])
        if "pulse" in row:
            args=row["pulse"]
            if not isinstance(args,list) or len(args)!=7:
                raise ValueError("pulse 需要起止电平、延时、上升、下降、宽度和周期")
            if args[2]<0 or min(args[3:])<=0 or sum(args[3:6])>=args[6]:
                raise ValueError("脉冲时长、沿或周期不合理")
            signal+=" PULSE("+" ".join(map(fmt,args))+")"
        if "pwl" in row:
            values=row["pwl"]
            if (not isinstance(values,list) or not 4<=len(values)<=8192 or len(values)%2 or
                    values[0]<0 or any(a>=b for a,b in zip(values[::2],values[2::2]))):
                raise ValueError("PWL 要求时刻严格递增和成对值")
            signal+=" PWL("+"\n+ ".join(" ".join(map(fmt,values[k:k+12])) for k in range(0,len(values),12))+")"
        lines.append(prefix+signal)
    return lines


def mixed_fast_transient(graph,test):
    if test.get("mode","tran")!="tran":
        return False
    types={x["type"] for item in graph["parts"].values() for x in item.get("models",[])}
    return "subckt" in types and bool(types & {"inverter","buffer"}) and test["step"]<=1e-9


def compile_test(graph,test,folder=None):
    check_fields(test,EXPERIMENT_KEYS,"实验")
    test_id=name(test.get("id"),"实验代号")
    mode=test.get("mode","tran")
    if mode not in ("tran","ac"):
        raise ValueError(f"{test_id} 分析仅支持 tran 和 ac")
    start=number(test.get("start",0),"起点",nonnegative=True)
    end=number(test["stop"],"终点",positive=True)
    if end<=start:
        raise ValueError("实验时间或频率区间无效")
    if mode=="tran":
        step=number(test["step"],"最大步长",positive=True)
        if step>end or end/step>250000 or (mixed_fast_transient(graph,test) and end/step>125000):
            raise ValueError("时间步长不合理，单次上限 250000 步")
        command=f".tran {fmt(step)} {fmt(end)} {fmt(start)} {fmt(step)}"
    else:
        points=test["points"]
        if start<=0 or type(points) is not int or not 3<=points<=100000:
            raise ValueError("AC 需要正频率及 3 至 100000 个采样点")
        if not any(s.get("ac") for s in test["sources"]):
            raise ValueError("AC 缺少小信号激励")
        command=f".ac lin {points} {fmt(start)} {fmt(end)}"
    nets=graph["nets"]
    if "GND" not in nets:
        raise ValueError("SPICE 需要明确 GND 参考节点")
    devices=[]
    coverage=[]
    models={}
    factors=test.get("factors",{})
    if not isinstance(factors,dict) or set(factors)-set(graph["parts"]):
        raise ValueError("角点引用了不存在的位号")
    for ref,item in graph["parts"].items():
        if ref in factors and item["kind"] not in PASSIVE:
            raise ValueError("只有无源数值可乘角点系数")
        factor=number(factors.get(ref,1),ref+" 数值系数",positive=True)
        body,info=device_lines(ref,item,models,folder,factor)
        devices.extend(body)
        coverage.extend(info)
    if not devices:
        raise ValueError("没有进入仿真的板上器件")
    dialects={m["dialect"] for m in models.values()}
    if len(dialects)>1:
        raise ValueError("不允许把需不同兼容模式的库合并到未验证的同一网表")
    temp=number(test.get("temp",25),"温度")
    if not -100<=temp<=250:
        raise ValueError("请核对模型有效温度范围")
    header=["Hardware study "+test_id]+[".include "+m["file"] for m in models.values()]
    lines=header+[f".temp {fmt(temp)}",".options reltol=1e-6 abstol=1e-12 vntol=1e-9"]
    if mixed_fast_transient(graph,test) or (graph.get("channels") and mode=="tran" and models):
        lines[-1]+=" method=gear maxord=2"
    # ngspice 的批处理不能总从 vdb()/差分 measure 推导需保存的向量。
    # 明确保存实际测量节点，避免存入运放宏模型全部内部状态。
    probes={node(m[k],nets) for m in test["metrics"] for k in ("net","minus") if k in m}
    vectors=["v("+n+")" for n in sorted(probes) if n!="0"]
    if not vectors:
        raise ValueError("测量必须包含非参考节点")
    lines+=devices+fixture_lines(test["sources"],nets)+[".save "+" ".join(vectors),command]
    measures={}
    if not isinstance(test.get("metrics"),list) or not 1<=len(test["metrics"])<=160:
        raise ValueError("实验需要量测与判据")
    for metric in test["metrics"]:
        check_fields(metric,METRIC_KEYS,"测量")
        key=metric["id"]
        if not isinstance(key,str) or not run_spice.NAME.fullmatch(key) or key in measures:
            raise ValueError("独立的量测名应为小写英文标识")
        op=metric["op"]
        if op not in ("min","max","pp","avg","rms","find","db","mag","rise","fall"):
            raise ValueError("不可执行的量测方法")
        if (mode=="ac")!=(op in ("db","mag")):
            raise ValueError("量测方法和分析类型不一致")
        unit="s" if op in ("rise","fall") else "dB" if op=="db" else "V"
        if metric.get("unit",unit)!=unit:
            raise ValueError("量测单位错误，内部电压用 V，AC 绝对电压幅值的分贝用 dB")
        limit={"unit":unit}
        for field in ("min","max"):
            if field in metric:
                limit[field]=number(metric[field],"量测限值")
        if len(limit)<2 or limit.get("min",-math.inf)>limit.get("max",math.inf):
            raise ValueError("测量缺少有效判定范围")
        measures[key]=limit
        net=node(metric["net"],nets)
        if "minus" in metric:
            net+=","+node(metric["minus"],nets)
        output={"db":"vdb","mag":"vm"}.get(op,"v")+"("+net+")"
        if op in ("rise","fall"):
            begin=number(metric["trigger"],"边沿起点电压")
            finish=number(metric["target"],"边沿终点电压")
            if (op=="rise" and begin>=finish) or (op=="fall" and begin<=finish) or "minus" in metric:
                raise ValueError("边沿电压与方向不符，或未提供单端测点")
            direction=op.upper()
            instruction=(f"TRIG {output} VAL={fmt(begin)} {direction}=1 "
                         f"TARG {output} VAL={fmt(finish)} {direction}=1")
        elif op in ("find","db","mag"):
            sample=number(metric["at"],"量测时刻或频率")
            if not start<=sample<=end:
                raise ValueError("目标量测点不在模拟区间")
            instruction=f"FIND {output} AT={fmt(sample)}"
        else:
            low=number(metric["from"],"量测起点")
            high=number(metric["to"],"量测终点")
            if not start<=low<high<=end:
                raise ValueError("目标测量窗不在仿真区间")
            instruction=f"{op.upper()} {output} FROM={fmt(low)} TO={fmt(high)}"
        lines.append(f".measure {mode} {key} {instruction}")
    lines.append(".end")
    spec={"schema":"hardware-spice-input-v1","netlist":"experiment.cir",
          "model_files":[m["file"] for m in models.values()],"measurements":measures}
    if dialects=={"ps"}:
        spec["compatibility"]="ps"
    return "\n".join(lines)+"\n",spec,models,coverage


def experiments(graph,root,executable=None,model_dir=None):
    verify_graph(graph)
    reports=[]
    unique=set()
    for index,test in enumerate(graph["tests"]):
        if index>=48:
            raise ValueError("一次最多 48 组独立实验，请按工作点分批")
        code=name(test["id"],"实验名")
        if code.casefold() in unique:
            raise ValueError("实验名不能重复")
        unique.add(code.casefold())
        out=Path(root)/f"test-{index+1:02d}-{code}"
        out.mkdir()
        try:
            netlist,spec,models,coverage=compile_test(graph,test,model_dir)
        except (OSError,ValueError,KeyError,TypeError,UnicodeError) as error:
            reports.append({"id":code,"status":"needs_evidence","error":str(error)})
            continue
        deck=out/spec["netlist"]
        deck.write_text(netlist,encoding="ascii",newline="\n")
        path=out/"input.json"
        path.write_text(json.dumps(spec,ensure_ascii=False,indent=2),encoding="utf-8")
        for entry in models.values():
            copied=out/entry["file"]
            shutil.copyfile(Path(model_dir)/entry["file"],copied)
            if digest(copied)!=entry["sha256"]:
                raise ValueError("仿真准备期间模型文件发生变化")
        result={"id":code,"test_sha256":fingerprint(test),"graph_sha256":graph["snapshot"],
                "deck_sha256":digest(deck),"models":coverage,"directory":out.name,
                "status":"prepared","measurements":{}}
        if executable:
            started=time.monotonic()
            receipt=run_spice.run(path,out/"native",str(executable),60)
            (out/"evidence.json").write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding="utf-8")
            native=receipt["native"]
            result.update(seconds=round(time.monotonic()-started,3),version=native.get("engine_version"),
                          status=receipt["verification_status"] if receipt["execution_status"]=="completed" else "needs_evidence",
                          measurements=native["measurements"],warnings=native.get("diagnostic_warnings",[]))
            if "error" in native:
                result["error"]=native["error"]
            # 某些 ngspice 版本的自动向量发现对 vdb/vm 发出提示。保留真实日志，
            # 仅有完整测量，且与从物理图独立列方程的数值一致时，才允许采用该点。
            if test.get("mode")=="ac" and result["measurements"]:
                import ac_crosscheck
                try:
                    independent=ac_crosscheck.compare(graph,test,result["measurements"])
                    result["ac_check"]=independent
                    if any(not x["agrees"] or not x["within"] for x in independent):
                        result["status"]="fail"
                except (ValueError,KeyError,ArithmeticError,TypeError) as exc:
                    result["crosscheck_gap"]=str(exc)
                    if result["status"]=="pass" and result["warnings"]:
                        result["status"]="needs_evidence"
            if result["status"]=="pass" and result["warnings"] and (
                    not result.get("ac_check") or any(not re.fullmatch(
                    r"Warning: can't parse 'v[dm]': ignored",w) for w in result["warnings"])):
                result["status"]="needs_evidence"
            if graph.get("channels") and result["status"]=="pass":
                from port_experiments import settling_report
                compared=settling_report(test,result)
                if compared:
                    result["settling"]=compared
                    if compared["status"]!="pass":
                        result["status"]=compared["status"]
                if test.get("mode")=="ac" and not result.get("ac_check"):
                    result["status"]="needs_evidence"
            inverse_step_check=(graph.get("channels") and test.get("mode","tran")=="tran"
                                and test.get("condition",{}).get("post_settle"))
            if (mixed_fast_transient(graph,test) or inverse_step_check) and result["status"]=="pass":
                # Gear can damp fast events. Reconstruct the same experiment at half the
                # time step without changing the drive, tolerances, windows or limits.
                fine={**test,"step":test["step"]/2}
                folder=out/"half-step"
                folder.mkdir()
                refined,limits,_,_=compile_test(graph,fine,model_dir)
                (folder/limits["netlist"]).write_text(refined,encoding="ascii",newline="\n")
                for entry in models.values():
                    shutil.copyfile(out/entry["file"],folder/entry["file"])
                    if digest(folder/entry["file"])!=entry["sha256"]:
                        raise ValueError("复算时模型文件发生变化")
                fine_input=folder/"input.json"
                fine_input.write_text(json.dumps(limits,ensure_ascii=False,indent=2),encoding="utf8")
                repeat=run_spice.run(fine_input,folder/"native",str(executable),60)
                (folder/"evidence.json").write_text(json.dumps(repeat,ensure_ascii=False,indent=2),encoding="utf8")
                other=repeat["native"].get("measurements",{})
                deltas={}
                valid=(repeat["verification_status"]=="pass" and repeat["execution_status"]=="completed"
                       and not repeat["native"].get("diagnostic_warnings") and set(other)==set(result["measurements"]))
                for key,value in result["measurements"].items():
                    if key in other:
                        delta=abs(float(other[key]["value"])-float(value["value"]))
                        deltas[key]=delta
                        floor=1e-5 if value["unit"]=="V" else 1e-12
                        valid=valid and delta<=max(floor,.002*abs(float(value["value"])))
                if valid and inverse_step_check:
                    second=settling_report(test,{"measurements":other})
                    valid=bool(second and second["status"]=="pass")
                    result["settling_repeat"]=second
                result["time_step_check"]={"solver":"gear2" if models or mixed_fast_transient(graph,test) else "default","status":"consistent" if valid else "review",
                                  "step":test["step"],"repeat_step":fine["step"],"deltas":deltas,
                                  "scope":"步长敏感性检查，不证明现实边沿或相位裕量。"}
                if not valid:
                    result["status"]="fail" if repeat["verification_status"]=="fail" else "needs_evidence"
        reports.append(result)
    return reports
