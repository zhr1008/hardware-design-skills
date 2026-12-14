"""Check offline Altium project records against the external circuit and layout intent."""
from __future__ import annotations
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

import altium_monkey as ad
import olefile
from check_saved_schematic_text import verify
from check_pin_pad_links import model_groups, unique_payload
from design_graph import digest, verify_graph
import graph_library
import copper_audit


def require(ok,reason):
    if not ok:
        raise ValueError(reason)


def documents(root,with_board):
    expected={"Design.SchDoc","Engineering.SchLib","Engineering.PcbLib"}
    if with_board:
        expected.add("Design.PcbDoc")
    project=root/"Design.PrjPcb"
    from hardware_tool import local_file
    local_file(project)
    raw=project.read_text(encoding="utf-8-sig")
    paths=re.findall(r"^\s*DocumentPath\s*=([^\r\n]*)",raw,re.I|re.M)
    require(len(paths)==len(expected) and set(paths)==expected,"PrjPcb 文档路径非本项目内相对路径或有重名")
    for path in expected|{"expected.json","library-readback.json"}:
        local_file(root/path)
    return project


def validate_library(root,graph,rows,receipt):
    from hardware_tool import local_file
    from engineering_decision import read_json
    expected=read_json(root/"expected.json")
    require(expected["snapshot"]==graph["snapshot"]==receipt["graph_sha256"],"库和设计摘要不一致")
    for name,file in [("sch","Engineering.SchLib"),("pcb","Engineering.PcbLib"),("expected","expected.json")]:
        require(digest(root/file)==receipt["sha256"][name],"库文件已变 "+file)
    items=expected["items"]
    bindings={}
    for key,contract in items.items():
        code=contract["code"]
        require(key=="PART_"+code and code in rows and re.fullmatch(r"C[1-9][0-9]*",code),
                "库件身份不一致 "+key)
        require(contract["model"]["file"]==code+".step","模型位置无效 "+key)
        local_file(root/"steps"/(code+".step"))
        row=rows[code]
        require(row.specific_description==contract["description"],"商品描述与冻结物料不一致 "+code)
        for ref in contract["refs"]:
            part=graph["parts"][ref]
            original=part["sourcing"]
            fields={"MPN":original["mpn"],"Package":row.package,"LCSC":code,"Brand":original["brand"],
                    "Comment":row.ad_comment,"Description":row.specific_description}
            if row.generic_description:
                fields["Generic"]=row.generic_description
            names=part["names"] if part["kind"]!="PORT" else {n:n for n in part["pins"]}
            if graph.get("channels") or graph.get("logic"):
                from functional_sheet import symbol_data
                require(contract.get("drawing")==symbol_data(part),ref+" 功能单元脚位合同错误")
            require(ref not in bindings and code==original["lcsc_code"] and contract["pins"]==names
                    and contract["pads"]==graph["land_patterns"][ref]["pads"] and fields==contract["parameters"]
                    and contract["pattern"]==graph_library.shape_name(code,names),
                    "库件、物料或管脚与引脚图不一致 "+ref)
            bindings[ref]=contract
    require(set(bindings)==set(graph["parts"]),"符号位号覆盖不完整")
    graph_library.sch_check(root/"Engineering.SchLib",items)
    graph_library.pcb_check(root/"Engineering.PcbLib",items)
    return bindings


