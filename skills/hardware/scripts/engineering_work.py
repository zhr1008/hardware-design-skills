"""把已有风险策略、原书、工程实例和专项执行接在同一个只读工作态。"""
import hashlib
import json
import math
from contextlib import closing
from pathlib import Path
import re
import sqlite3
import subprocess
import sys

import circuit_methods
import design_studies
import engineering_decision as decision
import engineering_iteration as iteration
import hardware_tool
import knowledge
import reading_map
import reference_index as shelf
import task_sources


ROOT = Path(__file__).resolve().parents[1]
PLAY = ROOT / "assets" / "engineering-playbook.json"
OPERATIONS = {
    "architecture": [], "analog": ["spice-run"], "filters": ["spice-run"], "conversion": ["spice-run"],
    "power": ["spice-run"], "pdn": ["bench-check"], "power-path": ["bench-check"],
    "protection": ["ad-saved"], "si": ["bench-check"], "layout": ["ad-saved","kicad-native-check"],
    "emc": ["bench-check"], "thermal": ["bench-check"], "mcu": ["bench-check"],
    "open-drain": ["bench-check"], "substitution": ["sourcing-lock-check"],
    "simulation": ["spice-run"], "bench": ["bench-check"],
    "manufacturing": ["bom-batch-check","assembly-check","release-check"], "rf":["bench-check"],
    "mechanical":["board-step-check"], "wiring":["ad-saved","wiring-label-check"],
    "library":["library-link-check","board-step-check"], "reliability":["bench-check"],
}


def playbook():
    data = json.loads(PLAY.read_text(encoding="utf-8"))
    if data.get("version") != 1 or data["topics"].keys() != OPERATIONS.keys():
        raise ValueError("工程方法表和专项入口不匹配")
    return data


def first_unique(values):
    return list(dict.fromkeys(values))


def route(flow, intent, model, focus, book):
    # 优先明确对象，不把阶段兜底主题排在实际故障之前。
    priority = []
    if focus:
        if focus not in book["topics"]:
            raise ValueError("可选专题：" + ", ".join(book["topics"]))
        priority.append(focus)
    if model:
        if model not in design_studies.STUDIES:
            raise ValueError("可选算例：" + ", ".join(design_studies.STUDIES))
        selected=design_studies.STUDIES[model]
        priority.extend(selected.get("linked",[selected["theme"]]))
    positive = task_sources.positive_intent(intent)
    hits = []
    for key,spec in book["topics"].items():
        words = [k for k in spec["keywords"] if decision.matches(positive,k)]
        if words:
            hits.append((-len(words), -max(map(len,words)), key))
    priority.extend(k for _,_,k in sorted(hits))
    extracted = [t["id"] for t in flow["knowledge_route"]["themes"]]
    generic = reading_map.load_map()["by_mode"][flow["mode"]]
    all_topics = first_unique(priority + [k for k in extracted if k not in generic] + generic)
    return all_topics


