"""Canonical, pin-numbered design, shared by synthesis, sourcing, ECAD and simulation.

Nets are identifiers, never vendor expressions. Values are SI numbers, never SPICE text.
"""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import re

SCHEMA = "hardware-brief-v1"
GRAPH = "hardware-pin-graph-v1"
NET = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,39}\Z")
REF = re.compile(r"[A-Z][A-Z0-9_]{0,14}[0-9]\Z")
PAD = re.compile(r"[A-Za-z0-9]{1,8}\Z")
PASSIVE = {"R": "ohm", "C": "F", "L": "H"}
COUNTS = {"R": 2, "C": 2, "L": 2, "D": 2, "LED": 2, "NPN": 3, "PNP": 3, "NMOS": 3, "PMOS": 3}
KINDS = set(COUNTS) | {"IC", "PORT", "TP", "X"}
PART_FIELDS = {"kind", "value", "pins", "names", "package", "role", "mpn", "models", "section",
               "tolerance", "min_rating", "source", "variant", "symbol", "block", "purpose",
               "choices", "position", "side", "id", "interface", "supply", "pin_roles"}
DEVICE_FIELDS = {"package", "names", "models", "mpn", "role", "kind", "source", "symbol", "pin_roles","choices"}
HEADER_FIELDS = {"schema", "id", "revision", "variant", "intent", "ports", "parts", "devices",
                 "blocks", "tests", "search", "packages", "board", "evidence", "requirements",
                 "stock", "assumptions", "intent_mode", "hold", "owner", "budget", "notes",
                 "priorities", "input_kind", "behavior"}


def fingerprint(data):
    text = json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_fields(row, keys, path):
    if not isinstance(row, dict):
        raise ValueError(f"{path} 需要对象")
    extra = set(row) - keys
    if extra:
        raise ValueError(f"{path} 含未识别的字段 {', '.join(sorted(extra))}")


def number(value, label, *, positive=False, nonnegative=False):
    if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 1e15:
        raise ValueError(f"{label} 必须是有限的 SI 数值")
    if (positive and value <= 0) or (nonnegative and value < 0):
        raise ValueError(f"{label} 超出物理范围")
    return float(value)


def clean(value, label, size=160):
    if (not isinstance(value, str) or not value.strip() or len(value) > size
            or any(ord(c) < 32 for c in value) or "\ufffd" in value):
        raise ValueError(f"{label} 缺失、超长或文本受损")
    return value.strip()


def name(value, label="网络"):
    if not isinstance(value, str) or not NET.fullmatch(value):
        raise ValueError(f"{label} 应是字母开头的短英文标识，名称和单位分开")
    return value


def si_label(kind, value):
    suffix = {"R": "R", "C": "F", "L": "H"}[kind]
    for multi, symbol in [(1e9,"G"),(1e6,"M"),(1e3,"k"),(1,""),(1e-3,"m"),(1e-6,"u"),
                          (1e-9,"n"),(1e-12,"p"),(1e-15,"f")]:
        if value >= multi * (1-1e-12):
            unit = symbol if kind == "R" and symbol else symbol+suffix
            return f"{value/multi:.9g}{unit}"
    raise ValueError("元件标称值小于可表达范围")


def pin_map(raw, path):
    if isinstance(raw,list):
        raw = {str(i+1): value for i,value in enumerate(raw)}
    if (not isinstance(raw,dict) or not 1 <= len(raw) <= 160 or
            any(not isinstance(key,str) or not PAD.fullmatch(key) for key in raw)):
        raise ValueError(f"{path} 需要非空的实际脚号表")
    return dict(raw)