def check_sch(source,design,graph,bindings):
    sch,=design.schdocs
    ids={}
    plan={"legacy_encoding":"gbk","parts":{}}
    terminal_ids={}
    units={}
    all_pins={}
    for obj in sch.components:
        ref,=[p.text for p in obj.parameters if getattr(p,"name","")=="Designator"]
        require(ref in bindings and obj.unique_id and obj.unique_id not in plan["parts"],
                "实例 UID 或位号重复 "+ref)
        model=bindings[ref]
        uid=obj.unique_id
        part=obj.current_part_id
        symbols=model.get("drawing") or [{"pins":list(model["pins"])}]
        require(obj.part_count==len(symbols) and 1<=part<=len(symbols)
                and str(part) not in units.setdefault(ref,{}),"分件缺失、重复或分部编号错误 "+ref)
        units[ref][str(part)]=uid
        if part==1:
            ids[ref]=uid
        require(obj.lib_reference==model["name"] and obj.library_path=="Engineering.SchLib"
                and obj.source_library_name=="Engineering.SchLib" and obj.footprint==model["pattern"],
                f"{ref} 原理图符号与封装失配")
        pins={p.designator:p.name for p in obj.pins}
        expected={n:model["pins"][n] for n in symbols[part-1]["pins"]}
        combined=all_pins.setdefault(ref,{})
        require(not (set(combined)&set(pins)),ref+" 存在重复物理脚")
        combined.update(pins)
        require(pins==expected and len(pins)==len(obj.pins)
                and all(p.electrical_name=="Passive" for p in obj.pins),f"{ref} 引脚名、号码或库电气类型不符")
        plan["parts"][uid]={"component_fields":{"COMPONENTDESCRIPTION":model["description"]},
           "parameters":model["parameters"],"model_fields":{model["pattern"]:{"MODELTYPE":"PCBLIB",
           "ISCURRENT":"T","MODELDATAFILEENTITY0":"Engineering.PcbLib"}}}
        if len(symbols)>1:
            plan["parts"][uid]["parameters"]={**model["parameters"],"PartId":ref}
            require(bool(obj.part_id_locked),ref+" 分件未锁定，重编号风险")
    require(set(ids)==set(graph["parts"]) and all(v==bindings[k]["pins"] for k,v in all_pins.items()),
            "SchDoc 位号或物理脚集合不同")
    drawing={}
    if graph.get("channels") or graph.get("logic"):
        import functional_sheet
        drawing=functional_sheet.reopen(sch,graph)
    errors=verify(source,plan)
    require(not errors,"SchDoc Unicode、兼容表示或模型错误 "+str(errors[:4]))
    for net in design.to_netlist().nets:
        for t in net.terminals:
            require((t.designator,t.pin) not in terminal_ids,"引脚重复出现在离线网表")
            terminal_ids[t.designator,t.pin]=net.name
    wanted={(ref,pin):net for net,pairs in graph["nets"].items() for ref,pin in pairs}
    errors=[f"{k[0]}.{k[1]} {v} / {terminal_ids.get(k)}" for k,v in wanted.items() if terminal_ids.get(k)!=v]
    require(terminal_ids==wanted,"SchDoc 实际接线缺失、跨网或 NC 被接入 "+str(errors[:5]))
    return {"component_uid":ids,"unit_uids":units,"drawing":drawing,"pins":len(terminal_ids),
            "explicit_nc":sum(n is None for p in graph["parts"].values() for n in p["pins"].values()),
            "compiled_nets":len(set(terminal_ids.values())),"text_pairs_checked":True,
            "offline_compiler":"altium-monkey","ad_compiled":False}


def check_stack(path,pcb,r):
    count=len(r.get("stack",[1,2]))
    legacy=[1,*range(2,count),32]
    v9=[16777216+n for n in legacy[:-1]]+[16842751]
    stack={x.layer_id:x for x in pcb.board.layer_stackup if x.layer_prev or x.layer_next}
    active=[x for x in pcb.board.v9_stack if x.is_copper]
    require(set(stack)==set(legacy) and [x.layer_id for x in active]==v9,"AD 层叠数量或顺序不一致")
    dielectric=[x for x in pcb.board.v9_stack if x.name.startswith("Dielectric ")]
    if count>2:
        require(len(dielectric)==count-1 and all(abs(x.diel_height*.0254-t)<.0001 for x,t in
                zip(dielectric,r["dielectric_mm"])),"AD 物理层表和定义的介质厚度不同")
    with olefile.OleFileIO(path) as ole:
        entries=ole.openstream("Board6/Data").read()[4:-1].split(b"|")
    for i,k in enumerate(legacy):
        a=stack[k]
        for attr,value in [("PREV",legacy[i-1] if i else 0),("NEXT",legacy[i+1] if i<count-1 else 0)]:
            key=f"LAYER{k}{attr}=".encode("ascii")
            actual={int(field[len(key):]) for field in entries if field.startswith(key)}
            require(actual=={value},"AD 旧层表中存在重复冲突 "+str(key))
        if count>2:
            require(abs(a.copper_thickness*.0254-r["copper_mm"][i])<.0001
                    and abs(active[i].copper_thickness*.0254-r["copper_mm"][i])<.0001,"铜厚与叠层不一致")
            if i<count-1:
                require(abs(a.diel_height*.0254-r["dielectric_mm"][i])<.0001,"介质层厚度漂移")
    return legacy


