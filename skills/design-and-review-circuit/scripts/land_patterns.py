"""Physical pad contracts in mm, with optional comparison to exact supplier-asset packets."""
import json
import math
from pathlib import Path
import re

from design_graph import check_fields, clean, digest, fingerprint, name, number, PAD


def pad(x,y,width,height,drill=0,shape="rect"):
    return {"x":round(x,5),"y":round(y,5),"width":round(width,5),"height":round(height,5),
            "shape":shape,"drill":round(drill,5)}


def canonical_pads(raw):
    if not isinstance(raw,dict) or not raw:
        raise ValueError("封装必须有编号焊盘")
    result={}
    for pin,item in raw.items():
        if not PAD.fullmatch(pin):
            raise ValueError("不支持无标识的焊盘")
        check_fields(item,{"x","y","width","height","shape","drill"},pin)
        shape=item.get("shape","rect")
        x,y=[number(item[k],pin+" 坐标") for k in ("x","y")]
        w,h=[number(item[k],pin+" 尺寸",positive=True) for k in ("width","height")]
        d=number(item.get("drill",0),pin+" 孔径",nonnegative=True)
        if (shape not in {"rect","circle","oval"} or (shape=="circle" and w!=h)
                or max(abs(x),abs(y),w,h)>300 or min(w,h)<.05 or d>=min(w,h)):
            raise ValueError(f"{pin} 焊盘形状、最小尺寸或孔径冲突")
        if any(abs(q["x"]-x)<(q["width"]+w)/2 and abs(q["y"]-y)<(q["height"]+h)/2 for q in result.values()):
            raise ValueError("不同编号的焊盘外接矩形重叠，需独立核特殊封装")
        result[pin]=pad(x,y,w,h,d,shape)
    return result


def builtin(item):
    """Conservative starting geometry, NOT proof of the selected package or assembler process."""
    family=item["package"]
    if family in ("R0603","C0603","R1206","C1206","R0805","C0805","L0603","L0805"):
        centers,width,height={"0603":(1.5,.85,.95),"0805":(1.95,1.05,1.4),"1206":(3.0,1.25,1.75)}[family[1:]]
        return {"1":pad(-centers/2,0,width,height),"2":pad(centers/2,0,width,height)}
    if item["kind"]=="PORT" and family=="HDR"+str(len(item["pins"])):
        n=len(item["pins"])
        return {str(i+1):pad((i-(n-1)/2)*2.54,0,1.7,1.7,1.10,"rect" if not i else "circle") for i in range(n)}
    return None


def supplier(source,code):
    path=Path(source)/code/"easyeda_raw.json"
    if not path.exists():
        return None
    if path.resolve().parent!=Path(source).resolve()/code or path.stat().st_size>16_000_000:
        raise ValueError("供应资产不是指定目录内的单一快照")
    data=json.loads(path.read_text(encoding="utf-8-sig"))["result"]
    if data["lcsc"]["number"]!=code:
        raise ValueError("供应封装与候选 C 号不一致")
    package=data["packageDetail"]["dataStr"]
    x0,y0=(float(package["head"][k]) for k in ("x","y"))
    pads={}
    for shape in package["shape"]:
        if not isinstance(shape,str) or not shape.startswith("PAD~"):
            continue
        fields=shape.split("~")
        tag=fields[8]
        if tag in pads or len(fields)<12 or fields[6] not in ("1","11") or float(fields[11])%180:
            raise ValueError("遇到旋转、多岛或未识别供应封装，请显式核实并另给焊盘依据")
        x,y,w,h=map(float,fields[2:6])
        hole=2*float(fields[9] or 0)
        if (hole>0)!=(fields[6]=="11"):
            raise ValueError("供应插件层和孔径矛盾")
        shape={"RECT":"rect","ELLIPSE":"circle","OVAL":"oval"}.get(fields[1])
        if not shape or (hole and float(fields[13] or 0)>0):
            raise ValueError("槽孔或自定义焊盘应回原厂图单独建库")
        pads[tag]=pad((x-x0)*.254,(y-y0)*.254,w*.254,h*.254,hole*.254,shape)
    pin_names={}
    for block in (data.get("subparts") or [data]):
        for symbol in block.get("dataStr",{}).get("shape",[]):
            if isinstance(symbol,str) and symbol.startswith("P~"):
                tokens=symbol.split("^^")
                if len(tokens)<5:
                    raise ValueError("供应资产中缺少实际符号脚名")
                num=tokens[0].split("~")[3]
                label=tokens[3].split("~")[4]
                if num in pin_names and pin_names[num]!=label:
                    raise ValueError("同号引脚存在相互矛盾的供应符号名")
                pin_names[num]=label
    return {"supplier_code":code,"sha256":digest(path),"name":data["packageDetail"]["title"],
            "symbol_pins":pin_names,
            "pads":canonical_pads(pads)}


