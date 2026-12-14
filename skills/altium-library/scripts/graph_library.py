"""New, project-local Altium library candidates from a verified offline pin graph.

Uses no AD process. This writer never takes an existing SchLib/PcbLib as an output.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
import struct
import sys
from tempfile import TemporaryDirectory

from check_library_update import compatibility_problems, fields, get_text, symbol_text_records
from check_pin_pad_links import model_groups, step_surface_appearance, unique_payload
from design_graph import digest, verify_graph


def strict_value(text):
    if not isinstance(text,str) or not text.strip() or any(k in text for k in ("\x00","|","?","\ufffd","\r","\n")):
        raise ValueError("库参数含非法分隔符或疑似损坏文本，请核实原始字段")
    if b"|" in text.encode("gbk"):
        raise ValueError("兼容字段含格式分隔符，须在原生环境另核")
    return text


def encoded(data,values):
    """Emit GBK and UTF-8 independently from frozen field strings in a newly created file."""
    out=bytearray()
    pos=0
    while pos<len(data):
        head=struct.unpack_from("<I",data,pos)[0]
        end=pos+4+(head&0xffffff)
        if end>len(data):
            raise ValueError("SchLib 记录长度异常")
        payload=data[pos+4:end]
        if not head>>24 and payload.startswith(b"|") and payload.endswith(b"\x00"):
            entries=[]
            for token in payload[:-1].split(b"|"):
                name,sep,value=token.partition(b"=")
                if sep and value in values:
                    # SchDoc parameters inherited from a library may remember a UTF-8-only key.
                    # Restore the base name before emitting both physical representations.
                    name=name.removeprefix(b"%UTF8%")
                    raw=strict_value(values[value])
                    if not raw.isascii():
                        entries.append(b"%UTF8%"+name+b"="+raw.encode("utf-8"))
                    entries.append(name+b"="+raw.encode("gbk"))
                else:
                    entries.append(token)
            payload=b"|".join(entries)+b"\x00"
        out.extend(struct.pack("<I",(head&0xff000000)|len(payload)))
        out.extend(payload)
        pos=end
    return bytes(out)


def sch_save(lib,filename,values):
    import olefile
    from altium_monkey.altium_schlib import AltiumOleWriter
    with TemporaryDirectory() as temp:
        master=Path(temp)/"fields.SchLib"
        lib.save(master)
        writer=AltiumOleWriter()
        with olefile.OleFileIO(str(master)) as ole:
            for rel in ole.listdir():
                data=ole.openstream(rel).read()
                if rel==["FileHeader"] or len(rel)==2 and rel[-1]=="Data":
                    data=encoded(data,values)
                writer.add_stream("/".join(rel),data)
        writer.write(str(filename))


def sch_check(source,contracts):
    import olefile
    from altium_monkey import AltiumSchLib
    lib=AltiumSchLib(source)
    with olefile.OleFileIO(str(source)) as ole:
        index=fields(ole.openstream("FileHeader").read())
        order={get_text(index,"LIBREF"+str(i)):str(i) for i in range(int(index["COMPCOUNT"]))}
        if set(order)!=set(contracts) or len(lib.symbols)!=len(contracts):
            raise ValueError("SchLib 表头与图中器件标识不一致")
        for name,intent in contracts.items():
            body=ole.openstream([name,"Data"]).read()
            text=symbol_text_records(body,intent["parameters"])
            pairs=[(index,"COMPDESCR"+order[name],intent["description"]),
                   (fields(body),"COMPONENTDESCRIPTION",intent["description"])]
            pairs.extend((text.get(k,{}),"TEXT",v) for k,v in intent["parameters"].items())
            for record,key,expected in pairs:
                problems=compatibility_problems(record,key,expected,"gbk")
                if problems:
                    raise ValueError(name+" "+key+" "+" ".join(problems))
            saved=lib.get_symbol(name)
            if saved.description!=intent["description"] or len(saved.pins)!=len(intent["pins"]):
                raise ValueError("符号描述或针数不一致 "+name)
            if {str(p.designator):p.name for p in saved.pins}!=intent["pins"]:
                raise ValueError("保存态引脚名称或脚号漂移 "+name)
            if any(pin.electrical_name!="Passive" for pin in saved.pins):
                raise ValueError("库引脚电气类型必须为 Passive "+name)
            if intent.get("drawing"):
                if saved.part_count!=len(intent["drawing"]):
                    raise ValueError(name+" 多单元库数量漂移")
                for i,unit in enumerate(intent["drawing"],1):
                    actual=sorted(p.designator for p in saved.pins if p.owner_part_id==i)
                    if actual!=unit["pins"]:
                        raise ValueError(name+" 库内分件引脚漂移")
            params={p.name:p.text for p in saved.parameters}
            if any(params.get(k)!=v for k,v in intent["parameters"].items()):
                raise ValueError("保存态独立参数读回不符 "+name)
            links=[p for p in saved.implementations if p.is_current and p.model_type.upper()=="PCBLIB"]
            if len(links)!=1 or links[0].model_name!=intent["pattern"]:
                raise ValueError("在用封装关联错误 "+name)
            link=links[0].serialize_to_record()
            if {str(k).upper():v for k,v in link.items()}.get("MODELDATAFILEENTITY0")!="Engineering.PcbLib":
                raise ValueError("在用封装库路径不符 "+name)
    return len(order)


def step_evidence(folder,code,pattern):
    from measure_step_bounds import measure
    from hardware_tool import local_file
    raw=local_file(folder/code/"easyeda_raw.json")
    data=json.loads(raw.read_text(encoding="utf-8-sig"))["result"]
    if digest(raw)!=pattern.get("supplier",{}).get("sha256") or data["lcsc"]["number"]!=code:
        raise ValueError(code+" 无法绑定选料时的相同封装及三维资产身份")
    package=data["packageDetail"]["dataStr"]
    nodes=[json.loads(x.split("~",1)[1])["attrs"] for x in package["shape"] if x.startswith("SVGNODE~")]
    nodes=[x for x in nodes if x.get("c_etype")=="outline3D"]
    if len(nodes)!=1:
        raise ValueError(code+" 不是单体候选，不能自动套用 STEP")
    model=nodes[0]
    key=model.get("uuid","")
    if not re.fullmatch(r"[0-9a-fA-F]{32}",key):
        raise ValueError("供应模型缺 UUID")
    directory=local_file(folder/code/"3d",directory=True)
    matches=list(directory.glob("*__"+key[:12]+".step"))
    if len(matches)!=1:
        raise ValueError(code+" STEP 缺件或不唯一")
    path=local_file(matches[0])
    content=path.read_bytes()
    colors,coverage=step_surface_appearance(content)
    if not colors or not coverage or coverage[1]:
        raise ValueError(code+" 颜色缺失或覆盖未知，先回查原厂/立创模型")
    dims=measure(path)
    if digest(path)!=hashlib.sha256(content).hexdigest():
        raise ValueError("测量期间原始模型发生改变")
    rx,ry,rz=(float(v) for v in model["c_rotation"].split(","))
    if rx or ry or rz%90:
        raise ValueError("非正交姿态须独立核对")
    angle=(rz-pattern["comparison"]["vendor_to_board_deg"])%360
    x,y,z=dims["size_mm"]
    mx,my,_=[(a+b)/2 for a,b in zip(dims["min_mm"],dims["max_mm"])]
    # Center corrections are limited to symmetric pin fields. No reflection is permitted.
    pads=pattern["pads"]
    cx=(min(p["x"] for p in pads.values())+max(p["x"] for p in pads.values()))/2
    cy=-(min(p["y"] for p in pads.values())+max(p["y"] for p in pads.values()))/2
    for _ in range(int(angle/90)):
        x,y=y,x
        mx,my=-my,mx
    if abs(cx)>.02 or abs(cy)>.02 or not (0<x<150 and 0<y<150 and .02<z<150):
        raise ValueError("非中心对称或模型尺度异常，须独立设置原点")
    plated=any(p["drill"] for p in pads.values())
    dz=0 if plated else -dims["min_mm"][2]
    if plated and not dims["min_mm"][2]<0<dims["max_mm"][2]:
        raise ValueError(code+" 插件模型未跨越 PCB 顶面，需核插深")
    # Byte-preserving mounting: never recreate geometry or fill in a colour.
    info={"source_uuid":key,"file":code+".step","sha256":hashlib.sha256(content).hexdigest(),
          "colors":len(colors),"surface_coverage":list(coverage),"angle":angle,
          "offset_mm":[cx-mx,cy-my,dz],"size_mm":[x,y,z],
          "check_by_eye":"坐标按包围盒中心校正。另核引脚 1、最低接触面、装配间隙和 AD 视口。"}
    return info,content


def shape_name(code,parts):
    return "PKG_"+code+"_"+str(len(parts))


def symbol(lib,item,row,contract,slots):
    from altium_monkey import AltiumSchPin,PinOrientation,PinElectrical,LineWidth
    def token(value):
        label=f"SLOT{len(slots):06d}"
        slots[label.encode("ascii")]=strict_value(value)
        return label
    name=contract["name"]
    part=lib.add_symbol(name,description=token(contract["description"]))
    pins=contract["pins"]
    if contract.get("drawing"):
        import functional_sheet
        units=functional_sheet.body(part,item,pins)
        if units!=contract["drawing"]:
            raise ValueError("功能符号与分件记录冲突")
        height,width=200,200
    else:
        half=(len(pins)+1)//2
        height=max(100,half*50+40)
        # Reserve room for both banks of pin names and the inward stubs.
        width=50*math.ceil(max(180,max(len(k) for k in pins.values())*63+100)/50)
        if item["kind"] in ("R","C"):
            height=40
            width=100
        if item["kind"]=="C":
            for sign in (-1,1):
                part.add_line(sign*width,0,sign*18,0,color=0x800000,line_width=LineWidth.SMALL)
                part.add_line(sign*18,-48,sign*18,48,color=0x800000,line_width=LineWidth.SMALL)
        else:
            part.add_rectangle(-width,-height,width,height,color=0x800000,area_color=0xE1F5FF,line_width=LineWidth.SMALL)
        ordered=list(pins)
        for i,p in enumerate(ordered):
            left=i<half
            y=0 if len(pins)<=2 else ((half-1)*50-(i if left else len(pins)-1-i)*100)
            # Project policy keeps all library pins passive. Functional roles stay in the graph.
            electrical=PinElectrical.PASSIVE
            pin=AltiumSchPin(designator=p,name=pins[p],x=-width if left else width,y=y,
                             orientation=PinOrientation.LEFT if left else PinOrientation.RIGHT,length=100,
                             electrical_type=electrical,name_visible=item["kind"] not in ("R","C"))
            part.add_pin(pin)
    prefix={"R":"R","C":"C","PORT":"J","L":"L","LED":"D","D":"D"}.get(item["kind"],"U")
    part.add_designator(prefix+"?",x=-width,y=height+30)
    for j,(field,text) in enumerate(contract["parameters"].items()):
        part.add_parameter(field,token(text),x=-width,y=-height-140-60*j,is_hidden=field!="Comment")
    part.add_footprint(contract["pattern"],library_name="Engineering.PcbLib")


def pattern(lib,intent,target,model_bytes):
    from altium_monkey.altium_pcb_enums import PadShape
    from altium_monkey.altium_record_types import PcbLayer
    scale=1000/25.4
    model=intent["model"]
    x,y,z=model["size_mm"]
    dx,dy,dz=model["offset_mm"]
    fp=lib.add_footprint(intent["pattern"],height=f"{z:.4f}mm",description=intent["code"]+" engineering candidate")
    for pin,p in intent["pads"].items():
        hole=p["drill"]
        fp.add_pad(designator=pin,position_mils=(p["x"]*scale,-p["y"]*scale),width_mils=p["width"]*scale,
                   height_mils=p["height"]*scale,layer=PcbLayer.MULTI_LAYER if hole else PcbLayer.TOP,
                   shape=PadShape.RECTANGLE if p["shape"]=="rect" else PadShape.CIRCLE,
                   hole_size_mils=hole*scale,plated=bool(hole))
    marker=intent["pads"].get("1")
    if marker and len(intent["pads"])>2:
        s=1 if marker["x"]>0 else -1
        a=(marker["x"]+s*(marker["width"]/2+.48))*scale
        b=-marker["y"]*scale
        fp.add_track((a,b-6),(a,b+6),width_mils=6,layer=PcbLayer.TOP_OVERLAY)
    model_ref=lib.add_embedded_model(name=model["file"],model_data=model_bytes,model_source="Supplier")
    fp.add_embedded_3d_model(model_ref,location_mils=(dx*scale,dy*scale),rotation_z_degrees=model["angle"],
                             standoff_height_mils=dz*scale,overall_height_mils=z*scale,
                             bounds_mils=(-x*scale/2,-y*scale/2,x*scale/2,y*scale/2),name=intent["code"])
    with (target/model["file"]).open("xb") as stream:
        stream.write(model_bytes)


def pcb_check(source,contracts):
    from altium_monkey import AltiumPcbLib
    pcb=AltiumPcbLib.from_file(source)
    grouped=model_groups(pcb)
    saved={foot.name:foot for foot in pcb.footprints}
    if len(pcb.footprints)!=len(contracts) or set(saved)!={e["pattern"] for e in contracts.values()}:
        raise ValueError("PcbLib 封装目录与冻结对象不同")
    result={}
    for contract in contracts.values():
        fp=saved[contract["pattern"]]
        pads={p.designator:p for p in fp.pads}
        if len(pads)!=len(fp.pads) or set(pads)!=set(contract["pads"]):
            raise ValueError("焊盘脚号或数量不一致")
        for k,p in pads.items():
            ideal=contract["pads"][k]
            raw=(p.x_mils,-p.y_mils,p.top_width/10000,p.top_height/10000,p.hole_size/10000)
            if any(abs(a*.0254-ideal[field])>.001 for a,field in zip(raw,("x","y","width","height","drill"))):
                raise ValueError(f"{fp.name} 焊盘 {k} 位置、尺寸或孔径不一致")
        body,=fp.component_bodies
        if not body.model_is_embedded or body.body_override_color:
            raise ValueError("缺内嵌模型或开启实体覆盖色 "+fp.name)
        payload=unique_payload(pcb,grouped[body.model_id.casefold()])
        expected=contract["model"]
        actual=[body.model_2d_x,body.model_2d_y,body.model_3d_dz]
        if (any(abs(v*.0254/10000-t)>.001 for v,t in zip(actual,expected["offset_mm"]))
                or not math.isclose(body.model_3d_rotz%360,expected["angle"],abs_tol=.001)
                or any((body.model_3d_rotx,body.model_3d_roty,body.model_2d_rotation,body.standoff_height))):
            raise ValueError("模型保存态安装变换与预期不符 "+fp.name)
        if hashlib.sha256(payload).hexdigest()!=expected["sha256"] or (source.parent/"steps"/expected["file"]).read_bytes()!=payload:
            raise ValueError("源、独立与内嵌 STEP 身份不一致 "+fp.name)
        result[fp.name]={"pads":len(pads),"embedded_sha256":expected["sha256"],
                         "rotation_z":body.model_3d_rotz,"mount":[body.model_2d_x,body.model_2d_y,body.model_3d_dz,body.standoff_height]}
    return result


def candidate(graph,rows,assets,out):
    from altium_monkey import AltiumPcbLib,AltiumSchLib
    verify_graph(graph)
    sch,pcb=AltiumSchLib(),AltiumPcbLib()
    values={}
    contracts={}
    models={}
    for ref,item in graph["parts"].items():
        code=item.get("sourcing",{}).get("lcsc_code")
        if not code or not re.fullmatch(r"C[1-9]\d*",code):
            raise ValueError("AD 候选要求逐项准确物料编号 "+ref)
        row=rows[code]
        identity=item["sourcing"]
        if (any(row.source.get(k)!=identity[k] for k in ("brand","mpn","package","product_url","lcsc_code"))
                or row.lcsc_code!=code or row.mating is not None):
            raise ValueError("AD 字段与图中物料不一致或需配对件专项 "+ref)
        package=graph["land_patterns"][ref]
        pin_names={k:(k if item["kind"]=="PORT" else v) for k,v in item["names"].items()}
        if not all(v.isascii() for v in pin_names.values()):
            raise ValueError("非 ASCII 原生二进制脚名另需专项验证")
        name="PART_"+code
        if name in contracts:
            if contracts[name]["pads"]!=package["pads"] or contracts[name]["pins"]!=pin_names:
                raise ValueError("同一货号的引脚或焊盘定义冲突")
            contracts[name]["refs"].append(ref)
            continue
        model,step=step_evidence(assets,code,package)
        models[code]=step
        contract={"name":name,"pattern":shape_name(code,pin_names),"code":code,"pins":pin_names,
                  "pads":package["pads"],"description":row.specific_description,"refs":[ref],"model":model,
                  "parameters":{"Comment":row.ad_comment,"MPN":identity["mpn"],"Brand":identity["brand"],
                                "LCSC":code,"Package":row.package,"Description":row.specific_description}}
        if graph.get("channels") or graph.get("logic"):
            import functional_sheet
            contract["drawing"]=functional_sheet.symbol_data(item)
        if row.generic_description:
            contract["parameters"]["Generic"]=row.generic_description
        contracts[name]=contract
        symbol(sch,item,row,contract,values)
    with (out/"expected.json").open("x",encoding="utf-8") as stream:
        json.dump({"schema":"candidate-library-v1","snapshot":graph["snapshot"],"items":contracts},stream,
                  indent=2,ensure_ascii=False)
    steps=out/"steps"
    steps.mkdir()
    for code,data in models.items():
        pattern(pcb,contracts["PART_"+code],steps,data)
    schfile=out/"Engineering.SchLib"
    pcbfile=out/"Engineering.PcbLib"
    sch_save(sch,schfile,values)
    pcb.save(pcbfile)
    return {"state":"offline_candidate","symbols":sch_check(schfile,contracts),
            "footprints":pcb_check(pcbfile,contracts),"graph_sha256":graph["snapshot"],
            "sha256":{"sch":digest(schfile),"pcb":digest(pcbfile),"expected":digest(out/"expected.json")},
            "scope":"新建的离线试验库。尚未原生编译或核 AD 视口，未完成装配落脚及量产复核，未合入任何共享库。"}