def read_board(path,pcb,graph,layout,bindings,ids):
    import multilayer
    r=layout["rules"]
    layers=check_stack(path,pcb,r)
    from altium_rules import routing_rules
    with olefile.OleFileIO(path) as document:
        require(document.exists("Rules6/Data"),"缺少 Rules6")
        rule_scope=routing_rules(document.openstream("Rules6/Data").read(),r)
    expected_pairs=[tuple(v["nets"]) for v in r.get("pairs",[])]
    require([q.net_names for q in pcb.differential_pairs]==expected_pairs,"AD 差分对极性或绑定变化")
    names=[n.name for n in pcb.nets]
    require(set(names)==set(graph["nets"]) and len(set(names))==len(names),"PCB 网络表不一致")
    def location(x,y):
        return round(x*.0254,4),round(r["height_mm"]-y*.0254,4)
    def point(t):
        return location(t.x_mils,t.y_mils)
    def box(vertices):
        coords=[point(p) for p in vertices]
        a,b=map(min,zip(*coords))
        c,d=map(max,zip(*coords))
        require(len(coords) in (4,5) and set(coords)==set(multilayer.rectangle(a,b,c,d)),
                "参考面或板框顶点不再是矩形")
        return (a,b,c,d)
    def rounded(rec):
        return tuple(round(n,4) for n in rec)
    require(box(pcb.board.outline.vertices)==rounded((0,0,r["width_mm"],r["height_mm"])),"板框不符")
    from functional_placement import orient_pad,rotation,placed_graph
    angles=layout.get("rotations",{})
    oriented=placed_graph(graph,angles)
    refs=[c.designator for c in pcb.components]
    require(len(refs)==len(ids) and set(refs)==set(ids),"PCB 位号或数量不一致")
    for ref,c in zip(refs,pcb.components):
        require(c.source_unique_id_segments==(ids[ref],) and c.source_lib_reference==bindings[ref]["name"]
                and c.source_component_library=="Engineering.SchLib"
                and c.source_footprint_library=="Engineering.PcbLib" and c.footprint==bindings[ref]["pattern"],
                "PCB 与原理图 UID、库或封装不一致 "+ref)
        require(location(c.get_x_mils(),c.get_y_mils())==rounded(layout["positions"][ref])
                and float(c.rotation)%360==angles.get(ref,0) and str(c.layer).upper() in ("TOP","1"),
                "器件放置漂移 "+ref)
    pads={}
    for p in pcb.pads:
        ref=refs[p.component_index]
        token=ref+"."+p.designator
        net=names[p.net_index] if p.net_index is not None else None
        require(token not in pads and graph["parts"][ref]["pins"][p.designator]==net,
                "焊盘网络与引脚图不一致 "+token)
        pad=bindings[ref]["pads"][p.designator]
        x,y=layout["positions"][ref]
        angle=angles.get(ref,0)
        turned=orient_pad(pad,angle)
        target=[x+turned["x"],y+turned["y"],pad["width"],pad["height"],pad["drill"]]
        require(abs(float(p.rotation)%360-angle)<.001,"旋转焊盘方向与实例不符 "+token)
        found=[*point(p),p.top_width*.0254/10000,p.top_height*.0254/10000,p.hole_size_mils*.0254]
        require(max(abs(a-b) for a,b in zip(found,target))<=.0002,"焊盘几何不一致 "+token)
        require(int(p.layer)==(74 if pad["drill"] else 1),"焊盘所在面不一致 "+token)
        width,height=(found[3],found[2]) if angle in (90,270) else (found[2],found[3])
        pads[token]={"net":net,"xy":point(p),"width":width,"height":height,"drill":found[4],"shape":pad["shape"]}
    require(len(pads)==sum(len(p["pins"])for p in graph["parts"].values()),"PCB 焊盘数不符")
    groups=model_groups(pcb)
    seen=set()
    for body in pcb.component_bodies:
        ref=refs[body.component_index]
        require(body.model_is_embedded and not body.body_override_color and ref not in seen,
                "板上模型丢失、重复或开启了颜色覆盖 "+ref)
        seen.add(ref)
        raw=unique_payload(pcb,groups[body.model_id.casefold()])
        expect=bindings[ref]["model"]
        require(hashlib.sha256(raw).hexdigest()==expect["sha256"],"嵌入模型身份不一致 "+ref)
        x,y=layout["positions"][ref]
        dx,dy,dz=expect["offset_mm"]
        angle=angles.get(ref,0)
        dx,dy=rotation(dx,dy,(360-angle)%360)
        transform=[x+dx,r["height_mm"]-y+dy,dz]
        placed=[body.model_2d_x,body.model_2d_y,body.model_3d_dz]
        require(max(abs(a-b*.0254/10000) for a,b in zip(transform,placed))<.001 and
                abs((body.model_3d_rotz-expect["angle"]-angle+180)%360-180)<.001 and
                not any((body.model_3d_rotx,body.model_3d_roty,body.model_2d_rotation,body.standoff_height)),
                "PCB 模型三维安装变换漂移 "+ref)
    require(seen==set(refs),"板上 STEP 覆盖缺失")
    copper=layout["copper"]
    tracks=[]
    for t in pcb.tracks:
        if int(t.layer) not in layers:
            require(int(t.layer)>32 and t.component_index is not None,"未知层走线")
            continue
        require(t.polygon_index==0xFFFF and not t.is_polygon_outline,"信号走线错误归入多边形填充")
        require(t.net_index is not None and abs(t.width_mils*.0254-r["trace_mm"])<.0002,"AD 走线宽度或网络缺失")
        tracks.append((names[t.net_index],layers.index(int(t.layer)),location(t.start_x_mils,t.start_y_mils),
                       location(t.end_x_mils,t.end_y_mils)))
    expected=Counter((net,i,rounded(a),rounded(b))for net,i,a,b in copper["segments"])
    require(Counter(tracks)==expected,"走线几何、网络、层或数量与计划不一致")
    vias=[]
    for v in pcb.vias:
        require(v.net_index is not None and int(v.layer_start)==1 and int(v.layer_end)==32
                and abs(v.diameter_mils*.0254-r["via_mm"])<.0002
                and abs(v.hole_size_mils*.0254-r["hole_mm"])<.0002,"过孔层跨度或孔径不一致")
        vias.append((names[v.net_index],point(v)))
    require(Counter(vias)==Counter((k,rounded(p)) for k,p in copper["vias"]),"过孔数量、位置或网络改变")
    require(not pcb.arcs and not pcb.fills and not pcb.polygons,"多出未授权的铜图元")
    def canonical(vertices):
        seq=list(map(rounded,vertices))
        if len(seq)>1 and seq[0]==seq[-1]:
            seq.pop()
        require(len(seq)>=4 and len(set(seq))==len(seq),"正片层有缺失或重复点")
        i=seq.index(min(seq))
        roll=seq[i:]+seq[:i]
        return min(tuple(roll),tuple([roll[0],*reversed(roll[1:])]))
    areas=[]
    keep=[]
    for shape in pcb.regions:
        if shape.is_keepout:
            require(int(shape.layer)==56,"禁布层丢失")
            keep.append(box(shape.outline_vertices))
            continue
        require(shape.net_index is not None and not shape.is_board_cutout and int(shape.kind)==0,"非预期铜区")
        areas.append((names[shape.net_index],layers.index(int(shape.layer)),canonical(map(point,shape.outline_vertices)),
                      tuple(sorted(box(h)for h in shape.hole_vertices))))
    expected_areas=[(p["net"],i,canonical(p.get("outline") or multilayer.rectangle(*p["bounds"])),
                     tuple(sorted(rounded(h) for h in p["voids"])))
                    for p in copper["planes"] for i in p["layers"]]
    require(sorted(areas)==sorted(expected_areas),"AD 参考层、网络或反焊盘实际轮廓变化")
    require(sorted(keep)==sorted(rounded(p) for p in r["keepouts"]),"AD 禁布区变化")
    second=[]
    for obj in pcb.shapebased_regions:
        if not obj.is_keepout:
            second.append((names[obj.net_index],layers.index(int(obj.layer)),canonical(map(point,obj.outline_vertices)),
                           tuple(sorted(box(h) for h in obj.hole_vertices))))
    require(sorted(second)==sorted(expected_areas),"AD ShapeBasedRegions6 与正片参考面不一致")
    audit=copper_audit.audit(r,pads,tracks,vias,copper["planes"])
    require(audit["status"]=="pass","铜连通或避让核验未过 "+str(audit["issues"][:4]))
    from multilayer import return_coverage
    path_evidence=[]
    if "functional" in r:
        from functional_route import sensitive_checks
        path_evidence=sensitive_checks(oriented,r,layout["positions"],{"segments":tracks,"vias":vias})
        require(all(row["ok"] for row in path_evidence),"保存的敏感网或反馈路径超出布线预算")
    import overlay_labels
    if graph.get("overlay_profile")=="top-horizontal-v2":
        comments=Counter((t.component_index,t.text_content) for t in pcb.texts if t.is_comment)
        require(comments==Counter((i,bindings[ref]["parameters"]["Comment"])for i,ref in enumerate(refs)),
                "PCB Comment 与实际符号或物料值不一致")
    if graph.get("overlay_profile") in ("top-horizontal-v1","top-horizontal-v2") or any(
            t.is_designator and abs(t.stroke_width_mils*.0254-.14)<.001 for t in pcb.texts):
        labels=overlay_labels.verify(pcb,refs,r,overlay_labels.plan(graph,layout,bindings))
    else:
        labels={"status":"legacy_unverified","scope":"早期副本无丝印安全区回执，须单独复核。"}
    return {"comments_checked":len(refs) if graph.get("overlay_profile")=="top-horizontal-v2" else 0,
            "copper_audit":audit,"silkscreen":labels,"routing_rules":rule_scope,"returns":return_coverage(r,copper),
            "orthogonal_rotations":angles,"measured_paths":path_evidence,"active_layers":layers,"components":len(refs),"embedded":len(seen),
            "differential_pairs":[list(pair) for pair in expected_pairs],
            "reference_layers":len(areas),"plane_windows":sum(len(v[3])for v in areas),
            "routed_layers":dict(Counter(str(layers[t[1]]) for t in tracks))}


