"""Prepare a design brief from behavior and approved physical primitives, without a module search."""
from copy import deepcopy
import json
import math
from pathlib import Path

import design_graph as wire
import port_synthesis as analog
import synthesize


def land(key,mpn,card):
    # Pin 1 left at the top in the component view. No angles inferred from a model name.
    n=card["n"]
    if n<4 or n%2:
        raise ValueError("仅支持经确认的对称双列焊盘")
    rows=n//2
    pads={}
    for i in range(n):
        side=-1 if i<rows else 1
        y=((i if side<0 else n-i-1)-(rows-1)/2)*card["pitch_mm"]
        pads[str(i+1)]={"x":side*card["columns_mm"]/2,"y":round(y,6),
                        "width":card["w_mm"],"height":card["h_mm"]}
    return {"mpn":mpn,"source":card["source"],"pads":pads}


def expand(request):
    """A target contains no circuits. Every generated interface choice is explicit in the brief."""
    if request.get("schema")=="hardware-brief-v1":
        wire.validate_brief(request)
        if "behavior" not in request:
            raise ValueError("仅为端口行为推导拓扑，已知连接或功能块直接走 realize")
        return deepcopy(request)
    if request.get("schema")!="hardware-target-v1":
        raise ValueError("需要 hardware-target-v1 或含 behavior 的 hardware-brief-v1")
    wire.check_fields(request,{"schema","id","revision","variant","intent","input_kind","behavior",
                      "stock","ports","board","bench_headers","assumptions","requirements"},"target")
    brief=deepcopy(request)
    bench=brief.pop("bench_headers",False)
    brief["schema"]="hardware-brief-v1"
    b=brief["behavior"]
    if not isinstance(b,dict) or type(bench)is not bool or bool(brief.get("ports"))==bench:
        raise ValueError("请指定实际 ports，或明确 bench_headers=true 使用试验排针，不能同时指定")
    profiles=analog.laws()
    logic=b.get("domain")=="logic"
    if logic:
        options={k:v for k,v in profiles["logic_devices"].items()
                 if v["supply_v"]==b["vcc_v"] and v["operation"]=="nand2"}
        power=b["rail"]
    else:
        analog.matrix(b)
        power=b.get("supply",{}).get("net")
        options={k:v for k,v in profiles["device_limits"].items()
                 if power and math.isclose(v["characterized_at_v"],b["supply"]["v"])}
    if power:
        if logic and "technology" in b:
            options={k:v for k,v in options.items() if k==b["technology"]}
        if not options:
            raise ValueError("技术库缺对应电源工况和原厂引脚，需另核器件、模型与封装")
        for i,(mpn,d) in enumerate(options.items(),1):
            key=d["package_key"]
            spec=land(key,mpn,profiles["footprints"][key])
            packages=brief.setdefault("packages",{})
            if key in packages and packages[key]!=spec:
                raise ValueError("相同封装键有不同的图纸依据，需拆分后确认")
            packages[key]=spec
            if logic:
                if len(options)!=1:
                    raise ValueError("存在多个技术库，请明确 logic 的 technology 以免混淆品牌")
                b["technology"]=mpn
            else:
                brief.setdefault("devices",{})["op"+str(i)]={
                    "kind":"IC","mpn":mpn,"package":key,"source":d["origin"],"names":d["names"],
                    "models":[{**d["primitive"],"mpn":mpn,"order":order}for order in d["model_units"]]}
    if bench:
        # Explicit opt-in only. Generated pinouts must never silently replace a harness contract.
        out={}
        def pair(label,keys):
            for i in range(0,len(keys),2):
                pins=["GND"]
                for k in keys[i:i+2]:
                    pins.extend([k,"GND"])
                port={"value":label+str(1+i//2),"pins":pins,"purpose":"试验排针，需核机械方向和配线"}
                if power in pins:
                    port["pin_roles"]={str(1+pins.index(power)):"power_out",str(len(pins)):"power_out"}
                out["J"+str(len(out)+1)]=port
        pair("IN",list(b["inputs"]))
        pair("OUT",list(b["outputs"]))
        if power:
            pair("PWR",[power])
        brief["ports"]=out
        brief.setdefault("assumptions",[]).append("试验接头按输入、输出、电源分组，每两个信号最多一排。正式项目按实际对接关系重验。")
    wire.validate_brief(brief)
    return brief


def infer(args,flow):
    """Quick projection. Never treats a symbolic candidate as a validated project."""
    raw=flow.read(flow.file(args.target))
    if not isinstance(raw,dict):
        raise ValueError("端口目标需要对象")
    try:
        brief=expand(raw)
        choices,exploration=synthesize.plan(brief)
    except analog.Infeasible as exc:
        return {"status":"rejected","message":str(exc),"witness":exc.witness},1
    except (AttributeError,IndexError,TypeError) as exc:
        raise ValueError("端口行为、器件或模型结构不完整") from exc
    report=exploration[0]
    result={"schema":"hardware-inference-v1","input_sha256":wire.fingerprint(raw),
            "brief_sha256":wire.fingerprint(brief),"examined":report["examined"],"surviving":len(choices),
            "scope":"只进行拓扑和初步数值筛选。原文核验、选料、模型、图纸与实板均未在这一步完成。"}
    if not choices:
        return dict(result,status="needs_evidence",search=report),2
    best,=choices[0]
    g=synthesize.realize(brief,(best,))
    result.update(status="proposed",function=best["function"],topology=best["topology"],
                  mapping=best.get("target",best.get("connections")),units=len(g["parts"]),
                  settings=best["settings"],confirm=best.get("confirm",[]),
                  variants=list(dict.fromkeys(c[0]["topology"] for c in choices))[:8])
    if "arrival" in report:
        result["arrival"]=report["arrival"]
    if args.save_brief:
        out=Path(args.save_brief)
        if out.suffix.lower()!=".json" or out.is_symlink():
            raise ValueError("只允许新建 JSON 输入")
        with out.open("x",encoding="utf-8",newline="\n")as f:
            json.dump(brief,f,ensure_ascii=False,indent=2,allow_nan=False)
            f.write("\n")
        result["brief_file"]=str(out)
        result["brief_file_sha256"]=wire.digest(out)
    return result,0