def recommend(keys, intent, model, *, excluded=None):
    """先找工况对应的模型，再允许窄项估算。不能由所属领域反推任务。"""
    text = task_sources.positive_intent(intent)
    def has(*terms):
        return decision.intent_matches(text, terms)
    conditions = [
        ("tia-stage", has("光电二极管", "光电流", "光敏二极管", "跨阻放大", "光电接收", "photodiode", "transimpedance")
                      or (has("光敏") and has("电流", "电压"))),
        ("hysteresis", has("反相比较器", "比较器", "comparator") and
                       has("滞回", "迟滞", "双门限", "施密特", "滞环", "hysteresis")),
        ("sk-lowpass", (has("Sallen-Key", "Sallen Key", "赛伦") or
                        (has("二阶", "2阶") and has("低通") and has("巴特沃斯", "Butterworth", "单位增益", "等阻"))) and
                       has("巴特沃斯", "Butterworth", "单位增益", "等阻", "低通")),
        ("adc-chain",has("SAR","ADC","采样电路","采样前端","多路采集","采样板") and
         has("切换","多路","多通道","低通","回踢","采集窗","滤波","建立","抗混叠") and not
         has("ΣΔ","ΔΣ","sigma-delta","delta-sigma","带通采样")),
        ("bus-corners",has("I2C","I²C","两线总线","开漏","上拉窗口") and
         has("并联","温漂","温度系数","探头","上拉","国产","二供","替代","低电平","漏电","温区")),
        ("spi-link",has("SPI") and has("往返","隔离","延迟","回读","建立","保持","读时序","吞吐","帧率")),
        ("rail-thermal",has("LDO","线性稳压") and has("热","温","损耗","压差","掉压","线损","负载","压降")),
        ("buck-stage",has("Buck","降压") and not has("反相","多相","升降压","Buck-Boost","反激")),
        ("pad-stack",has("导热垫","热界面","导热片","压缩率","热垫")),
        ("harness",has("线束","线缆","针座","端子","线对板","接线图","电缆") and
         has("回路","电流","压降","发热","截面","线径","线阻","温升","载流")),
        ("rf-link",has("射频","RF","BLE","蓝牙","WiFi","无线","天线","Zigbee") and
         has("链路","接收灵敏度","视距","通信距离","传输距离","发射功率","EIRP","自由空间")),
    ]
    # 钢网按开口或印刷工艺触发。BOM、接线图、原理图放行均不是钢网任务。
    narrow = {"stub":has("RS485","RS-485"),"stencil":has("钢网","开口","锡膏","脱模"),
              "timing":has("建立","保持","时序","时钟","SPI","同步采样"),
              "fit":has("台阶","支柱","安装孔","定位孔","螺柱"),
              "copper":has("过孔","铺铜","铜厚","铜箔","铜损","分流器","大电流"),
              "acquire":not has("ΣΔ","ΔΣ","sigma-delta","delta-sigma"),
              "measurement":has("测量","不确定度","实测","测值","保护带","精度")}
    blocked = circuit_methods.exclusions(text)
    if model in blocked:
        raise ValueError(blocked[model])
    suggested = [model] if model else []
    for key, match in conditions:
        if not match:
            continue
        if key in blocked:
            if excluded is not None:
                excluded[key] = blocked[key]
            continue
        suggested.append(key)
    suggested.extend(k for k,v in design_studies.STUDIES.items()
                     if k not in iteration.LINKED and v["theme"] in keys and narrow.get(k,True))
    return first_unique(suggested)


REFERENCE_ORDER = {
    "tia-stage":["sboa220b"], "hysteresis":["snoa997a"], "sk-lowpass":["sboa226"],
    "adc-chain":["tidrau9a","tidrav0a"], "bus-corners":["slva689a","fojan"],
    "spi-link":["tidued8","ina239","sbaa241"],"rail-thermal":["slva422a","slva118a","spra953d"],
    "buck-stage":["slva477b","tidrwf7"],"pad-stack":["spra953d"],"harness":["terminal","tidud92"],
    "rf-link":["swra640h"],
}


def excerpt(text, terms):
    lines = [s.lstrip("> ").strip() for s in text.splitlines() if s.startswith(">")]
    clean = " ".join(s for s in lines if s and not s.startswith(("EPUB 内部文件", "原资料定位")))
    clean = re.sub(r"[\x00-\x1f]", " ", clean)
    clean = " ".join(clean.split())
    pos = next((clean.lower().find(w.lower()) for w in terms if w.lower() in clean.lower()), 0)
    return clean[max(0,pos-25):max(0,pos-25)+125]


