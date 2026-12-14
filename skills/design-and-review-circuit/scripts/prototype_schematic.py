"""从已复算的电路候选产生独立原理图。只画确定接法，接口号是模型边界，禁止投产。"""
from collections import defaultdict
import csv
import json
from pathlib import Path
import uuid


def part(symbol, value, *pins):
    return {"device":"Study:"+symbol, "value":value, "footprint":"",
            "pins":{str(i+1):net for i,net in enumerate(pins)}}


def graph(study, selection):
    p=study["inputs"]
    selected=study["candidates"][selection]
    if selected["screen"]!="inside":
        raise ValueError("该候选未通过当前模型筛查，先调整参数")
    model=study["model"]
    if model=="adc-chain":
        topology=selected["details"]["topology"]
        buffered=topology=="buffered_rc"
        components={
            "J1":part("INPUT","FRONT END","/VANA","/VIN","/AGND"),
            "J2":part("OUTPUT","TO ADC","/ADC_IN","/AGND"),
            "R1":part("R",f'{p["r"]:.12g}R',"/VIN","/SENSE" if buffered else "/FB"),
            "C1":part("C",f'{p["c"]:.12g}nF',"/SENSE","/AGND"),
            "U1":part("BUFFER","UNITY BUF","/DRIVE","/DRIVE","/SENSE","/AGND","/VANA"),
            "R3":part("R",f'{p["iso"]:.12g}R',"/DRIVE","/ADC_IN"),
            "C3":part("C",f'{p["cap"]:.12g}pF MAX EQ',"/ADC_IN","/AGND"),
        }
        if not buffered:
            ratio=2 if topology=="sk_ratio2" else 1
            components["R2"]=part("R",f'{p["r"]:.12g}R',"/FB","/SENSE")
            components["C2"]=part("CH",f'{p["c"]*ratio:.12g}nF',"/FB","/DRIVE")
        constraints=["J1/J2 为逻辑端口，U1 为单位增益功能模型，抽象引脚不能直接建封装。",
                     "C3 表示采样端等效电容上界，不是选定的 BOM 容值。每通道前置滤波持续工作。",
                     "多路切换位置及片内开关另核。真实运放、基准、旁路与保护待设计。"]
    elif model=="bus-corners":
        topology="parallel_pullups" if p["parallel"] else "pullups"
        components={
            "J1":part("MASTER","CONTROLLER","/VPU","/SCL","/SDA","/GND"),
            "J2":part("TARGET","TARGET","/VPU","/SCL","/SDA","/GND"),
            "R1":part("RV",f'{p["ohm"]:.12g}R',"/VPU","/SCL"),
            "R2":part("RV",f'{p["ohm"]:.12g}R',"/VPU","/SDA"),
        }
        if p["parallel"]:
            components.update({
                "R3":part("RV",f'{p["parallel"]:.12g}R EXT',"/VPU","/SCL"),
                "R4":part("RV",f'{p["parallel"]:.12g}R EXT',"/VPU","/SDA")})
        constraints=["J1/J2 为同域双线接口边界，针序仅供本图映射，不是器件物理针序。",
                     "EXT 表示已存在的上拉，不应重复采购。每根线的电容及最弱灌电流须独立核实。"]
    else:
        raise ValueError("当前可转原理图的完整工作单为 adc-chain、bus-corners")
    return {"schema":"hardware-study-circuit-v1","snapshot":study["snapshot"],"model":model,
            "candidate":selected["choice"],"topology":topology,"input_kind":study["input_kind"],
            "components":components,"constraints":constraints,"ready_for_fabrication":False}


def validate_choice(study, choice):
    passed=[i for i,row in enumerate(study["candidates"]) if row["screen"]=="inside"]
    if choice is None:
        if len(passed)!=1:
            raise ValueError("需有唯一通过计算的候选，多个通过时用 --choice 明确选择候选原名")
        return passed[0]
    for i in passed:
        if study["candidates"][i]["choice"]==choice:
            return i
    raise ValueError("--choice 没有命中通过模型筛查的候选")


