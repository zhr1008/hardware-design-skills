"""Editable KiCad schematics and project-local libraries derived from a physical pin graph."""
from collections import defaultdict
import json
import math
from pathlib import Path
import re
import uuid

from design_graph import digest, fingerprint, verify_graph
import graph_drawing
import land_patterns


def uid(key):
    return str(uuid.uuid5(uuid.NAMESPACE_URL,"hardware-pin-graph-v1/"+str(key)))


def q(text):
    return json.dumps(str(text),ensure_ascii=False)


def xy(x,y):
    return f"{x*2.54:.5f} {y*2.54:.5f}"


def effect(size=1.27,hidden=False,justify=""):
    return (f'(effects (font (size {size} {size}))'+(' (hide yes)' if hidden else '')+
            (' (justify '+justify+')' if justify else '')+')')


def footprint_id(record):
    return "Local:"+record["library_key"] if record["library_key"] else ""


def symbol_graphic(unit):
    style='(stroke (width 0.254) (type default)) (fill (type none))'
    def line(*points):
        return '(polyline (pts '+' '.join(f'(xy {xy(x,-y)})' for x,y in points)+') '+style+')'
    def rect(x,y,dx,dy):
        return f'(rectangle (start {xy(x,-y)}) (end {xy(dx,-dy)}) {style})'
    def text(x,y,t):
        return f'(text {q(t)} (at {xy(x,-y)} 0) {effect(1.2)})'
    kind=unit["shape"]
    if kind in ("R","C","L"):
        def path(*points):
            return line(*([(b,a) for a,b in points] if unit["vertical"] else points))
        if kind=="R":
            return path((-1.5,-.54),(1.5,-.54),(1.5,.54),(-1.5,.54),(-1.5,-.54))
        if kind=="C":
            return ''.join(path((s*1.5,0),(s*.26,0))+path((s*.26,-1),(s*.26,1)) for s in (-1,1))
        return path(*[(i/4-1.5,-[0,.55,.7,.55][i%4]) for i in range(13)])
    if kind in ("D","LED"):
        body=line((-1.5,0),(-.8,0),(-.8,-.9),(.8,0),(-.8,.9),(-.8,0))
        body+=line((.8,-.9),(.8,.9))+line((.8,0),(1.5,0))
        if kind=="LED":
            for dx in (-.5,.3):
                body+=line((dx,-.85),(dx+.8,-1.7),(dx+.8,-1.3))+line((dx+.8,-1.7),(dx+.42,-1.7))
        return body
    if kind=="nand2":
        arc=[(2*math.cos(j*math.pi/16),2*math.sin(j*math.pi/16))for j in range(-8,9)]
        return (line((0,2),(-3,2),(-3,-2),*arc)
                +f'(circle (center {xy(2.5,0)}) (radius 1.27) {style})')
    if kind=="amp":
        return (line((-3,-1),(-3,5),(3,2),(-3,-1))+line((-2.6,0),(-1.8,0))+
                line((-2.2,-.4),(-2.2,.4))+line((-2.6,4),(-1.8,4)))
    if kind=="supply":
        return rect(-1.5,-1.5,1.5,1.5)+text(0,-.75,"V+")+text(0,.75,"V-")
    if kind in ("inverter","buffer"):
        shape=line((-3,-3),(-3,3),(2,0),(-3,-3))
        shape+=line((-1,-2),(-1,-1.8))+line((-1,2),(-1,1.8))
        if len(unit["pins"])>4:
            shape+=text(-2.48,1.83,"NC")
        if kind=="inverter":
            shape+=f'(circle (center {xy(2.5,0)}) (radius 1.27) {style})'
        else:
            shape+=line((2,0),(3,0))
        return shape
    w=unit["width"]
    h=unit["extent"]+1
    shape=rect(-w,-h,w,h)
    if kind=="header":
        shape+=''.join(rect(-.9,y-.33,w,y+.33) for _,y,_ in unit["pins"].values())
    return shape