class Library:
    """每次任务独立。书目是线索，实际读到且指纹相符的页才标作已取证。"""
    def __init__(self, root=None):
        self.root = Path(root or ROOT).resolve()
        self.mapping = reading_map.load_map()
        self.documents = knowledge.catalogue(self.root) if (self.root / reading_map.MANIFEST).is_file() else {}
        self.index = self.root / shelf.STORE
        self.checked = {}
        self.pages = {}

    def intact(self, path, sha):
        if path not in self.checked:
            self.checked[path] = shelf.digest(path) if path.is_file() else None
        return bool(sha and self.checked[path] == sha)

    def read(self, role, doc_id, target, question, terms):
        doc = self.documents.get(doc_id)
        title = (doc or {}).get("display_title") or (doc or {}).get("title") or self.mapping["bibliography"].get(doc_id,doc_id)
        row = {"role":role,"id":doc_id,"title":title,"look_for":question,"position":target}
        if not doc or not (self.root / knowledge.INDEX).is_file():
            return {**row, "status":"not_installed"}
        try:
            if not doc.get("source_file") or not self.intact(knowledge.library_path(self.root, doc["source_file"]),
                                                            doc.get("source_sha256")):
                return {**row,"status":"source_changed_or_missing"}
            cache_key = (doc_id,str(target))
            if cache_key not in self.pages:
                locator = str(target)
                if isinstance(target,list):
                    hits = knowledge.search(self.root,self.documents,[doc_id],[],target,3)["results"]
                    if not hits:
                        return {**row,"status":"no_match"}
                    locator = hits[0]["anchor"]
                self.pages[cache_key] = knowledge.read_reference(self.root,doc,locator,0,24000)
            page = self.pages[cache_key]
            if re.search(r"CHAPTER\s+OUTLINE|TABLE OF CONTENTS|(?:\.{5,}\s*\d+.*\n){2}", page["text"], re.I):
                return {**row,"status":"outline_only"}
            row.update(position=page.get("pdf_page") or page["anchor"], printed_page=page.get("printed_page"),
                       sha256=doc["source_sha256"])
            if "adi confidential" in page["text"].lower() or doc_id == "LIBB509D86FA865A2ED":
                return {**row,"status":"restricted"}
            cut = excerpt(page["text"], target if isinstance(target,list) else terms)
            if not cut:
                return {**row,"status":"visual_review_needed"}
            return {**row,"excerpt":cut,"status":"page_read"}
        except (ValueError, KeyError, OSError, sqlite3.Error):
            return {**row,"status":"needs_source_check"}

    def sources(self, item):
        base = self.mapping["themes"][item["theme"]]["sources"]
        locators = list(item.get("extra",[])) + [(k,*v) for k,v in base.items()]
        return [self.read(*row, [item["search"],*item["keywords"]]) for row in locators]

    def project(self, ref):
        result = {k:v for k,v in ref.items() if k not in ("topics","id")}
        result["status"] = "official_link_only"
        if self.index.is_file():
            try:
                with closing(shelf.connect(self.index)) as db:
                    file = db.execute("SELECT asset FROM files WHERE sha=? AND asset!='' LIMIT 1",
                                      (ref["sha256"],)).fetchone()
                    if file:
                        source = knowledge.library_path(self.index.parent, file["asset"])
                        if self.intact(source,ref["sha256"]):
                            result.update(status="local_file_verified",asset=file["asset"])
                        else:
                            result.update(status="source_changed_or_missing")
            except (ValueError, OSError, sqlite3.Error):
                result["status"] = "unavailable"
        if ref["id"]=="tidrau9a":
            root=self.index.parent / "reference-projects"
            project="TIPD_SE_16bit_1MSPS_DAQ_Mutiplexed_Application.PrjPcb"
            expected={"TI Design.PcbDoc":"b3018bad2ced62c832c652b5b5d9027ec9ab94456d5a387e243c76fd1650c67f","TI Design.SchDoc":"3ea7a07fa63405124a4439d1f06fdd744c82f1ee21ae7ea84f7a4096eb981032","TIPD_SE_16bit_1MSPS_DAQ_Mutiplexed_Application.PrjPcb":"94fed3f602a47d627cd570e4a1d0cc2c692d10c582d9d9de4b21f3c7f4388418"}
            if all(self.intact(knowledge.library_path(self.root,(root/name).relative_to(self.root)),sha)
                   for name,sha in expected.items()):
                relative=(root/project).relative_to(self.root).as_posix()
                result["native_project"]={"file":relative,"package":"https://www.ti.com/lit/zip/TIDC662",
                    "command":"python -B -X utf8 scripts/hardware_tool.py ad-saved "+relative+" --json",
                    "scope":"仅核原厂工程、原理图和 PCB 三个文件的指纹，保存态仍须回读。"}
        return result