def compare_pads(actual,reference):
    if set(actual)!=set(reference):
        raise ValueError("供应封装与设计物理脚号集合不同")
    ranking=[]
    for angle in (0,90,180,270):
        worst=0
        dimensions=0
        for k,a in actual.items():
            b=reference[k]
            x,y=b["x"],b["y"]
            w,h=b["width"],b["height"]
            for _ in range(angle//90):
                x,y,w,h=-y,x,h,w
            worst=max(worst,math.hypot(a["x"]-x,a["y"]-y))
            dimensions=max(dimensions,abs(w-a["width"]),abs(h-a["height"]),abs(b["drill"]-a["drill"]))
        ranking.append((worst,dimensions,angle))
    delta,size,turn=min(ranking)
    return {"center_delta_mm":round(delta,5),"size_delta_mm":round(size,5),"vendor_to_board_deg":turn,
            "review":delta>.05 or size>.05 or any(a["shape"]!=reference[k]["shape"] for k,a in actual.items())}


def resolve(graph,assets=None):
    output={}
    for ref,item in graph["parts"].items():
        key=item["package"]
        external=graph.get("packages",{}).get(key)
        code=item.get("sourcing",{}).get("lcsc_code")
        record=None
        if assets and code:
            if not re.fullmatch(r"C[1-9]\d*",code):
                raise ValueError("供应资产仅按核对后的准确 C 号定位")
            record=supplier(assets,code)
        if external is not None:
            check_fields(external,{"source","pads","mpn"},key)
            source=clean(external.get("source"),key+" 焊盘依据",250)
            mpn=item.get("sourcing",{}).get("mpn") or item.get("mpn")
            if external.get("mpn") and external["mpn"]!=mpn:
                raise ValueError(f"{ref} 封装依据型号与图纸不符")
            pads=canonical_pads(external["pads"])
            origin="declared"
        elif record:
            source="供应封装 "+record["supplier_code"]+" / "+record["name"]
            pads=record["pads"]
            origin="supplier"
        else:
            pads=builtin(item)
            origin="provisional" if pads else "missing"
            source="实验用通用焊盘，待核原厂与装配能力" if pads else "未分配"
        if pads and set(pads)!=set(item["pins"]):
            raise ValueError(f"{ref} 符号与封装脚号不能一一对应")
        keyref=key+"_"+fingerprint(pads)[:8] if pads else None
        info={"package":key,"library_key":keyref,"pads":pads,"source":source,"basis":origin,
              "model_mount":"not_verified"}
        if record:
            observed=record["symbol_pins"]
            if observed and set(observed)!=set(item["pins"]):
                raise ValueError(f"{ref} 供应符号和设计针号不同，须核原厂脚位")
            if item["kind"]=="IC":
                def pin_alias(label,connected):
                    return "GND" if label=="V-" and connected=="GND" else label
                different=[pin for pin in item["pins"] if
                    pin_alias(observed.get(pin),item["pins"][pin])!=item["names"][pin]]
                if different:
                    raise ValueError(f"{ref} 供应符号与设计脚名不一致 {different}，请按准确原厂订购号消歧")
            info["supplier"]={k:v for k,v in record.items() if k!="pads"}
            info["comparison"]=compare_pads(pads,record["pads"])
            if info["comparison"]["center_delta_mm"]>.30:
                raise ValueError(f"{ref} 供应焊盘与声明中心不符，需在装配方向下人工复核")
        output[ref]=info
    return output