def symbol_definition(key,ref,item,units,pattern):
    fields=(f'(property "Reference" {q(re.match("[A-Z]+",ref)[0])} (at 0 5.08 0) {effect()}) '
            f'(property "Value" {q(key)} (at 0 -5.08 0) {effect()}) '
            f'(property "Footprint" {q(footprint_id(pattern))} (at 0 0 0) {effect(hidden=True)})')
    visible=units[0]["shape"]=="part"
    labels='(pin_names (offset 1.016)'+('' if visible else ' (hide yes)')+')'
    forms=[]
    for index,unit in enumerate(units,1):
        pins=[]
        for num,(x,y,angle) in unit["pins"].items():
            title=item["names"][num]
            role=item.get("pin_roles",{}).get(num,"passive")
            if role=="unconnected":
                role="no_connect"
            if role=="passive" and unit["shape"] in ("amp","inverter","buffer"):
                a,b=unit["flow"]
                if num==a or num==unit.get("feedback"):
                    role="input"
                elif num==b:
                    role="output"
            length=1.5 if unit["shape"] in ("R","C","D","LED","L","supply") else 2
            if unit["shape"] in ("inverter","buffer") and angle in (90,270):
                length=3
            pins.append(f'(pin {role} line (at {xy(x,-y)} {(-angle)%360}) (length {length*2.54:.4f}) '
                        f'(name {q(title)} {effect(1.1)}) (number {q(num)} {effect(1.04)}))')
        forms.append(f'(symbol "{key}_{index}_1" {symbol_graphic(unit)} '+" ".join(pins)+')')
    return ' '.join([labels,'(in_bom yes) (on_board yes)',fields,*forms])


def symbol_key(item,units,record):
    signature=[item["names"],item.get("pin_roles"),units,record["library_key"],item.get("mpn")]
    return item["kind"]+"_"+fingerprint(signature)[:10]


def files(graph,patterns):
    diagram=graph_drawing.layout(graph)
    sheet=uid(graph["snapshot"]+"/root")
    library={}
    naming={}
    height=diagram["height"]*2.54
    width=diagram["width"]*2.54
    paper=next(((label,w,h) for label,w,h in (("A4",297,210),("A3",420,297),("A2",594,420),
                ("A1",841,594),("A0",1189,841)) if width<=w and height<=h),None)
    if not paper:
        raise ValueError("布局超出 A0，按接口拆成多页后分别回读")
    project=graph["project"]
    title=project["id"]+" / "+project["variant"]
    lines=[f'(kicad_sch (version 20250114) (generator "eeschema") (uuid "{sheet}") (paper "{paper[0]}")',
           f'(title_block (title {q(title)}) (rev {q(project["revision"])}) (comment 1 "Engineering candidate / not released"))']
    for ref,item in graph["parts"].items():
        units=diagram["units"][ref]
        key=symbol_key(item,units,patterns[ref])
        body=symbol_definition(key,ref,item,units,patterns[ref])
        if key in library and library[key]!=body:
            raise ValueError("同一符号键具有不同定义")
        library[key]=body
        naming[ref]=key
    lines.append('(lib_symbols '+'\n'.join(f'(symbol "Local:{k}" {v})' for k,v in library.items())+')')
    for instance in diagram["placements"]:
        ref,i=instance["key"]
        item=graph["parts"][ref]
        x,y=instance["at"]
        dx,dy=instance["field"]
        symbol_id=uid(ref+"."+str(i))
        text=[f'(symbol (lib_id "Local:{naming[ref]}") (at {xy(x,y)} 0) (unit {i}) (in_bom yes) (on_board yes) (dnp no)',
              f'(uuid "{symbol_id}")']
        sourcing=item.get("sourcing",{})
        for j,(field,value) in enumerate((
                ("Reference",ref),("Value",item["display"]),("Footprint",footprint_id(patterns[ref])),
                ("MPN",sourcing.get("mpn") or item.get("mpn")),("Brand",sourcing.get("brand")),
                ("Channel",sourcing.get("lcsc_code")))):
            if value is not None:
                text.append(f'(property {q(field)} {q(value)} (at {xy(x+dx,y+dy+j)} 0) {effect(1.48 if not j else 1.25,j>1)})')
        for num in diagram["units"][ref][i-1]["pins"]:
            text.append(f'(pin {q(num)} (uuid "{uid(ref+":"+num)}"))')
        text.append(f'(instances (project "Design" (path "/{sheet}" (reference {q(ref)}) (unit {i})))))')
        lines.append(" ".join(text))
    for j,(_,a,b) in enumerate(diagram["wires"]):
        lines.append(f'(wire (pts (xy {xy(*a)}) (xy {xy(*b)})) (stroke (width 0.254) (type default)) (uuid "{uid("wire"+str(j))}"))')
    for j,point in enumerate(diagram["junctions"]):
        lines.append(f'(junction (at {xy(*point)}) (diameter 0) (color 0 0 0 0) (uuid "{uid("junction"+str(j))}"))')
    for j,point in enumerate(diagram["opened"]):
        lines.append(f'(no_connect (at {xy(*point)}) (uuid "{uid("nc"+str(j))}"))')
    for j,(name,point,side) in enumerate(diagram["labels"]):
        angle=180 if side=="right" else 0
        lines.append(f'(label {q(name)} (at {xy(*point)} {angle}) {effect(1.34,False,"left bottom")} (uuid "{uid("label"+str(j))}"))')
    notes=[(9,8,title,2.55)]
    for j,(x,y,title) in enumerate(diagram["headings"]):
        notes.append((x,y,f"{j+1:02d}   /   "+title.replace("_"," "),1.65))
    notes.append((9,paper[2]/2.54-10,"PIN SPEC   /   "+graph["snapshot"][:16],1.12))
    for j,(x,y,title,size) in enumerate(notes):
        lines.append(f'(text {q(title)} (exclude_from_sim no) (at {xy(x,y)} 0) {effect(size,False,"left bottom")} (uuid "{uid("txt"+str(j))}"))')
    lines.append('(sheet_instances (path "/" (page "1"))))')
    sym='(kicad_symbol_lib (version 20241209) (generator "kicad_symbol_editor")\n'
    sym+='\n'.join(f'(symbol "{key}" {body})' for key,body in library.items())+')\n'
    return "\n".join(lines)+"\n",sym,sheet,naming,diagram


