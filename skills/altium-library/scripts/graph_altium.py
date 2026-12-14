"""Author a new, project-relative Altium design from the selected physical circuit.

This module never accesses the AD application. All caller-owned paths are inputs.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import altium_monkey as ad
from altium_monkey.altium_pcbdoc_layer_stack_builder import (
    PcbDocCopperLayerTemplate, PcbDocDielectricTemplate, PcbDocLayerStackTemplate,
)
from design_graph import digest, verify_graph
from graph_library import candidate, sch_save, strict_value

MIL=1/.0254
POINT=ad.SchPointMils


def signal_order(parts, refs):
    """Preserve functional groups, keeping an output next to its series path."""
    pending=list(refs)
    result=[]
    while pending:
        ref=pending.pop(0)
        while True:
            result.append(ref)
            p=parts[ref]
            target=None
            if p["kind"]=="IC":
                outs=[pin for pin,v in p.get("names",{}).items() if v.upper() in {"Y","OUT","Q"}]
                if len(outs)==1:
                    target=p["pins"].get(outs[0])
            elif p["kind"] in {"R","L","C"}:
                target=p["pins"].get("2")
            if not target or target in {"GND","0"}:
                break
            possible=[r for r in pending if parts[r]["kind"] in {"R","L","C"}
                      and parts[r]["pins"].get("1")==target]
            if not possible:
                break
            ref=min(possible,key=lambda k: parts[k]["kind"]=="C")
            pending.remove(ref)
    return result


def sheet_plan(graph):
    """Keep each functional chain together. Each cell reserves both endpoint labels."""
    channels={}
    for ref,p in graph["parts"].items():
        key=p.get("block") or ("Ports" if p["kind"]=="PORT" else "Support")
        channels.setdefault(key,[]).append(ref)
    rows=[]
    labels=[len(net) for net in graph["nets"]]
    cell_width=max(2050,1250+120*max(labels))
    for key,refs in channels.items():
        parts=graph["parts"]
        active=[r for r in refs if parts[r]["kind"]=="IC"]
        # Multiple channels often use the same rail. Keep the two-terminal networks
        # near their *signal* IC. A shared supply is not a channel association.
        owners={}
        for r in active:
            for pin,net in parts[r]["pins"].items():
                name=parts[r].get("names",{}).get(pin,"").upper()
                if net and name not in {"GND","V+","V-","VSS","VDD","VCC","NC"}:
                    owners.setdefault(net,set()).add(r)
        assigned={r:[] for r in active}
        rest=[]
        for ref in refs:
            if ref in assigned:
                continue
            linked=set().union(*(owners.get(n,set()) for n in parts[ref]["pins"].values()))
            if len(linked)==1:
                assigned[next(iter(linked))].append(ref)
            else:
                rest.append(ref)
        ordered=[]
        for ic in active:
            ordered.extend(signal_order(parts,[ic,*assigned[ic]]))
        ordered.extend(signal_order(parts,rest))
        n=min(4,max(2,math.ceil(math.sqrt(len(graph["parts"])))))
        for i in range(0,len(ordered),n):
            group=ordered[i:i+n]
            height=max(860,max(580+math.ceil(len(graph["parts"][ref]["pins"])/2)*105 for ref in group))
            rows.append((key if i==0 else "",group,height))
    width=cell_width*max(len(row[1]) for row in rows)+800
    height=sum(r[2] for r in rows)+890
    if max(width,height)>31000:
        raise ValueError("单页尺寸超限，请按功能边界拆页")
    placements={}
    titles=[]
    y=height-590
    for header,group,h in rows:
        if header:
            titles.append((header,y-55))
        for i,ref in enumerate(group):
            # Coordinates in SchPinInfo.connection_point are in integral 10 mil units.
            # Sub-grid symbols would leave every visible stub electrically floating.
            placements[ref]=(round((500+i*cell_width+cell_width//2)/10)*10,round((y-h//2-30)/10)*10)
        y-=h
    return placements,titles,width,height


def local_wires(parts,locations,pins):
    """Join adjacent facing terminals only. A shared supply name is not a signal path."""
    used=set()
    for ref in locations:
        if parts[ref]["kind"]!="IC":
            continue
        for left in (False,True):
            side=sorted((y,x,key,net) for key,(x,y,net) in pins.items()
                        if key[0]==ref and (x<locations[ref][0])==left)
            for (y,x,k,n),(v,u,q,m) in zip(side,side[1:]):
                if (not n or n!=m or n in {"GND","0"} or x!=u or v-y!=100
                        or k in used or q in used):
                    continue
                # Show a feedback loop with just one identifier. The label starts on a vertex.
                reach=max(240,100+len(n)*60) if left else 150
                tx=x-reach if left else x+reach
                # Place the name above the return stroke, clear of the vertical elbow.
                pos=(tx+50,v) if left else (tx,y)
                yield n,[(x,y),(tx,y),(tx,v),(x,v)],pos
                used.update((k,q))
    rows={}
    for ref,(x,y) in locations.items():
        rows.setdefault(y,[]).append((x,ref))
    for row in rows.values():
        ordered=sorted(row)
        for (x,a),(u,b) in zip(ordered,ordered[1:]):
            if (parts[a].get("block")!=parts[b].get("block") or
                    parts[a]["kind"]=="PORT" or parts[b]["kind"] not in {"R","C","L"}):
                continue
            for k,(ax,ay,n) in pins.items():
                if k[0]!=a or ax<=x or k in used or not n or n in {"GND","0"}:
                    continue
                for q,(bx,by,m) in pins.items():
                    if (q[0]==b and q not in used and ax<bx<u and ay==by and n==m
                            and bx-ax>len(n)*60+120):
                        yield n,[(ax,ay),(bx,by)],(ax+100,ay)
                        used.update((k,q))
                        break


def write_sheet(folder,graph,contracts):
    if graph.get("channels") or graph.get("logic"):
        import functional_sheet
        return functional_sheet.write(folder,graph,contracts)
    sch=ad.AltiumSchDoc()
    locations,titles,w,h=sheet_plan(graph)
    sch.sheet.use_custom_sheet=True
    sch.sheet.custom_x=math.ceil(w/10)
    sch.sheet.custom_y=math.ceil(h/10)
    sch.sheet.title_block_on=False
    values={}
    identifiers={}
    def slot(text):
        if text.isascii():
            return strict_value(text)
        label=f"ZJXFIELD{len(values):05d}"
        values[label.encode("ascii")]=strict_value(text)
        return label
    def label(x,y,text,size=12):
        sch.add_object(ad.make_sch_text_string(location_mils=POINT(x,y),text=slot(text),
                       font=ad.SchFontSpec(name="Arial",size=size,bold=True)))
    ident=graph["project"]
    label(320,h-450,"  /  ".join([ident["id"],ident["revision"],ident["variant"]]),18)
    for text,y in titles:
        label(340,y,text)
    for ref,(x,y) in locations.items():
        item=graph["parts"][ref]
        code=item["sourcing"]["lcsc_code"]
        key="PART_"+code
        contract=contracts[key]
        comp=sch.add_component_from_library(folder/"Engineering.SchLib",key,ref,x,y)
        comp.library_path="Engineering.SchLib"
        comp.source_library_name="Engineering.SchLib"
        comp.component_description=slot(contract["description"])
        comp.utf8_component_description=""
        for param in comp.parameters:
            field=getattr(param,"name",None)
            if field in contract["parameters"]:
                param.text=slot(contract["parameters"][field])
        # altium-monkey places the symbol graphics but may omit implementation children.
        if not comp.footprint:
            comp.add_footprint(contract["pattern"],library_name="Engineering.PcbLib")
        identifiers[ref]=comp.unique_id
    pin_list=list(sch.get_all_pins())
    pins={(i.component_designator,i.designator):
          (*[v*10 for v in i.connection_point],graph["parts"][i.component_designator]["pins"][i.designator])
          for i in pin_list}
    wired=set()
    for net,path,pos in local_wires(graph["parts"],locations,pins):
        sch.add_object(ad.make_sch_wire(points_mils=[POINT(*v) for v in path]))
        sch.add_object(ad.make_sch_net_label(location_mils=POINT(*pos),text=net))
        wired.update((path[0],path[-1]))
    for info in pin_list:
        ref=info.component_designator
        net=graph["parts"][ref]["pins"][info.designator]
        sx,sy=(v*10 for v in info.connection_point)
        if (sx,sy) in wired:
            continue
        left=sx<locations[ref][0]
        if net is None:
            # Pin names remain visible. Keep the NC annotation away from the next net.
            if info.name.upper()!="NC":
                label(sx-175 if left else sx+60,sy,"NC",8)
            continue
        span=max(240,60+len(net)*60)
        dest=sx-span if left else sx+span
        pos=dest if left else sx+50
        sch.add_object(ad.make_sch_wire(points_mils=[POINT(sx,sy),POINT(dest,sy)]))
        sch.add_object(ad.make_sch_net_label(location_mils=POINT(pos,sy),text=net))
    sch_save(sch,folder/"Design.SchDoc",values)
    return identifiers


def stack_template(r):
    if "stack" not in r:
        return PcbDocLayerStackTemplate.two_layer_fr4()
    count=len(r["stack"])
    layers=[]
    for i in range(count):
        last=i==count-1
        name=("Top Layer" if i==0 else "Bottom Layer" if last else
              f"GND L{i+1}" if i in r["references"] else f"Signal L{i+1}")
        layers.append(PcbDocCopperLayerTemplate(32 if last else i+1,16842751 if last else 16777217+i,
                      name,r["copper_mm"][i]*MIL,2 if last else 1 if i==0 else 0))
    gaps=[PcbDocDielectricTemplate(f"Dielectric {i+1}",t*MIL,4.2,"FR-4",1 if i%2==0 else 0)
          for i,t in enumerate(r["dielectric_mm"])]
    return PcbDocLayerStackTemplate("Engineering FR4",tuple(layers),tuple(gaps))


def board_point(r,x,y):
    return x*MIL,(r["height_mm"]-y)*MIL


def layer_id(r,index):
    return 32 if index==len(r.get("stack",("F","B")))-1 else index+1


def rect(r,bbox):
    a,b,c,d=bbox
    return [board_point(r,x,y) for x,y in ((a,d),(c,d),(c,b),(a,b))]


def write_board(folder,graph,contracts,identifiers,layout):
    if not layout.get("bounded") or not layout.get("copper") or layout.get("unrouted"):
        raise ValueError("未布通或约束未通过，不生成可误用的 AD 板。核 layout.json")
    pads=ad.AltiumPcbLib.from_file(folder/"Engineering.PcbLib")
    prints={p.name:p for p in pads.footprints}
    board=ad.AltiumPcbDoc()
    r=layout["rules"]
    from overlay_labels import plan
    labels=plan(graph,layout,{ref:contracts["PART_"+item["sourcing"]["lcsc_code"]]
                             for ref,item in graph["parts"].items()})
    board.set_outline_rectangle_mils(0,0,r["width_mm"]*MIL,r["height_mm"]*MIL)
    board.set_layer_stack_template(stack_template(r))
    for net in graph["nets"]:
        board.add_net(net,preferred_width_mils=r["trace_mm"]*MIL)
    for index,pair in enumerate(r.get("pairs",[]),1):
        board.add_differential_pair(name=f"DIFF{index}",positive_net_name=pair["nets"][0],
                                    negative_net_name=pair["nets"][1],create_missing_nets=False)
    for ref,part in graph["parts"].items():
        contract=contracts["PART_"+part["sourcing"]["lcsc_code"]]
        x,y=board_point(r,*layout["positions"][ref])
        angle=layout.get("rotations",{}).get(ref,0)
        comp=board.add_component_from_pcblib(prints[contract["pattern"]],designator=ref,position_mils=(x,y),
                     rotation_degrees=angle,
                     source_footprint_library="Engineering.PcbLib",source_pcblib=pads,
                     pad_nets={k:v for k,v in part["pins"].items() if v is not None},
                     comment_text=contract["parameters"]["Comment"],comment_visible=False)
        comp.raw_record.update(SOURCEUNIQUEID="\\"+identifiers[ref],SOURCELIBREFERENCE=contract["name"],
                               SOURCECOMPONENTLIBRARY="Engineering.SchLib")
        tx,ty=board_point(r,*labels[ref])
        for text in board.texts:
            if text.component_index==len(board.components)-1 and text.is_designator:
                text.height=round(.8*MIL*10000)
                text.rotation=0.0
                text.stroke_width=round(.14*MIL*10000)
                text.x=round(tx*10000)
                text.y=round(ty*10000)
    copper=layout["copper"]
    for net,index,a,b in copper["segments"]:
        track=board.add_track(board_point(r,*a),board_point(r,*b),width_mils=r["trace_mm"]*MIL,
                              layer=layer_id(r,index),net=net)
        # A free track is not the fill of polygon zero. Independent importers skip
        # it if the library's default polygon index (zero) is used without a polygon.
        track.polygon_index=0xFFFF
    for net,pos in copper["vias"]:
        board.add_via(position_mils=board_point(r,*pos),diameter_mils=r["via_mm"]*MIL,
                      hole_size_mils=r["hole_mm"]*MIL,net=net)
    for plane in copper["planes"]:
        for layer in plane["layers"]:
            boundary=([board_point(r,*point) for point in plane["outline"]]
                      if plane.get("outline") else rect(r,plane["bounds"]))
            board.add_region(outline_points_mils=boundary,
                             hole_points_mils=[rect(r,h)[::-1] for h in plane["voids"]],
                             layer=layer_id(r,layer),net=plane["net"])
    for box in r["keepouts"]:
        board.add_region(outline_points_mils=rect(r,box),layer=ad.PcbLayer.KEEPOUT,is_keepout=True)
    # Some altium-monkey builds append the old two-layer LAYER32PREV after the
    # new stack in Board6. Never rely on the reader preferring the first copy.
    from tempfile import TemporaryDirectory
    import olefile
    import struct
    from altium_monkey.altium_pcbdoc_layer_stack_builder import PcbDocLayerStackBuilder
    legacy=PcbDocLayerStackBuilder.build_legacy_layer_entry_strings(stack_template(r))
    wanted={k.encode("ascii"):v.encode("ascii") for k,v in (line.split("=",1) for line in legacy)}
    with TemporaryDirectory() as work:
        raw=Path(work)/"Layout.PcbDoc"
        board.save(raw)
        writer=ad.AltiumOleWriter()
        with olefile.OleFileIO(raw) as ole:
            for rel in ole.listdir():
                data=ole.openstream(rel).read()
                if rel==["Rules6","Data"]:
                    from altium_rules import routing_rules
                    data=routing_rules(data,r,author=True)
                if rel==["Board6","Data"]:
                    if struct.unpack_from("<I",data)[0]!=len(data)-4 or not data.endswith(b"\0"):
                        raise ValueError("未知的 Board6 数据封装")
                    fields=data[4:-1].split(b"|")
                    for index,field in enumerate(fields):
                        key,sep,_=field.partition(b"=")
                        if key in wanted and sep:
                            fields[index]=key+b"="+wanted[key]+(b"\r" if field.endswith(b"\r") else b"")
                    payload=b"|".join(fields)+b"\0"
                    data=struct.pack("<I",len(payload))+payload
                writer.add_stream("/".join(rel),data)
        writer.write(str(folder/"Design.PcbDoc"))


def build(folder,graph,layout,rows,assets):
    from check_ad_project import check
    verify_graph(graph)
    if layout and layout.get("graph_sha256",graph["snapshot"])!=graph["snapshot"]:
        raise ValueError("布局未绑定当前设计")
    if layout is not None and (not layout.get("bounded") or not layout.get("copper") or layout.get("unrouted")):
        raise ValueError("布线或知识约束未通过，核 layout.json 后再派生 AD 工程")
    receipt=candidate(graph,rows,assets,folder)
    (folder/"library-readback.json").write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding="utf8")
    contracts=json.loads((folder/"expected.json").read_text(encoding="utf8"))["items"]
    ids=write_sheet(folder,graph,contracts)
    project=ad.AltiumPrjPcbBuilder("Design",open_outputs=False)
    project.add_schdoc("Design.SchDoc")
    if layout:
        write_board(folder,graph,contracts,ids,layout)
        project.add_pcbdoc("Design.PcbDoc")
    project.add_schlib("Engineering.SchLib").add_pcblib("Engineering.PcbLib")
    project.save(folder/"Design.PrjPcb")
    return check(folder,graph,layout,rows,receipt,previews=True)
