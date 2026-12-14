"""Lay out a pin graph in symbol units. The geometry has no knowledge of part numbers or tasks.

Coordinates are on a 2.54 mm grid, Y points down. All pin numbers are physical.
Series paths and local shunt branches get real wires. Named stubs connect distant sections.
"""
from collections import Counter, defaultdict
import math

from design_graph import PASSIVE, verify_graph


def section(shape, pins, **spec):
    return {"shape":shape,"pins":pins,**spec}


def split(item):
    """Split verified amplifiers into functional units and a shared supply unit."""
    p=item["pins"]
    names=item["names"]
    kind=item["kind"]
    if kind in PASSIVE:
        a,b=p
        vertical="GND" in p.values()
        if vertical and p[a]=="GND":
            a,b=b,a
        pins={a:(0,-3,90),b:(0,3,270)} if vertical else {a:(-3,0,0),b:(3,0,180)}
        return [section(kind,pins,flow=(a,b),vertical=vertical)]
    models=item.get("models",[])
    if models and all(len(m["order"])==5 and m.get("type")=="nand2" for m in models):
        supply={tuple(m["order"][3:])for m in models}
        if len(supply)!=1 or len(p)!=3*len(models)+2:
            raise ValueError("门单元供电或实体封装不一致")
        vdd,gnd=supply.pop()
        units=[]
        for m in models:
            a,b,y=m["order"][:3]
            units.append(section("nand2",{a:(-5,-1,0),b:(-5,1,0),y:(5,0,180)}))
        return units+[section("supply",{vdd:(0,-3,90),gnd:(0,3,270)})]
    if models and all(len(m["order"])==5 and m.get("type") in ("opamp","subckt") for m in models):
        units=[]
        supplies=set()
        for m in models:
            plus,minus,vdd,gnd,out=m["order"]
            valid=(len(set(m["order"]))==5 and
                   (m.get("type")=="opamp" or item.get("symbol")=="opamp" or
                    ("+" in names[plus] and "-" in names[minus] and "OUT" in names[out].upper())))
            if not valid:
                break
            supplies.add((vdd,gnd))
            units.append(section("amp",{plus:(-5,0,0),minus:(-5,4,0),out:(5,2,180)},
                                 flow=(plus,out),feedback=minus))
        if len(units)==len(models) and len(supplies)==1 and len(p)==len(units)*3+2:
            power,ret=next(iter(supplies))
            return units+[section("supply",{power:(0,-3,90),ret:(0,3,270)})]
    if len(models)==1 and models[0].get("type") in ("inverter","buffer"):
        a,b,vdd,gnd=models[0]["order"]
        pins={a:(-5,0,0),b:(5,0,180),vdd:(-1,-5,90),gnd:(-1,5,270)}
        free=set(p)-pins.keys()
        if len(free)<=1 and all(p[k] is None for k in free):
            for k in free:
                pins[k]=(-5,2,0)
            return [section(models[0]["type"],pins,flow=(a,b))]
    if kind in ("D","LED") and set(x.upper() for x in names.values()) in ({"A","K"},{"ANODE","CATHODE"}):
        a=next(k for k in p if names[k].upper().startswith("A"))
        b=next(k for k in p if k!=a)
        return [section(kind,{a:(-3,0,0),b:(3,0,180)},flow=(a,b))]
    # An unrecognised pinout stays a numbered device. No electrical order is guessed.
    size=len(p)
    single=kind in ("PORT","TP") and size<=16
    side=size if single else (size+1)//2
    width=2 if single else max(5,math.ceil(max(map(len,names.values()))*.65)+2)
    extent=side-1
    pins={}
    for index,number in enumerate(p):
        right=single or index>=side
        y=(index if not right or single else size-1-index)*2-extent
        pins[number]=(width+2 if right else -width-2,y,180 if right else 0)
    return [section("header" if single else "part",pins,width=width,extent=extent)]