def diagram_layout(topology):
    # 坐标为 100 mil 网格的倍数。分离功能接线定义与版面，以原生网表检查落图。
    bus=topology in ("pullups","parallel_pullups")
    if bus:
        positions={"J1":(18,33),"J2":(86,33),"R1":(34,26),"R2":(50,26)}
        lines=[[(23,21),(34,21),(50,21),(81,21)],[(23,29),(34,29),(81,29)],
               [(23,37),(50,37),(81,37)],[(23,45),(81,45)],[(34,21),(34,23)],
               [(50,21),(50,23)],[(50,29),(50,37)]]
        dots=[(34,21),(34,29),(50,21),(50,37)]
        if topology=="parallel_pullups":
            positions.update(R3=(63,26),R4=(72,26))
            lines[0][3:3]=[(63,21),(72,21)]
            lines[1][2:2]=[(63,29)]
            lines[2][2:2]=[(72,37)]
            lines.extend([[(63,21),(63,23)],[(72,21),(72,23)],[(72,29),(72,37)]])
            dots.extend([(63,21),(72,21),(63,29),(72,37)])
        labels=[("VPU",25,21),("SCL",25,29),("SDA",25,37),("GND",25,45)]
    else:
        positions={"J1":(13,28),"J2":(92,32),"R1":(24,28),"C1":(43,37),
                   "U1":(52,30),"R3":(68,30),"C3":(77,37)}
        lines=[[(18,28),(21,28)],[(43,28),(47,28)],[(43,28),(43,34)],[(43,40),(43,45)],
               [(18,32),(18,45),(43,45),(77,45),(87,45),(87,34)],
               [(57,30),(60,30),(65,30)],[(71,30),(77,30),(87,30)],
               [(77,30),(77,34)],[(77,40),(77,45)],[(47,32),(46,32),(46,41),(60,41),(60,30)],
               [(18,24),(18,21),(20,21)],[(52,25),(52,22)],[(52,35),(52,38)]]
        labels=[("VIN",18,28),("SENSE",43,28),("VANA",20,21),("VANA",52,22),
                ("DRIVE",60,30),("ADC_IN",78,30),("AGND",22,45),("AGND",52,38)]
        dots=[(43,28),(43,45),(77,45),(60,30),(77,30)]
        if topology=="buffered_rc":
            lines.append([(27,28),(43,28)])
        else:
            positions.update(R2=(37,28),C2=(45,16))
            lines.extend([[(27,28),(31,28),(34,28)],[(40,28),(43,28)],
                          [(31,28),(31,16),(42,16)],[(48,16),(60,16),(60,30)]])
            labels.append(("FB",31,28))
            dots.append((31,28))
    return positions,lines,labels,dots


def mm(grid):
    return f"{2.54*grid:.4f}".rstrip("0").rstrip(".")


def xy(a,b):
    return mm(a)+" "+mm(b)


def uid(text):
    return str(uuid.uuid5(uuid.NAMESPACE_URL,"hardware-study/"+text))