def dispatch(keys, book, intent):
    tools = []
    ad = decision.intent_matches(intent,["Altium","AD","SchDoc","PcbDoc","WirDoc","PcbLib","SchLib","IntLib"])
    ki = decision.intent_matches(intent,["KiCad","kicad_pcb","kicad_sch"])
    for key in first_unique([t for k in keys for t in OPERATIONS[k]]):
        if key=="ad-saved" and not ad and not set(keys).intersection(("wiring","layout")):
            continue
        if (ad and not ki and key.startswith("kicad-")) or (ki and not ad and key in ("ad-saved","board-step-check","library-link-check")):
            continue
        level, title, path = hardware_tool.TOOLS[key]
        tools.append({"action":key, "operation_level":level,"purpose":title,
                      "script_present":(hardware_tool.SKILLS/path).is_file()})
    return tools


def save_work(data,path):
    """一次性写 UTF-8 新工件。回显决策要点，工件中保留可重算的完整数据。"""
    path=Path(path)
    if path.suffix.lower()!=".json" or path.is_symlink() or not path.parent.is_dir():
        raise ValueError("工作单须为现有目录中的新 JSON 文件")
    body=(json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(",",":"))+"\n").encode("utf-8")
    checksum=hashlib.sha256(body).hexdigest()
    with path.open("xb") as dest:
        dest.write(body)
    if shelf.digest(path)!=checksum:
        raise decision.system_contract.ContractConflict("工作单写入后内容发生变化，请重新核实")
    calc=data["calculation"] or {}
    # 终端只展示首要决定。完整证据、参数、全部失败对象和工况保留在工作单。
    results=[]
    for candidate in calc.get("candidates",[])[:6]:
        item={"choice":candidate["choice"],"screen":candidate["screen"]}
        if "metrics" in candidate:
            item["outside"]=candidate["violations"]
            item["uncertain"]=candidate["unresolved"]
        else:
            item["margin"]=candidate["margin"]
            item["unit"]=candidate["unit"]
        results.append(item)
    return {"schema":"hardware-work-summary-v1","work_file":str(path),"work_sha256":checksum,
            "mode":data["mode"],"route":data["route"],"decision":data["decision"],
            "study":calc.get("model") or (data["next_study"] or {}).get("model"),
            "missing":calc.get("missing") or (data["next_study"] or {}).get("inputs",{}),
            "windows":calc.get("windows",[]),"candidates":results,"candidate_count":len(calc.get("candidates",[])),
            "branches":data["branches"],"next":data["loop"]["next"],"owner":data["loop"]["owner"],
            "readings":[[v["id"],v["position"],v["status"]] for v in data["reading"][:4]],
            "scope":"摘要不是工程证据。其余条件、候选、出处与专项交接见同次生成的工作单。"}


def unpack(values):
    result = {}
    for item in values:
        key,sep,val = item.partition("=")
        if not key or not sep or key in result or not val.strip():
            raise ValueError("同一字段只给一次，格式为 key=value")
        result[key] = val
    return result


def feedback(study, file):
    """用同一工况下独立测法/仿真的标量区间反证。不得由模型验算自签。"""
    if not study.get("snapshot") or study["input_kind"] != "provided":
        raise ValueError("回读只能绑定完整且非示例的工况")
    data = decision.read_json(file)
    if data.get("snapshot") != study["snapshot"]:
        raise decision.system_contract.ContractConflict("工况、候选或模型已变化，旧回读失效")
    if data.get("method") not in ("simulation","bench","independent_calculation"):
        raise ValueError("需注明独立证据类型")
    chosen = next((r for r in study["candidates"] if r["choice"]==data.get("choice")),None)
    aligned_fields=["snapshot","choice","method","unit"]
    if chosen is not None and "metrics" in chosen:
        chosen=next((m for m in chosen["metrics"] if m["id"]==data.get("metric")),None)
        if chosen is None:
            raise ValueError("联算回读需指明候选下的具体 metric，不能拿失败项数签核")
        if chosen["screen"]=="uncertain":
            raise ValueError("该测点的模型前提不成立，先补上游证据")
        aligned_fields.append("metric")
    if chosen is None or chosen["unit"]!=data.get("unit"):
        raise decision.system_contract.ContractConflict("回读对象或单位与模型口径冲突")
    raw = knowledge.library_path(file.parent.resolve(),data["artifact"])
    if not raw.is_file() or raw==file.resolve():
        raise ValueError("缺独立原始工件")
    if shelf.digest(raw) != data["sha256"]:
        raise decision.system_contract.ContractConflict("原始回读摘要已变化")
    # 数据必须来自已绑定工件本身，不能只拿旁边一份无关日志作证明。
    capture = decision.read_json(raw)
    if any(capture.get(k) != data[k] for k in aligned_fields):
        raise decision.system_contract.ContractConflict("回读工件工况、对象或单位不一致")
    if not all(type(capture.get(k)) in (int,float) and math.isfinite(capture[k]) for k in ("value","uncertainty")):
        raise ValueError("测量值及同单位非负不确定度必填")
    value,u = capture["value"],capture["uncertainty"]
    if u < 0:
        raise ValueError("不确定度不能为负")
    strict = chosen.get("strict",False) or chosen.get("choice")=="宽厚比（严格大于）"
    diff = (value-chosen["limit"])*(1 if chosen["direction"]=="min" else -1)
    good = diff-u>0 if strict else diff-u>=0
    bad = diff+u<=0 if strict else diff+u<0
    return {"choice":data["choice"],"method":data["method"],"sha256":data["sha256"],
            "metric":data.get("metric"),"predicted_status":chosen["screen"],
            "observed":[value-u,value+u],"unit":chosen["unit"],
            "result":"contradiction" if bad else "overlap" if not good else "within_observed_limit",
            "independence":"需复核原始采集、测点和独立性；这里只验证绑定与数值"}