def validate_brief(brief):
    check_fields(brief, HEADER_FIELDS, "工程需求")
    if brief.get("schema") != SCHEMA:
        raise ValueError("需要 hardware-brief-v1，详见 design-realization.md")
    for key in ("id", "revision", "variant", "intent"):
        clean(brief.get(key), key, 512 if key=="intent" else 80)
    if brief.get("input_kind","example") not in ("example","provided"):
        raise ValueError("input_kind 只能为 example 或 provided")
    for field in ("parts","ports","devices","packages","board","stock"):
        if field in brief and not isinstance(brief[field],dict):
            raise ValueError(f"{field} 需要对象")
    for field in ("blocks","tests","search","assumptions","requirements","evidence"):
        if field in brief and not isinstance(brief[field],list):
            raise ValueError(f"{field} 需要数组")
    if "behavior" in brief:
        if not isinstance(brief["behavior"],dict) or any(brief.get(k) for k in ("blocks","parts","search","tests")):
            raise ValueError("端口行为综合不能混入预置接线、功能模块或覆盖生成试验")
    elif not brief.get("parts") and not brief.get("blocks"):
        raise ValueError("缺少功能块或明确连接的器件")
    if len(brief.get("search",[]))>32 or len(brief.get("tests",[]))>48:
        raise ValueError("超过单次搜索组数或试验数上限")
    for pack,spec in brief.get("packages",{}).items():
        name(pack,"封装键")
        if not isinstance(spec,dict):
            raise ValueError("封装定义必须为对象")
    if len(brief.get("blocks",[]))>32:
        raise ValueError("工作态一次最多 32 个功能块，更多对象先按接口拆分")
    for key,device in brief.get("devices",{}).items():
        name(key, "器件定义")
        check_fields(device, DEVICE_FIELDS, key)
        if not device.get("names"):
            raise ValueError(f"{key} 需要物理脚号及名称映射")
    if set(brief.get("parts",{})) & set(brief.get("ports",{})):
        raise ValueError("端口与器件存在重复位号")


def normalize_part(ref, raw, definitions):
    if not REF.fullmatch(ref):
        raise ValueError(f"非法位号 {ref}，使用 R1、U2 或 J3 等")
    check_fields(raw, PART_FIELDS, ref)
    item = deepcopy(raw)
    if item.get("id") is not None:
        key = name(item["id"], "器件定义")
        if key not in definitions:
            raise ValueError(f"{ref} 缺器件定义 {key}")
        default = definitions[key]
        if any(field in item and item[field]!=value for field,value in default.items()):
            raise ValueError(f"{ref} 不允许局部覆盖已冻结的 {key} 身份、模型或脚位")
        item = {**deepcopy(default),**item}
    kind = item["kind"]
    if kind not in KINDS:
        raise ValueError(f"{ref} 无法识别器件类别 {kind}，特殊器件用 IC 或 X 并给出实际脚位")
    pins = pin_map(item["pins"],ref)
    for pin,net in pins.items():
        if net is not None:
            name(net,f"{ref}.{pin}")
    pins = dict(sorted(pins.items(), key=lambda pair:(len(pair[0]),pair[0])))
    if kind in COUNTS and len(pins)!=COUNTS[kind]:
        raise ValueError(f"{ref} 实际引脚数与 {kind} 不符")
    if kind=="TP" and len(pins)!=1:
        raise ValueError(f"{ref} 测试点需要单一网络")
    if kind in COUNTS and (None in pins.values() or len(set(pins.values()))<2):
        raise ValueError(f"{ref} 引脚缺网或本体被短接")
    if kind in PASSIVE:
        item["value"]=number(item.get("value"),ref,positive=True)
        tolerance=number(item.get("tolerance",0),ref+" 容差",nonnegative=True)
        if tolerance>=1:
            raise ValueError(f"{ref} 容差为小于 1 的比例")
        item["display"]=si_label(kind,item["value"])
    else:
        item["display"]=clean(item.get("mpn") or item.get("value") or kind,ref+" 标识",66)
    item["package"]=name(item.get("package") or (kind+"0603" if kind in {"R","C"} else
                         f"HDR{len(pins)}" if kind=="PORT" else "UNASSIGNED"),ref+" 封装键")
    if "names" in item:
        names=pin_map(item["names"],ref+" 脚名")
        if set(names)!=set(pins):
            raise ValueError(f"{ref} 物理脚号和名称定义不同")
        for pin,label in names.items():
            clean(label,ref+" 脚名",30)
            if (label.upper() in {"NC","DNC","DNU"} and pins[pin] is not None):
                raise ValueError(f"{ref}.{pin} 为 {label}，禁止挂接信号")
    elif kind in ("IC","X","D","LED","NPN","PNP","NMOS","PMOS"):
        raise ValueError(f"{ref} 需要明确极性或管脚定义")
    else:
        names={pin:net or "NC" for pin,net in pins.items()} if kind=="PORT" else {pin:pin for pin in pins}
    roles=item.get("pin_roles",{})
    if not isinstance(roles,dict) or set(roles)-set(pins):
        raise ValueError(f"{ref} 引脚功能超出实际脚位")
    for pin,role in roles.items():
        if role not in ("input","output","passive","open_collector","bidirectional","power_in","power_out",
                        "tri_state","unconnected"):
            raise ValueError(f"{ref}.{pin} 不支持的引脚功能 {role}")
        if role=="unconnected" and pins[pin] is not None:
            raise ValueError(f"{ref}.{pin} 预期悬空")
    if "models" in item:
        if not isinstance(item["models"],list) or not item["models"]:
            raise ValueError(f"{ref} models 需要列出物理器件的所有模型单元")
        used=set()
        for unit in item["models"]:
            if not isinstance(unit,dict) or not isinstance(unit.get("order"),list):
                raise ValueError(f"{ref} 必须给模型端口与管脚顺序 order")
            if len(set(unit["order"]))!=len(unit["order"]):
                raise ValueError(f"{ref} 模型重复引用同一物理引脚，须分别列出三个端或多脚映射")
            for i,pin in enumerate(unit["order"]):
                if (unit.get("type")=="nand2" and i==2 and len(unit["order"])==5
                        and pin in pins and pins[pin] is None and roles.get(pin)=="unconnected"
                        and all(pins.get(p)=="GND" for p in unit["order"][:2])):
                    continue
                if pin not in pins or pins[pin] is None:
                    raise ValueError(f"{ref} 模型引用了未知或悬空引脚 {pin}")
                used.add(pin)
        missing={p for p,net in pins.items() if net is not None}-used
        if missing:
            raise ValueError(f"{ref} 已连接脚位没有进入模型 {sorted(missing)}")
    if item.get("kind") not in PASSIVE:
        if any(pins[k] is None and roles.get(k) in ("power_in","power_out") for k in pins):
            raise ValueError(f"{ref} 的电源脚不能是 NC")
        if item.get("mpn") and ("?" in item["mpn"] or any(s in item["mpn"] for s in ("待核实","TBD"))):
            raise ValueError("完整订购号不能使用占位值")
    item.update(pins=pins,names=names)
    return item