def check(folder,graph,layout,rows,receipt=None,previews=False):
    from engineering_decision import read_json
    verify_graph(graph)
    project=documents(folder,bool(layout))
    bindings=validate_library(folder,graph,rows,receipt or read_json(folder/"library-readback.json"))
    source_files=sorted([f for f in folder.iterdir() if f.suffix.lower() in
                        {".prjpcb",".pcbdoc",".schdoc",".pcblib",".schlib"}])
    frozen={f.name:digest(f) for f in source_files}
    design=ad.AltiumDesign.from_prjpcb(project)
    sch=check_sch(folder/"Design.SchDoc",design,graph,bindings)
    board=None
    if layout:
        pcb=design.load_pcbdoc()
        board=read_board(folder/"Design.PcbDoc",pcb,graph,layout,bindings,sch["component_uid"])
    if previews:
        preview=folder/"preview"
        preview.mkdir()
        (preview/"Schematic.svg").write_text(design.schdocs[0].to_svg(),encoding="utf8")
        if layout:
            for key,svg in pcb.to_layer_svgs().items():
                if re.fullmatch(r"TOP|BOTTOM|MID\d+|TOPOVERLAY",key):
                    (preview/(key+".svg")).write_text(svg,encoding="utf8")
    require(frozen=={p.name:digest(p)for p in source_files},"AD 保存文件在验证中发生改变")
    return {"schema":"hardware-altium-offline-v1","status":"offline_readback","sha256":frozen,
            "project":"Design.PrjPcb","graph_sha256":graph["snapshot"],"schematic":sch,"board":board,
            "native_ad":{"compile":"not_run","drc":"not_run","viewport":"not_run"},
            "scope":"Altium 原生格式的离线读回与几何检查。未在 AD 现场编译、查看或签核。"}