def supply_screen(request):
    task = ROOT.parent / "component-sourcing/scripts/compare_supply.py"
    if not task.is_file():
        return {"status":"specialist_unavailable","automatic_selection":False}
    result = subprocess.run([sys.executable,"-B","-X","utf8",str(task),str(request.resolve())],
                            capture_output=True,encoding="utf-8",timeout=30)
    if result.returncode not in (0,1,2) or not result.stdout.strip():
        raise ValueError(result.stderr[:300] or "候选供应证据不可读")
    report = json.loads(result.stdout)
    return {"status":{0:"candidate_available",1:"conflicts",2:"pending"}[result.returncode],
            "automatic_selection":False, "report":report}


def evaluate(flow, intent, library=None, focus=None, study=None, values=(), example=False, observed=None, *,
             detail=False, extra_query=(), supply=None, previous=None, baseline=None):
    book = playbook()
    mode = flow["mode"]
    if not study and (values or example or observed):
        raise ValueError("请明确 --study 计算对象")
    keys = route(flow,intent,study,focus,book)
    material = Library(library)
    # A selected method reads its primary even when the caller supplied only numeric inputs.
    lookup = intent
    methods = ("tia-stage", "hysteresis", "sk-lowpass")
    suggested_method = study or next((m for m in recommend(keys,intent,None) if m in methods),None)
    if suggested_method in methods:
        lookup = REFERENCE_ORDER[suggested_method][0].upper() + "，" + intent
    source_hints = task_sources.resolve(material, lookup, compact=not detail)
    # A specific original can resolve a generic phase fallback. Keep an explicit
    # focus, a selected solver and previously identified risk paths intact.
    if not focus and not study and keys[0] in {"architecture", "bench"}:
        topics = [row["topic"] for row in source_hints if not row.get("reference_only")
                  if row.get("topic") in book["topics"] and
                  row["status"] in {"page_read", "method_note", "visual_review_needed"}]
        keys = first_unique([*topics, *keys])
    excluded = {}
    suggested = recommend(keys, intent, study, excluded=excluded)
    # 故障现象优先于通信器件关键词。保持 MCU 时序入口并把电源观测点带到同一轮。
    reset_power=(mode in ("review","verify","bringup") and
                 decision.intent_matches(intent,["复位","棕断","掉电重启","BOR","brownout","reset"])
                 and decision.intent_matches(intent,["供电","电源","掉压","压降","阶跃","欠压","棕断","brownout"]))
    if reset_power and not focus and not study:
        keys=first_unique(["mcu","pdn",*keys])
        suggested=recommend(keys,intent,study)
    guided = [k for k in suggested if k in iteration.LINKED]
    if not study and not focus and guided:
        # 只推核对清单，不为未知参数填上教学值。
        keys = first_unique([design_studies.STUDIES[k]["theme"] for k in guided]+keys)
    if supply and "substitution" not in keys:
        keys.append("substitution")
    if study and focus and focus not in design_studies.STUDIES[study].get("linked",[design_studies.STUDIES[study]["theme"]]):
        raise ValueError("显式专题与计算对象不一致，应拆成两个有明确工况的工作项")
    actions = []
    for key in keys:
        spec = book["topics"][key]
        actions.append({"id":key,"owner":spec["owner"],"compare":[spec["base"],spec["alternate"]],
                        "challenge":spec["challenge"],"handoff":[spec["receiver"],spec["close"]],
                        "reference":material.mapping["themes"][spec["theme"]]["reference"]})
    read_ids = keys if detail else keys[:2]
    pages,seen = [], set()
    for key in read_ids:
        for row in material.sources(book["topics"][key]):
            pair = (row["id"],str(row["position"]))
            if pair not in seen:
                pages.append({"topic":key,**row})
                seen.add(pair)
    reference_topics = [k for k in keys if k!="architecture"] or keys
    references = sorted((ref for ref in book["references"] if set(reference_topics).intersection(ref["topics"])),
                        key=lambda ref:min(keys.index(k) for k in ref["topics"] if k in keys))
    priorities=first_unique([item for model in guided for item in REFERENCE_ORDER[model]])
    if reset_power and not guided:
        priorities=["tidrwf7","spra953d","slva118a"]
    if priorities:
        # 组合任务先各取一项最直接的原厂依据，再展开辅助资料。
        priorities=first_unique([REFERENCE_ORDER[k][0] for k in guided]+priorities)
        order={key:n for n,key in enumerate(priorities)}
        references=sorted([ref for ref in book["references"] if ref["id"] in order],
                          key=lambda ref:order[ref["id"]])+[ref for ref in references if ref["id"] not in order]
    projects = [material.project(ref) for ref in references[:None if detail else 3]]
    inputs = unpack(values)
    if previous:
        inputs={**previous["inputs"],**inputs}
        example=previous["input_kind"]=="example"
    calculation = design_studies.run(study,inputs,example=example) if study else None
    changes = iteration.delta(previous,calculation) if previous else None
    if study in iteration.LINKED:
        calculation["references"]=design_studies.STUDIES[study]["authority"]
    loop = {"state":"compare","next":actions[0]["challenge"],"owner":actions[0]["owner"]}
    if calculation:
        state = calculation["status"]
        loop.update(state=state,next=calculation["invalidate_if_outside"] if state=="revisit_model_or_design"
                    else "核实缺失参数后重算。可先给随参数变化的方案。" if state=="needs_inputs"
                    else "用独立方法验证候选及模型盲区。"+actions[0]["challenge"])
        if state=="seek_other_nominal":
            loop.update(next=calculation["invalidate_if_outside"])
    if observed:
        reading = feedback(calculation,observed)
        loop["readback"] = reading
        if reading["result"] != "within_observed_limit":
            loop.update(state="backtrack" if reading["result"]=="contradiction" else "resolve_uncertainty",
                        next=calculation["invalidate_if_outside"] if reading["result"]=="contradiction" else
                        "测量区间跨界，先缩小不确定度，保留独立可推进项。",
                        recheck=[a["id"] for a in actions])
        elif reading["predicted_status"]=="inside" and calculation["status"]=="within_model" and any(
                r["choice"]==reading["choice"] and r["screen"]=="inside" for r in calculation["candidates"]):
            loop.update(state="corroborated_point_only",next="仅当前对象当前工况相符。继续验证边界与未覆盖风险。")
        else:
            loop.update(state="model_disagreement",next="实测与模型筛查不一致，先复核工况、点位与假设。")
    # 主动扩展到本机资料架。短路径不会调用这里，自动查询不引入旧项目先验。
    part_tokens = re.findall(r"(?<![A-Za-z0-9])[A-Za-z]{2,10}[-]?\d{3,}[A-Za-z0-9-]{0,15}(?![A-Za-z0-9])", task_sources.positive_intent(intent))
    search = list(extra_query) or (part_tokens[:1] if part_tokens else [book["topics"][keys[0]]["search"]])
    extra = []
    if material.index.is_file():
        try:
            extra=shelf.lookup(material.index,search,limit=3 if extra_query else 1,verify=True,
                               published_only=not extra_query)
            if not extra_query:
                extra=task_sources.filter_automatic(material,intent,extra)
        except (OSError,sqlite3.Error) as exc:
            extra=[{"status":"unavailable","reason":type(exc).__name__}]
    elif extra_query:
        extra=[{"status":"not_installed"}]
    next_study = None
    if not calculation and guided:
        lead=guided[0]
        spec=design_studies.STUDIES[lead]
        next_study={"model":lead,"title":spec["title"],"confirm":spec["boundary"],
                    "inputs":{k:v["name"] for k,v in spec["fields"].items()},
                    "action":"核对适用条件，再用 --study 和 --value 提供本次实参。未运行示例。"}
    if not detail:
        for page in pages:
            page.pop("sha256",None)
            if "excerpt" in page:
                page["excerpt"]=page["excerpt"][:68]
        for ref in projects:
            for field in ("asset","sha256","file"):
                ref.pop(field,None)
        for ref in extra:
            ref.pop("asset",None)
    purchase = supply_screen(supply) if supply else None
    iteration.supply_fit(calculation,purchase)
    if purchase is None and ("substitution" in keys or mode in ("plan","design","eco")):
        purchase={"status":"when_selecting_parts","owner":"component-sourcing",
                  "next":"同等技术与资格先选有品牌依据、当前渠道和足量现货的国产料。核替代差异及完整订购号，缺证保留备选。"}
    outcome=iteration.decide(calculation,loop,purchase)
    import design_basis
    realization=design_basis.guide(intent,mode)
    if outcome["action"]=="resolve_supply":
        loop["supply_next"]="保持电路备选。先补品牌、现货、渠道和缺少的资格，不能把模型通过当成可采购。"
    import knowledge_use
    screening=knowledge_use.outline(intent,mode,[c["id"] for c in flow["candidate_rules"]],detail=detail)
    import engineering_experience
    practice=engineering_experience.collect(material, intent, model=study or (guided[0] if guided else None),
                                            detail=detail)
    if practice:
        screening["experience"]=practice
        loop["challenge"]=[v["test"] for v in practice["lessons"]]+[v["test"] for v in practice["examples"]]
    if excluded:
        screening["excluded_methods"] = excluded
    if getattr(material, 'mechanism', None):
        screening['mechanism']=material.mechanism
        challenges=[h['experiment'] for h in material.mechanism['candidates']]
        loop['challenge']=first_unique(challenges+loop.get('challenge',[]))
    if hasattr(material, "semantic_status"):
        screening["semantic"] = material.semantic_status
    if source_hints:
        # Expose the source separately: a match must never satisfy a policy check.
        screening = {"task_sources": source_hints, **screening}
    if getattr(material, 'reasoning_allowed', False):
        import mechanism_reasoning
        gap = mechanism_reasoning.followup(intent, screening, mode)
        if gap:
            import practice_search
            safe_question = mechanism_reasoning.NEG.sub('',task_sources.positive_intent(intent))
            gap['supplement']=practice_search.lookup(material.root,safe_question,2,automatic=True)
            gap['intake']='优先查已存原件。仍缺证时只提缺口和原厂检索词，登记或加入新资料另走维护。'
            screening['knowledge_gap'] = gap
    return {"schema":"hardware-work-v1","mode":mode,"goal":intent,"phase":book["phases"][mode],
            "knowledge_screen":screening,
            "baseline":baseline,"decision":outcome,"change":changes,
            "route":keys,"actions":actions,"realization":realization,"checks":[c["id"] for c in flow["required_checks"]],
            "branches":[b["id"] for c in flow["required_checks"] for b in c.get("branches",[])],
            "rules":[c["id"] for c in flow["candidate_rules"]],"calculation":calculation,"loop":loop,
            "reading":pages,"more_topics":keys[len(read_ids):],"shelf_terms":search,"shelf_results":extra,
            "projects":projects,"suggested_studies":suggested,"next_study":next_study,
            "tools":dispatch(keys,book,intent),"supply":purchase,
            "module_catalogues":flow.get("module_catalogues",[]),
            "scope":"工作态。未执行所列专项，无实物合格、采购、写入、操作授权或阶段签核。正式变更接 impact，交接接 assess。"}
