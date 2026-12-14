"""Project-owned AD routing rules. Only the known new-board template is writable."""
import math
import re
import struct


def wanted(layout):
    w=layout["trace_mm"]
    rules={"Width":dict.fromkeys(("MINLIMIT","MAXLIMIT","PREFEREDWIDTH"),w),
           "RoutingVias":{prefix+key:value for key,value in
              [("WIDTH",layout["via_mm"]),("HOLEWIDTH",layout["hole_mm"])]
              for prefix in ("","MIN","MAX")},
           "Clearance":dict.fromkeys(("GAP","GENERICCLEARANCE"),layout["clearance_mm"])}
    gaps={p["gap_mm"]for p in layout.get("pairs",[])}
    if gaps:
        if len(gaps)!=1:
            raise ValueError("不同差分间距须分作用域，不写单一 All 规则")
        rules["DiffPairsRouting"]=dict.fromkeys(("MINLIMIT","MAXLIMIT","MOSTFREQGAP"),gaps.pop())
        for layer in ["TOPLAYER","BOTTOMLAYER",*(f"MIDLAYER{i}" for i in range(1,31))]:
            for limit in ("MINWIDTH","MAXWIDTH","PREFWIDTH"):
                rules["DiffPairsRouting"][layer+"_"+limit]=w
    return rules


def records(data):
    offset=0
    while offset<len(data):
        if offset+6>len(data):
            raise ValueError("Rules6 记录头截断")
        tag,n=struct.unpack_from("<HI",data,offset)
        offset+=6
        if not n or n>len(data)-offset or data[offset+n-1]!=0:
            raise ValueError("Rules6 长度错误")
        yield tag,data[offset:offset+n-1].split(b"|")
        offset+=n


def routing_rules(data,layout,*,author=False):
    target=wanted(layout)
    seen=set()
    result=bytearray()
    for tag,fields in records(data):
        values={}
        for i,entry in enumerate(fields):
            key,sep,value=entry.partition(b"=")
            if not sep:
                continue
            token=key.decode("ascii")
            if token in values and token in {"RULEKIND","ENABLED","SCOPE1EXPRESSION","SCOPE2EXPRESSION","NETSCOPE","VIASTYLE"}:
                raise ValueError("Rules6 重复字段 "+token)
            values[token]=(i,value)
        kind=values.get("RULEKIND",(0,b""))[1].decode("ascii")
        if kind in target:
            limits=target[kind]
            scope={"ENABLED":b"TRUE","SCOPE1EXPRESSION":b"All","SCOPE2EXPRESSION":b"All",
                   "NETSCOPE":b"DifferentNets" if kind=="Clearance" else b"AnyNet"}
            if kind=="RoutingVias":
                scope["VIASTYLE"]=b"Through Hole"
            if (kind in seen or any(values.get(k,(None,None))[1]!=v for k,v in scope.items())
                    or not limits.keys()<=values.keys()):
                raise ValueError("Rules6 缺字段、重复或作用域冲突 "+kind)
            seen.add(kind)
            for k,mm in limits.items():
                key=k.encode("ascii")+b"="
                if sum(field.startswith(key)for field in fields)!=1:
                    raise ValueError("Rules6 重复尺寸 "+kind+"."+k)
                index,old=values[k]
                mil=round(mm/.0254,4)
                if author:
                    fields[index]=key+(f"{mil:.4f}mil").encode("ascii")
                elif (not re.fullmatch(rb"[0-9]+(?:\.[0-9]+)?mil",old) or
                      not math.isclose(float(old[:-3]),mil,rel_tol=0,abs_tol=1e-7)):
                    raise ValueError("Rules6 保存尺寸与布线约束不符 "+kind+"."+k)
        raw=b"|".join(fields)+b"\x00"
        result.extend(struct.pack("<HI",tag,len(raw))+raw)
    if seen!=set(target):
        raise ValueError("Rules6 缺少布线规则 "+str(sorted(set(target)-seen)))
    return bytes(result) if author else sorted(seen)