def generate(directory,graph):
    verify_graph(graph)
    patterns=graph["land_patterns"]
    sch,lib,sheet,keys,diagram=files(graph,patterns)
    clearance=graph["board"].get("clearance_mm",.25)
    trace=graph["board"].get("trace_mm",.25)
    project=json.dumps({"meta":{"filename":"Design.kicad_pro","version":1},
                        "board":{"design_settings":{"rules":{"min_clearance":clearance,
                                 "min_track_width":trace,"min_copper_edge_clearance":graph["board"].get("edge_mm",1.1)}}},
                        "net_settings":{"classes":[{"name":"Default","clearance":clearance,
                                                   "track_width":trace,"priority":2147483647}]}})+"\n"
    write(directory/"Design.kicad_sch",sch)
    write(directory/"Local.kicad_sym",lib)
    write(directory/"Design.kicad_pro",project)
    write(directory/"sym-lib-table",'(sym_lib_table (version 7) (lib (name "Local")(type "KiCad")'
          '(uri "'+chr(36)+'{KIPRJMOD}/Local.kicad_sym")(options "")(descr "Project pin graph")))\n')
    write(directory/"fp-lib-table",'(fp_lib_table (version 7) (lib (name "Local")(type "KiCad")'
          '(uri "'+chr(36)+'{KIPRJMOD}/Local.pretty")(options "")(descr "Prototype land patterns")))\n')
    fp=directory/"Local.pretty"
    fp.mkdir()
    import board_candidate
    for item in patterns.values():
        if item["library_key"]:
            path=fp/(item["library_key"]+".kicad_mod")
            if not path.exists():
                write(path,board_candidate.library_footprint(item))
    return {"root":sheet,"keys":keys,"units":sum(len(s) for s in diagram["units"].values()),
            "symbols":len(set(keys.values())),"footprints":len(list(fp.glob("*.kicad_mod"))),
            "missing":[k for k,p in patterns.items() if not p["pads"]],
            "library_readback":library_check(directory,graph,keys)}


def write(path,text):
    with Path(path).open("x",encoding="utf-8",newline="\n") as stream:
        stream.write(text)