def symbol(key, prefix):
    """只读元件库，所有输出引脚为抽象被动边界，不声称执行过电气模型匹配。"""
    effect='(effects (font (size 1.27 1.27)))'
    style='(stroke (width 0.3) (type default)) (fill (type none))'
    def poly(pts):
        return '(polyline (pts '+' '.join(f'(xy {xy(x,y)})' for x,y in pts)+') '+style+')'
    def rect(x1,y1,x2,y2):
        return f'(rectangle (start {xy(x1,y1)}) (end {xy(x2,y2)}) {style})'
    def pin(x,y,angle,length,kind="passive"):
        return (x,y,angle,length,kind)
    if key in ("R","RV","C","CH"):
        vertical=key in ("RV","C")
        pins=[pin(0,3,270,1.5),pin(0,-3,90,1.5)] if vertical else [pin(-3,0,0,1.5),pin(3,0,180,1.5)]
        if key in ("R","RV"):
            shape=rect(-0.55,1.5,0.55,-1.5) if vertical else rect(-1.5,0.55,1.5,-0.55)
        else:
            shape=""
            for sign in (1,-1):
                points=[(0,1.5*sign),(0,0.28*sign)]
                plate=[(-1.1,0.28*sign),(1.1,0.28*sign)]
                for vec in [points,plate]:
                    shape+=poly(vec if vertical else [(y,x)for x,y in vec])
    elif key=="BUFFER":
        pins=[pin(5,0,180,2),pin(-5,-2,0,2),pin(-5,2,0,2),pin(0,-5,90,3.5),pin(0,5,270,3.5)]
        shape=poly([(-3,3),(-3,-3),(3,0),(-3,3)])
        shape+=poly([(-2.7,2),(-1.9,2)])+poly([(-2.3,1.6),(-2.3,2.4)])+poly([(-2.7,-2),(-1.9,-2)])
    else:
        sign=1 if key in ("MASTER","INPUT") else -1
        ys={"INPUT":[4,0,-4],"OUTPUT":[2,-2],"MASTER":[12,4,-4,-12],"TARGET":[12,4,-4,-12]}[key]
        pins=[pin(5*sign,y,180 if sign==1 else 0,2) for y in ys]
        shape=rect(-3,max(ys)+1.5,3,min(ys)-1.5)
        for i,y in enumerate(ys,1):
            shape+=f'(text "{i}" (at {xy(sign*2,y)} 0) {effect})'
    raw=''.join(f'(pin {kind} line (at {xy(x,y)} {angle}) (length {mm(length)}) (name "~" {effect}) '
                f'(number "{i}" {effect}))' for i,(x,y,angle,length,kind) in enumerate(pins,1))
    return (f'(pin_names (hide yes)) (pin_numbers (hide yes)) (in_bom yes) (on_board yes) '
            f'(property "Reference" "{prefix}" (at 0 0 0) {effect}) '
            f'(property "Value" "{key}" (at 0 0 0) {effect}) '
            f'(symbol "{key}_0_1" {shape}) (symbol "{key}_1_1" {raw})')


