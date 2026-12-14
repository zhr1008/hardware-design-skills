"""AD adapter for the numbered signal canvas. No live designer or installed library access."""
from collections import Counter
from pathlib import Path
import math

import altium_monkey as ad
from altium_monkey.altium_record_types import CoordPoint
from graph_library import sch_save,strict_value

# 80 mil grid, with all electrical points on a 10 mil grid after conversion.
G=80
BLUE=0xFF0000
TEXT=0x800000
RAIL=0x000080
WIRE=0x800000
AD=ad.SchPointMils


def layout(graph):
    import graph_drawing
    return graph_drawing.layout(graph)


def symbol_parts(item):
    import graph_drawing
    return graph_drawing.split(item)


def symbol_data(item):
    units=symbol_parts(item)
    return [{k:sorted(unit["pins"]) if k=="pins" else unit["shape"] for k in ("shape","pins")} for unit in units]


def body(part,item,pins):
    """Use explicit physical units. Isolate supply pins in their own visible part."""
    units=symbol_parts(item)
    part.set_part_count(len(units))
    for number,spec in enumerate(units,1):
        form=spec["shape"]
        mapping=spec["pins"]
        def line(*pts):
            part.add_polyline([(round(x*G),round(-y*G))for x,y in pts],
                              color=BLUE,line_width=ad.LineWidth.SMALL,owner_part_id=number)
        def box(x1,y1,x2,y2):
            part.add_rectangle(round(x1*G),round(-y1*G),round(x2*G),round(-y2*G),
                color=RAIL,area_color=0xB0FFFF,is_solid=True,line_width=ad.LineWidth.SMALLEST,
                owner_part_id=number)
        if form in ("R","C","L"):
            # Store a single canonical library orientation. Rotate the placed instance.
            mapping={"1":(-3,0,0),"2":(3,0,180)}
            if form=="R":
                line((-1.5,-.48),(1.5,-.48),(1.5,.48),(-1.5,.48),(-1.5,-.48))
            elif form=="C":
                for s in (-1,1):
                    line((1.5*s,0),(.25*s,0))
                    line((.25*s,-1),(.25*s,1))
            else:
                line(*[(i/4-1.5,-[0,.55,.7,.55][i%4])for i in range(13)])
        elif form=="nand2":
            line((0,2),(-3,2),(-3,-2),*[(2*math.cos(j*math.pi/16),2*math.sin(j*math.pi/16))
                 for j in range(-8,9)])
            line(*[(2.5+.5*math.cos(j*math.pi/8),.5*math.sin(j*math.pi/8))for j in range(17)])
        elif form=="amp":
            line((-3,-1),(-3,5),(3,2),(-3,-1))
            line((-2.6,0),(-1.7,0))
            line((-2.15,-.45),(-2.15,.45))
            line((-2.6,4),(-1.7,4))
        elif form=="supply":
            box(-1.5,-1.5,1.5,1.5)
            for sign,y in (("+",-.7),("-",.7)):
                line((-.38,y),(.38,y))
                if sign=="+":
                    line((0,y-.38),(0,y+.38))
        elif form=="header":
            w=spec["width"]
            box(-1.25,-spec["extent"]-1,w,spec["extent"]+1)
            for _,y,_ in mapping.values():
                line((w,y),(.5,y))
                line((-.35,y-.35),(.5,y-.35),(.5,y+.35),(-.35,y+.35),(-.35,y-.35))
        elif form in ("buffer","inverter"):
            line((-3,-3),(-3,3),(2,0),(-3,-3))
            if form=="inverter":
                line(*[(2.5+.5*math.cos(j*math.pi/8),.5*math.sin(j*math.pi/8))for j in range(17)])
            else:
                line((2,0),(3,0))
        else:
            raise ValueError("缺少这种器件的功能符号 "+form)
        for pin,(x,y,angle) in mapping.items():
            length=1.5 if form in ("R","C","L","supply") else 2
            if form in ("buffer","inverter") and angle in (90,270):
                length=3
            dx,dy,orient={0:(1,0,ad.PinOrientation.LEFT),180:(-1,0,ad.PinOrientation.RIGHT),
                        90:(0,1,ad.PinOrientation.UP),270:(0,-1,ad.PinOrientation.DOWN)}[angle]
            data=ad.AltiumSchPin(designator=pin,name=pins[pin],owner_part_id=number,
                x=round((x+length*dx)*G),y=round(-(y+length*dy)*G),length=round(length*G),
                name_visible=False,designator_visible=form not in ("R","C","L"),orientation=orient,
                electrical_type=ad.PinElectrical.PASSIVE)
            part.add_pin(data)
    return symbol_data(item)