def make_graph(brief, parts, tests, decisions):
    if not parts or len(parts)>256:
        raise ValueError("单次设计需 1 至 256 个独立位号")
    result={}
    nets=defaultdict(list)
    drivers=defaultdict(list)
    spelling={}
    for ref,part in parts.items():
        row=normalize_part(ref,part,brief.get("devices",{}))
        result[ref]=row
        for pin,net in row["pins"].items():
            if net is None:
                continue
            if net.casefold() in spelling and spelling[net.casefold()]!=net:
                raise ValueError(f"网络仅大小写不同，SPICE 将合并 {net} 和 {spelling[net.casefold()]}")
            spelling[net.casefold()]=net
            nets[net].append([ref,pin])
            if row.get("pin_roles",{}).get(pin) in ("output","power_out"):
                drivers[net].append(ref+"."+pin)
    for net,links in nets.items():
        if len(links)<2:
            raise ValueError(f"悬空网络 {net}，仅 {links[0]}，外部连接请明确建端口")
        if len(drivers[net])>1:
            raise ValueError(f"多个推挽输出相连 {net}: {drivers[net]}")
    if not nets:
        raise ValueError("缺少连接的网络")
    design={"schema":GRAPH,"project":{k:brief[k] for k in ("id","revision","variant","intent")},
            "input_kind":brief.get("input_kind","example"),"parts":result,"nets":dict(nets),
            "tests":tests,"choices":decisions,"assumptions":brief.get("assumptions",[]),
            "limits":brief.get("requirements",[]),"packages":brief.get("packages",{}),
            "board":brief.get("board",{}),"brief_sha256":fingerprint(brief)}
    return design


def freeze(graph):
    return fingerprint({k:v for k,v in graph.items() if k!="snapshot"})


def verify_graph(graph):
    if graph.get("schema")!=GRAPH or not graph.get("snapshot") or freeze(graph)!=graph["snapshot"]:
        raise ValueError("设计数据的版本或摘要已改变")
    actual=defaultdict(list)
    for ref,item in graph["parts"].items():
        for pin,net in item["pins"].items():
            if net is not None:
                actual[net].append((ref,pin))
    expected={key:sorted(tuple(x) for x in values) for key,values in graph["nets"].items()}
    if {k:sorted(v) for k,v in actual.items()}!=expected:
        raise ValueError("逐脚网络与连接表不一致")
    return graph