def library_check(directory,graph,keys):
    """Re-read saved local libraries independently of the generated drawing."""
    from kicad_saved_readback import sexpr,forms
    read=lambda file:sexpr('(kicad_pcb '+file.read_text(encoding="utf-8-sig")+')')[1]
    lib=read(directory/"Local.kicad_sym")
    defs=forms(lib,"symbol")
    if len(defs)!=len(set(keys.values())) or {d[1] for d in defs}!=set(keys.values()):
        raise ValueError("符号库登记数量或名称不一致")
    rows={row[1]:row for row in defs}
    pins=0
    pads=0
    for ref,item in graph["parts"].items():
        pattern=graph["land_patterns"][ref]
        symbol=rows[keys[ref]]
        body=[pin for sub in forms(symbol,"symbol") for pin in forms(sub,"pin")]
        naming={forms(pin,"number")[0][1]:forms(pin,"name")[0][1] for pin in body}
        if naming!=item["names"] or len(body)!=len(naming):
            raise ValueError(f"{ref} 原生符号保存态脚号、名称不一致")
        links=[prop[2] for prop in forms(symbol,"property") if prop[1]=="Footprint"]
        if links!=[footprint_id(pattern)]:
            raise ValueError(f"{ref} 原生符号固定封装链接不一致")
        pins+=len(body)
        if not pattern["library_key"]:
            continue
        stored=read(directory/"Local.pretty"/(pattern["library_key"]+".kicad_mod"))
        if stored[1]!=pattern["library_key"]:
            raise ValueError("库内封装名称漂移")
        actual={}
        for row in forms(stored,"pad"):
            _,k,style,shape,*_=row
            if k in actual:
                raise ValueError(f"{ref} 重复物理焊盘")
            x,y=map(float,forms(row,"at")[0][1:3])
            w,h=map(float,forms(row,"size")[0][1:3])
            drill=forms(row,"drill")
            if (style=="thru_hole")!=bool(drill):
                raise ValueError("插件孔类型不一致")
            actual[k]=land_patterns.pad(x,y,w,h,float(drill[0][1]) if drill else 0,shape)
        if actual!=pattern["pads"]:
            raise ValueError(f"{ref} 原生封装焊盘编号或几何尺寸漂移")
        pads+=len(actual)
    return {"physical_pin_count":pins,"pad_count":pads,"complete_pairs":pins==pads}


def expectations(graph,keys):
    from kicad_saved_readback import board_graph
    sch={"components":{},"nets":{},"pins":{}}
    pcb={}
    for ref,item in graph["parts"].items():
        footprint=footprint_id(graph["land_patterns"][ref])
        sch["components"][(ref,)]=dict(value=item["display"],footprint=footprint,
                                         device="Local:"+keys[ref],sheet_path="/")
        pads={}
        for num,net in item["pins"].items():
            if net is None:
                label=item["names"][num]
                # KiCad names a deliberately open pad after the owning functional unit.
                units=graph_drawing.split(item)
                owner=next(index for index,unit in enumerate(units) if num in unit["pins"])
                suffix=chr(65+owner) if len(units)>1 else ""
                full=f"unconnected-({ref}{suffix}-{label}-Pad{num})"
            else:
                full="/"+net
            sch["pins"][ref,num]={"net":full,"no_connect":net is None}
            sch["nets"][(full,)]={}
            pads[num]=full
        pcb[ref]={"ref":ref,"footprint":footprint,"pads":pads}
    return sch,board_graph(pcb),pcb


def contract(graph,keys,sources):
    sch,_,pcb=expectations(graph,keys)
    nets=defaultdict(list)
    for (ref,pin),data in sch["pins"].items():
        nets[data["net"]].append({"ref":ref,"pin":pin,"no_connect":data["no_connect"]})
    return {"schema":"kicad-saved-readback-v1","revision":graph["project"]["revision"],
            "variant":graph["project"]["variant"],"sources":sources,
            "schematic":{"schema":"schematic-connectivity-v1",
                         "components":[{"ref":r[0],**item} for r,item in sch["components"].items()],
                         "nets":[{"name":k,"pins":v} for k,v in nets.items()]},
            "pcb":{"footprints":list(pcb.values())}}