def transform(plan):
    w=math.ceil(plan["width"]*G/10)*10
    h=math.ceil(plan["height"]*G/10)*10
    if max(w,h)>31000:
        raise ValueError("功能画布超出单页范围，请先按端口所有权拆页")
    def loc(point):
        x,y=point
        return round(x*G/10)*10,h-round(y*G/10)*10
    return w,h,loc


def quantized(plan):
    _,_,xy=transform(plan)
    expected={}
    for position in plan["placements"]:
        ref,unit=position["key"]
        x,y=position["at"]
        for k,(dx,dy,_) in plan["units"][ref][unit-1]["pins"].items():
            p=(ref,k)
            if p in expected:
                raise ValueError("功能图的物理引脚重复 "+ref+"."+k)
            expected[p]=xy((x+dx,y+dy))
    return expected


def hot_spots(sch,plan):
    wanted=quantized(plan)
    existing={}
    for pin in sch.get_all_pins():
        key=(pin.component_designator,pin.designator)
        if key in existing:
            raise ValueError("AD 功能图脚号重复 "+str(key))
        existing[key]=tuple(v*10 for v in pin.connection_point)
    bad=[(k,v,existing.get(k))for k,v in wanted.items() if existing.get(k)!=v]
    if bad or len(existing)!=len(wanted):
        raise ValueError("AD 功能单元热点漂移 "+str(bad[:5]))
    return len(wanted)


def orientation(unit):
    if unit["shape"] not in ("R","C","L"):
        return 0
    return {0:0,180:2,90:3,270:1}[unit["pins"]["1"][2]]


def write(folder,graph,contracts):
    plan=layout(graph)
    w,h,xy=transform(plan)
    sch=ad.AltiumSchDoc()
    sch.sheet.use_custom_sheet=True
    sch.sheet.custom_x=w//10
    sch.sheet.custom_y=h//10
    sch.sheet.title_block_on=False
    values={}
    ids={}
    def slot(value):
        if value.isascii():
            return strict_value(value)
        token=f"ADSTR{len(values):06d}"
        values[token.encode("ascii")]=strict_value(value)
        return token
    def text(x,y,label,size=11,color=TEXT,bold=False):
        point=AD(*xy((x,y)))
        sch.add_object(ad.make_sch_text_string(location_mils=point,text=slot(label),color=ad.ColorValue.from_win32(color),
                  font=ad.SchFontSpec(name="Microsoft YaHei",size=size,bold=bold)))
    def line(x,y,a,b):
        sch.add_object(ad.make_sch_line(start_mils=AD(*xy((x,y))),end_mils=AD(*xy((a,b))),
            color=ad.ColorValue.from_win32(0xbcb097),line_width=ad.LineWidth.SMALLEST))

    task=graph["project"]
    text(5,6,task["id"]+"   /   "+task["revision"]+"   /   "+task["variant"],16,TEXT,True)
    text(plan["width"]-42,6,"工程试验   /   未放行     ·     "+graph["snapshot"][:10],10,RAIL)
    line(5,7,plan["width"]-5,7)
    for j,(x,y,title) in enumerate(plan["headings"],1):
        text(x,y,f"{j:02d}   /   "+title,11,TEXT,True)
    for region in plan.get("sections",[]):
        x,y=region["x"],region["y"]
        line(x,y,x+region["w"],y)
    text(5,plan["height"]-5,"离线核对   /   工程电气信息以实际引脚和网络为准   ·   编译、装配及实测待验",9)
    for placement in plan["placements"]:
        ref,i=placement["key"]
        item=graph["parts"][ref]
        unit=plan["units"][ref][i-1]
        key="PART_"+item["sourcing"]["lcsc_code"]
        contract=contracts[key]
        x,y=placement["at"]
        comp=sch.add_component_from_library(folder/"Engineering.SchLib",key,ref,*xy((x,y)),
                orientation=orientation(unit),part_id=i)
        comp.library_path="Engineering.SchLib"
        comp.source_library_name="Engineering.SchLib"
        comp.component_description=slot(contract["description"])
        comp.utf8_component_description=""
        if comp.part_count>1:
            comp.add_parameter("PartId",ref,visible=False)
            comp.part_id_locked=True
        if i==1:
            ids[ref]=comp.unique_id
        if not comp.footprint:
            comp.add_footprint(contract["pattern"],library_name="Engineering.PcbLib")
        kind=unit["shape"]
        for p in comp.parameters:
            field=getattr(p,"name",None)
            if field in contract["parameters"]:
                p.text=slot(contract["parameters"][field])
            if field not in ("Designator","Comment"):
                continue
            a=field=="Designator"
            align=ad.TextJustification.BOTTOM_CENTER
            if kind in ("C","R","L"):
                if unit.get("vertical"):
                    offset=(1.8,-.3 if a else 1.3)
                    align=ad.TextJustification.BOTTOM_LEFT
                else:
                    offset=(0,-.9 if a else 2.0)
            elif kind=="nand2":
                offset=(-.5,-2.7 if a else 4)
            elif kind=="amp":
                offset=(-1.0,-1.55 if a else 6.85)
            elif kind=="supply":
                offset=(-2.4,0 if a else 1.7)
                align=ad.TextJustification.BOTTOM_RIGHT
            elif kind=="header":
                offset=(.5,-unit["extent"]-1.65 if a else unit["extent"]+3)
            else:
                offset=placement["field"][0],placement["field"][1]+(0 if a else 1.6)
            p.location=CoordPoint.from_mils(*xy((x+offset[0],y+offset[1])))
            p.orientation=ad.TextOrientation.DEGREES_0
            p.justification=align
            p.is_hidden=False
            p.font_id=sch.font_manager.get_or_create_font("Arial",9 if a else 8,bold=a)
            p.color=TEXT
    hot_spots(sch,plan)
    for _,p,q in plan["wires"]:
        sch.add_object(ad.make_sch_wire(points_mils=[AD(*xy(p)),AD(*xy(q))],color=ad.ColorValue.from_win32(WIRE)))
    for pt in plan["junctions"]:
        sch.add_object(ad.make_sch_junction(location_mils=AD(*xy(pt)),color=ad.ColorValue.from_win32(WIRE)))
    for x,y in plan.get("opened",[]):
        text(x+1,y+.45,"NC",8,RAIL)
    seen=set()
    for net,p,side in plan["labels"]:
        if (net,p) in seen:
            continue
        seen.add((net,p))
        font=ad.SchFontSpec(name="Arial",size=8,bold=False)
        if net=="GND" and p in plan.get("ground",[]):
            sch.add_object(ad.make_sch_power_port(location_mils=AD(*xy(p)),text=net,style=ad.PowerObjectStyle.GND_SIGNAL,
                orientation=ad.TextOrientation.DEGREES_270,font=font,show_net_name=True,color=ad.ColorValue.from_win32(RAIL)))
        else:
            just=ad.TextJustification.BOTTOM_RIGHT if side=="right" else ad.TextJustification.BOTTOM_LEFT
            sch.add_object(ad.make_sch_net_label(location_mils=AD(*xy(p)),text=net,justification=just,font=font,color=ad.ColorValue.from_win32(TEXT)))
    sch_save(sch,folder/"Design.SchDoc",values)
    return ids


