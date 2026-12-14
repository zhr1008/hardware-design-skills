"""由滤波工况合成理想电路网表，沿已有 spice-run 取证，与解析结果逐项对照。"""
import argparse
from itertools import product
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import design_studies
from engineering_work import unpack

TOOL = Path(__file__).with_name("hardware_tool.py")


def experiment(inputs):
    p = SimpleNamespace(**inputs)
    # 独立生成实连网络。C1 接地，C2 从电阻中点回到跟随器输出，VCVS 代表理想跟随器。
    lines = ["Passive RC vs two Sallen-Key connections", "Vsrc vi 0 DC 0 AC 1", ".save all"]
    specs = {}
    for t in range(3):
        for n, corners in enumerate(product((-1,1),repeat=2 if t==0 else 4)):
            a,b,c,d = corners if t else (corners[0],1,corners[1],1)
            key=f"t{t}v{n}"
            x,y = (p.r*(1+s*p.rtol/100) for s in (a,b))
            w,z = (p.c*1e-9*(1+s*p.ctol/100) for s in (c,d))
            out = "o"+key
            if t==0:
                lines += [f"R{key} vi {out} {x:.14g}", f"C{key} {out} 0 {w:.14g}"]
            else:
                lines += [f"Ra{key} vi a{key} {x:.14g}", f"Rb{key} a{key} b{key} {y:.14g}",
                          f"Ca{key} b{key} 0 {w:.14g}", f"Cb{key} a{key} {out} {z*t:.14g}",
                          f"E{key} {out} 0 b{key} 0 1"]
            for label,freq in [("lo",p.pass_hz),("hi",p.stop_hz)]:
                name=key+label
                lines.append(f".measure ac {name} FIND vdb({out}) AT={freq:.14g}")
                specs[name] = ({"unit":"dB","min":-p.loss,"max":p.loss} if label=="lo"
                               else {"unit":"dB","max":-p.atten})
    lines.extend([f".ac lin 3 {p.pass_hz:.14g} {p.stop_hz:.14g}",".end",""])
    return "\n".join(lines), {"schema":"hardware-spice-input-v1","netlist":"filter.cir",
                              "model_files":[],"measurements":specs}


def execute(out, values, example, cli):
    study=design_studies.run("filter",values,example=example)
    if study["missing"]:
        raise ValueError("缺少参数：" + ", ".join(study["missing"]))
    deck,spec=experiment(study["inputs"])
    out.mkdir(exist_ok=False)
    (out/"filter.cir").write_text(deck,encoding="ascii")
    (out/"input.json").write_text(json.dumps(spec,indent=2),encoding="utf-8")
    (out/"study.json").write_text(json.dumps(study,ensure_ascii=False,indent=2),encoding="utf-8")
    cmd=[sys.executable,"-B","-X","utf8",str(TOOL),"spice-run",str(out/"input.json"),
         "--output-dir",str(out/"native")]
    if cli:
        cmd.extend(["--ngspice-cli",str(cli)])
    proc=subprocess.run(cmd,capture_output=True,encoding="utf-8",timeout=150)
    evidence=out/"native/evidence.json"
    if proc.returncode not in (0,1) or not evidence.is_file():
        raise ValueError((proc.stderr or proc.stdout)[-600:] or "仿真回执缺失")
    native=json.loads(evidence.read_text(encoding="utf-8"))
    measurements=native["native"]["measurements"]
    if set(measurements)!=set(spec["measurements"]) or any(x.get("status") not in ("pass","fail") for x in measurements.values()):
        raise ValueError("原生量测不全")
    comparisons=[]
    for t,expected in enumerate(study["candidates"]):
        pairs={k:v for k,v in measurements.items() if k.startswith("t"+str(t)+"v")}
        low=max(abs(float(v["value"])) for k,v in pairs.items() if k.endswith("lo"))
        high=min(-float(v["value"]) for k,v in pairs.items() if k.endswith("hi"))
        delta=max(abs(low-expected["pass_deviation_db"]),abs(high-expected["stop_db"]))
        screen="inside" if all(v["status"]=="pass" for v in pairs.values()) else "outside"
        comparisons.append({"choice":expected["choice"],"ngspice_pass_deviation_db":low,
                            "ngspice_stop_db":high,"max_difference_db":delta,"screen":screen,
                            "agrees":delta<=0.001 and screen==expected["screen"]})
    result={"snapshot":study["snapshot"],"input_kind":study["input_kind"],"measurements":len(measurements),
            "native_all_candidates":native["verification_status"],"comparison":comparisons,
            "agreement":all(r["agrees"] for r in comparisons),
            "scope":"两频点、元件顶点和理想缓冲。原生 fail 保留落选拓扑，不等于计算器失配。不是实板验收。"}
    (out/"comparison.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir",type=Path,required=True)
    parser.add_argument("--value",action="append",default=[])
    parser.add_argument("--example",action="store_true")
    parser.add_argument("--ngspice-cli",type=Path)
    args=parser.parse_args()
    try:
        results=execute(args.output_dir,unpack(args.value),args.example,args.ngspice_cli)
    except (ValueError,TypeError,OSError,KeyError,ArithmeticError,subprocess.TimeoutExpired) as exc:
        parser.exit(2,f"{exc}\n")
    print(json.dumps(results,ensure_ascii=False,indent=2))
    raise SystemExit(0 if results["agreement"] else 1)