def layout(graph):
    verify_graph(graph)
    parts=graph["parts"]
    units={ref:split(row) for ref,row in parts.items()}
    if graph.get("channels") or graph.get("logic"):
        from channel_drawing import layout as channel_plan
        return channel_plan(graph,units)
    placed=[]
    wires=[]
    labels=[]
    junctions=[]
    opened=[]
    edges={}
    shunts=defaultdict(list)
    loose=[]
    for ref,sections in units.items():
        pins=parts[ref]["pins"]
        numbers=[k for symbol in sections for k in symbol["pins"]]
        if Counter(numbers)!=Counter(pins.keys()):
            raise ValueError(f"{ref} 图形分单元后出现重复或漏脚")
        for index,symbol in enumerate(sections,1):
            key=(ref,index)
            if "flow" in symbol:
                a,b=symbol["flow"]
                if symbol.get("vertical"):
                    shunts[pins[a]].append(key)
                else:
                    edges[key]=(pins[a],pins[b])
            else:
                loose.append(key)

    def wire(net,*points):
        for a,b in zip(points,points[1:]):
            if a==b:
                continue
            if not net or (a[0]!=b[0] and a[1]!=b[1]):
                raise ValueError("不允许未命名或斜向导线")
            wires.append((net,a,b))

    def label(net,point,side="left"):
        labels.append((net,point,side))

    def place(key,x,y,offset):
        ref,i=key
        unit=units[ref][i-1]
        placed.append({"key":key,"at":(x,y),"field":offset})
        return {pin:(x+dx,y+dy) for pin,(dx,dy,_) in unit["pins"].items()}

    def stub(net,point,angle,length=3):
        if net is None:
            opened.append(point)
            return
        x,y=point
        dx,dy={0:(-length,0),180:(length,0),90:(0,-length),270:(0,length)}[angle]
        end=(x+dx,y+dy)
        wire(net,point,end)
        label(net,end,"right" if dx<0 else "left")

    def ground_part(key,x,y):
        ref,i=key
        a,b=units[ref][i-1]["flow"]
        pts=place(key,x,y+5,(4.2,-.6))
        wire(parts[ref]["pins"][a],(x,y),pts[a])
        stub("GND",pts[b],270,1.5)

    # Partition into chains using connectivity rather than a list of circuit names.
    paths=[]
    while edges:
        sinks={b for a,b in edges.values()}
        cursor=next((k for k,(a,b) in edges.items() if a not in sinks),next(iter(edges)))
        chain=[]
        while cursor is not None and len(chain)<5:
            a,b=edges.pop(cursor)
            chain.append((cursor,a,b))
            cursor=next((k for k,(left,right) in edges.items() if left==b),None) if b!="GND" else None
        paths.append(chain)

    longest=max(map(len,graph["nets"]))
    margin=max(13,math.ceil(longest*.7)+5)
    right=margin
    y=23
    headings=[]
    for chain in paths:
        x=margin
        advanced=any(units[k[0]][k[1]-1]["shape"] in ("amp","buffer","inverter") for k,_,_ in chain)
        block_ids=list(dict.fromkeys(parts[k[0]].get("block") for k,_,_ in chain))
        headings.append((9,y-10,"  /  ".join(filter(None,block_ids)) or "Signal path"))
        point=(x,y)
        label(chain[0][1],point,"right")
        start_y=y
        def taps(net,x,y,origin):
            # Real junctions are placed only where a branch touches a continuing wire.
            for entry in shunts.pop(net,[]):
                x+=5
                joint=(x,y)
                wire(net,origin,joint)
                junctions.append(joint)
                ground_part(entry,x,y)
                origin=joint
                x+=5
            return x,origin
        for k_index,(key,a,b) in enumerate(chain):
            ref,i=key
            unit=units[ref][i-1]
            x,point=taps(a,x,y,point)
            first,last=unit["flow"]
            gap=max(6,math.ceil(len(a)*.6)+2)
            x+=gap-unit["pins"][first][0]
            offset=(0,-3) if unit["shape"] in ("R","C","L","D","LED") else (0,-3.3)
            if unit["shape"] in ("inverter","buffer"):
                offset=(5.2,-3.8)
            pts=place(key,x,y,offset)
            # A label on a different drawing island cannot name this local segment.
            if k_index and not any(net==a and pt==point for net,pt,_ in labels):
                label(a,point)
            wire(a,point,pts[first])
            point=pts[last]
            x,y=point
            if "feedback" in unit:
                signal=parts[ref]["pins"][unit["feedback"]]
                fb=pts[unit["feedback"]]
                if signal==b:
                    joint=(x+2,y)
                    wire(b,point,joint)
                    junctions.append(joint)
                    wire(b,joint,(x+2,y+5),(fb[0]-1,y+5),(fb[0]-1,fb[1]),fb)
                    point=joint
                    x+=2
                else:
                    stub(signal,fb,0)
            if unit["shape"] in ("buffer","inverter"):
                for pin,(_,__,angle) in unit["pins"].items():
                    if pin not in unit["flow"]:
                        stub(parts[ref]["pins"][pin],pts[pin],angle,1.5)
            x+=2
        last_net=chain[-1][2]
        x,point=taps(last_net,x,y,point)
        end=(x+4,y)
        wire(last_net,point,end)
        label(last_net,end)
        right=max(right,end[0]+max(7,math.ceil(len(last_net)*.65)+4))
        y=max(start_y+27,y+23) if advanced else y+24

    # Pack residual power branches, connectors, and all custom pin-numbered blocks.
    auxiliary=[(key,net) for net,k in shunts.items() for key in k]+[(key,None) for key in loose]
    width=max(right,100)
    if auxiliary:
        y=max(14,y-8)
        headings.append((9,y,"Interfaces & local supplies" if paths else "Interfaces & circuit"))
        top=y+11
        x=9
        row_bottom=top
        for key,net in auxiliary:
            ref,i=key
            symbol=units[ref][i-1]
            form=symbol["shape"]
            span=symbol.get("extent",0)
            box=symbol.get("width",0)
            space=17+margin if form=="header" else 2*box+2*margin+8 if form=="part" else max(16,margin+3)
            if x>9 and x+space>width-4:
                x=9
                top=row_bottom+12
            if net is not None:
                ground_part(key,x+4,top-5)
                label(net,(x+4,top-5))
                bottom=top+6
            elif form=="supply":
                pts=place(key,x+4,top,(5,-.6))
                for pin,(_,__,angle) in symbol["pins"].items():
                    stub(parts[ref]["pins"][pin],pts[pin],angle,2)
                bottom=top+6
            else:
                center_x=x+(box+2 if form=="header" else margin+box+3)
                center_y=top+span-2
                pts=place(key,center_x,center_y,(0,-span-4.6))
                for pin,(_,__,angle) in symbol["pins"].items():
                    stub(parts[ref]["pins"][pin],pts[pin],angle)
                bottom=center_y+span+3
            x+=space
            row_bottom=max(row_bottom,bottom)
            right=max(right,x+3)
        y=row_bottom+5
    count=sum(len(sec) for sec in units.values())
    if len(set(row["key"] for row in placed))!=count:
        raise ValueError("图中部件数量不完整")
    return {"units":units,"placements":placed,"wires":wires,"labels":labels,"junctions":junctions,
            "opened":opened,"headings":headings,"width":max(106,right+3),"height":max(72,y+11)}