def reopen(sch,graph):
    """Verify coordinates and every saved line separately from the netlist extraction."""
    plan=layout(graph)
    w,h,xy=transform(plan)
    n=hot_spots(sch,plan)
    def pt(v):
        return (round(v.x_mils,4),round(v.y_mils,4))
    intended=Counter(tuple(sorted((xy(a),xy(z))))for _,a,z in plan["wires"])
    actual=Counter()
    for wire in sch.wires:
        points=list(map(pt,wire.points))
        if int(wire.line_width)!=int(ad.LineWidth.SMALL) or wire.color!=WIRE:
            raise ValueError("保存态导线宽度或颜色改变")
        for a,z in zip(points,points[1:]):
            actual[tuple(sorted((a,z)))]+=1
    if actual!=intended:
        raise ValueError("导线段与功能图不对应")
    want=Counter(xy(p) for p in plan["junctions"])
    if want!=Counter(pt(j.location)for j in sch.junctions):
        raise ValueError("实际 T 接与电路图不一致")
    grounds=Counter(xy(v)for v in plan.get("ground",[]))
    if grounds!=Counter(pt(p.location)for p in sch.power_ports if p.text=="GND") or len(sch.power_ports)!=sum(grounds.values()):
        raise ValueError("接地符号或位置与功能图不符")
    labels={(net,xy(p)) for net,p,_ in plan["labels"] if p not in plan.get("ground",[])}
    if Counter((p.text,pt(p.location))for p in sch.net_labels)!=Counter(labels):
        raise ValueError("本地网标文字或锚点发生变化")
    return {"units":len(sch.components),"pins":n,"segments":sum(actual.values()),"junctions":sum(want.values()),
            "ground_symbols":sum(grounds.values()),"net_labels":len(labels),"canvas_mil":[w,h],
            "scope":"按实际保存热点、端点、T 接、网标、导线样式和电源对象逐一比对，视口和编译另验。"}