def native_text(design):
    parts=design["components"]
    positions,lines,labels,dots=diagram_layout(design["topology"])
    if set(positions)!=set(parts):
        raise ValueError("器件与图纸坐标集不一致")
    symbols={}
    root=uid("sheet/"+design["topology"])
    symbols_on_sheet=[]
    for ref,partdata in parts.items():
        name=partdata["device"]
        key=name.split(":")[1]
        symbols[key]=symbol(key,ref[0])
        x,y=positions[ref]
        dx,dy={"R":(0,-2.6),"CH":(0,-3.2),"C":(-3.4 if ref=="C1" else 5.2,0),"RV":(3.5,0),
               "MASTER":(0,-16),"TARGET":(0,-16),"BUFFER":(4.8,3.4),
               "INPUT":(0,-8),"OUTPUT":(0,-6)}[key]
        effect="(effects (font (size 1.27 1.27)))"
        value=json.dumps(partdata["value"])
        links=" ".join(f'(pin "{pin}" (uuid "{uid(ref+":"+pin)}"))' for pin in partdata["pins"])
        symbols_on_sheet.append(
            f'(symbol (lib_id "{name}") (at {xy(x,y)} 0) (unit 1) (in_bom yes) (on_board yes) (dnp no) '
            f'(uuid "{uid(ref)}") (property "Reference" "{ref}" (at {xy(x+dx,y+dy)} 0) {effect}) '
            f'(property "Value" {value} (at {xy(x+dx,y+dy+0.85)} 0) {effect}) {links} '
            f'(instances (project "study" (path "/{root}" (reference "{ref}") (unit 1)))))')
    definitions=" ".join(f'(symbol "Study:{key}" {body})' for key,body in symbols.items())
    lines_out=[f'(kicad_sch (version 20250114) (generator "eeschema") (uuid "{root}") (paper "A4")',
               '(title_block (title "Engineering study / concept only") (rev "DRAFT") (comment 1 "Not for production"))',
               '(lib_symbols '+definitions+')',*symbols_on_sheet]
    for route in lines:
        for start,stop in zip(route,route[1:]):
            if start[0]!=stop[0] and start[1]!=stop[1]:
                raise ValueError("不允许斜线连接")
            lines_out.append(f'(wire (pts (xy {xy(*start)}) (xy {xy(*stop)})) (stroke (width 0) (type default)) '
                             f'(uuid "{uid(str((start,stop)))}"))')
    for x,y in dots:
        lines_out.append(f'(junction (at {xy(x,y)}) (diameter 0) (color 0 0 0 0) (uuid "{uid("j"+str((x,y)))}"))')
    for name,x,y in labels:
        lines_out.append(f'(label "{name}" (at {xy(x,y)} 0) (effects (font (size 1.27 1.27)) '
                         f'(justify left bottom)) (uuid "{uid(name+str((x,y)))}"))')
    title="示例工况" if design["input_kind"]=="example" else "给定工况"
    title+=("  /  SAR 信号调理" if design["model"]=="adc-chain" else "  /  双线开漏总线")
    for i,(y,s) in enumerate([(8,title),(53,"功能样图   /   器件、物理引脚和封装待定，禁止用于生产。"),
                              (56,design["constraints"][0]),(59,design["constraints"][1]),
                              (62,"输入指纹  "+design["snapshot"])]):
        size=2.3 if i==0 else 1.37
        lines_out.append(f'(text {json.dumps(s,ensure_ascii=False)} (exclude_from_sim no) (at {xy(11,y)} 0) '
                         f'(effects (font (size {size} {size})) (justify left bottom)) (uuid "{uid("note"+str(i))}"))')
    lines_out.append('(sheet_instances (path "/" (page "1"))))')
    lib='(kicad_symbol_lib (version 20241209) (generator "kicad_symbol_editor")\n'
    lib+='\n'.join(f'(symbol "{key}" {body})' for key,body in symbols.items())+')'
    return '\n'.join(lines_out)+'\n',lib+'\n'


def write_files(out, design):
    sch,lib=native_text(design)
    contents={"study.kicad_sch":sch, "Study.kicad_sym":lib,
              "study.kicad_pro":'{"meta":{"filename":"study.kicad_pro","version":1}}\n',
              "sym-lib-table":'(sym_lib_table (version 7) (lib (name "Study")(type "KiCad")'
                              '(uri "'+chr(36)+'{KIPRJMOD}/Study.kicad_sym")(options "")(descr "Concept only")))\n',
              "connectivity.json":json.dumps(design,ensure_ascii=False,indent=2)}
    for name,body in contents.items():
        with (out/name).open("x",encoding="utf8",newline="\n") as stream:
            stream.write(body)
    with (out/"design-values.csv").open("x",encoding="utf-8-sig",newline="") as stream:
        writer=csv.writer(stream)
        writer.writerow(["位号","模型值","网络与逻辑脚","工艺状态"])
        for ref,item in design["components"].items():
            writer.writerow([ref,item["value"]," ".join(n+":"+v for n,v in item["pins"].items()),
                             "模型等效量" if ref in ("J1","J2","U1","C3") or "EXT" in item["value"] else "参数候选，未选物料"])


def expected_graph(design):
    graph={"components":{},"nets":{},"pins":{}}
    for ref,row in design["components"].items():
        graph["components"][(ref,)]=dict(value=row["value"],footprint=row["footprint"],
                                         device=row["device"],sheet_path="/")
        for pin,net in row["pins"].items():
            graph["pins"][ref,pin]={"net":net,"no_connect":False}
            graph["nets"][(net,)]={}
    return graph
