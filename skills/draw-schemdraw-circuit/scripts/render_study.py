"""导出由明确电路工作单生成的绘图程序、矢量图与检查图。"""
from pathlib import Path
import os
import subprocess
import sys


def export(out,design):
    folder=Path(__file__).resolve().parent
    program=out/"draw.py"
    values={k:v["value"] for k,v in design["components"].items()}
    if design["model"]=="adc-chain":
        prompt=("按输入端在左、ADC 在右的方向，绘制各通道独立前置调理、单位增益缓冲和 ADC 输入驱动。"
                "接地电容为 C1，C2 若存在则从 R1 与 R2 中点返回输出。C3 是采样端等效上限。")
    else:
        prompt=("绘制同电压域控制端与从设备的 SCL、SDA、VPU 和 GND，逐根标上拉的阻值。"
                "EXT 若存在只代表远端已经装配的上拉，交叉无实点不连接。")
    prompt+=" ".join(f"{ref}={val}" for ref,val in values.items())
    template=(folder/"study_diagram.py.in").read_text(encoding="utf8")
    body=template.replace("STUDY_PROMPT",prompt).replace("STUDY_VALUES",repr(values)).replace(
        "STUDY_MODE",repr(design["input_kind"])).replace("STUDY_TOPOLOGY",repr(design["topology"]))
    with program.open("x",encoding="utf-8",newline="\n") as stream:
        stream.write(body)
    svg=out/"diagram.svg"
    png=out/"diagram.png"
    env={**os.environ,"MPLBACKEND":"Agg"}
    for cmd in [[program,svg],[program,png],[folder/"validate_diagram.py","--source",program,svg,png]]:
        done=subprocess.run([sys.executable,"-I","-B","-X","utf8",*map(str,cmd)],
                            capture_output=True,encoding="utf8",env=env,timeout=80,
                            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        if done.returncode:
            raise ValueError((done.stderr or done.stdout)[-440:])
    return {"status":"pass","trace":done.stdout.strip().splitlines(),"scope":"绘图脚本及格式。接法按原生网络和原件复核。"}
