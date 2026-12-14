"""A measured counterexample belongs to one board, one graph and one criterion.

Read a bench-check CSV through the actual specialist. A numerical fixture can challenge a
candidate, but cannot be relabelled as a hardware pass by this workflow.
"""
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
import re

import hardware_tool
from design_graph import digest, fingerprint, number, verify_graph, check_fields, clean
import check_bench_results as bench

PARAMS={"load_ohm":"ohm","source_ohm":"ohm","load_f":"F","cap_f":"F",
        "reset_leak_a":"A","external_current_a":"A","leak_a":"A"}


def metrics(graph):
    answer={}
    for test in graph["tests"]:
        for m in test["metrics"]:
            key=test["id"]+"."+m["id"]
            if key in answer:
                raise ValueError("测点标识冲突")
            answer[key]={"net":m["net"],"minus":m.get("minus"),"test_sha256":fingerprint(test),
                         "unit":"s" if m["op"] in ("rise","fall") else "dB" if m["op"]=="db" else "V",
                         **{field:m[field] for field in ("min","max") if field in m}}
    return answer


def template(graph):
    return {"schema":"design-observations-v1","kind":None,"graph_sha256":graph["snapshot"],
            "variant":graph["project"]["variant"],"board_id":None,
            "hardware_revision":graph["project"]["revision"],"firmware_sha256":None,
            "acquisition":None,"csv":None,"csv_sha256":None,"points":metrics(graph),
            "uncertainty":{},"refine":[],"execution":{}}


def verify_execution(packet,graph,brief,updates,rows,root):
    """Bind the actual measurement separately from the baseline stimulus."""
    from synthesize import realize
    from graph_spice import compile_test
    from engineering_decision import read_json
    from hashlib import sha256
    if packet["kind"]!="simulation":
        return {"scope":"declared_capture","conditions_sha256":fingerprint(updates)}
    executed=packet.get("execution")
    ids={name.split(".",1)[0] for name in packet["points"]}
    if not isinstance(executed,dict) or set(executed)!=ids:
        raise ValueError("模拟回流必须提供每一项实际执行工况与原生回执")
    actual=deepcopy(brief)
    for item in updates:
        _,block,field=item["id"].split(".")
        next(b for b in actual["blocks"] if b["id"]==block)[field]=item["measured"]
    repeat=realize(actual,tuple(graph["choices"]))
    tests={t["id"]:t for t in repeat["tests"]}
    for key,record in executed.items():
        check_fields(record,{"test_sha256","evidence_sha256","folder","deck_sha256"},"仿真回执绑定")
        if record.get("test_sha256")!=fingerprint(tests[key]):
            raise ValueError("实际执行工况与原生试验摘要不符 "+key)
        if not re.fullmatch(r"test-[0-9]{2}-[A-Za-z][A-Za-z0-9_]{0,39}",record["folder"]):
            raise ValueError("试验回执须位于同一采集包")
        directory=root/record["folder"]
        file=hardware_tool.local_file(directory/"evidence.json")
        if digest(file)!=record["evidence_sha256"]:
            raise ValueError("模拟回流原生证据发生变化")
        proof=read_json(file)
        deck,_,_,_=compile_test(repeat,tests[key],directory)
        sha=sha256(deck.encode("ascii")).hexdigest()
        if (record.get("deck_sha256")!=sha or proof["inputs"]["netlist"]["sha256"]!=sha
                or digest(hardware_tool.local_file(directory/"experiment.cir"))!=sha
                or proof["execution_status"]!="completed"):
            raise ValueError("实际试验网表与条件复算不符")
        for token in packet["points"]:
            stem,metric=token.split(".")
            if stem==key:
                value=proof["native"]["measurements"][metric]
                if Decimal(value["value"])!=Decimal(rows[token]["value"]) or value["unit"]!=rows[token]["unit"]:
                    raise ValueError("回流 CSV 与原生仿真量测不一致 "+token)
    return {"scope":"verified_simulation","actual":executed,"conditions_sha256":fingerprint(updates)}


def signature(graph):
    # Stock refreshes and a different output directory cannot rehabilitate the same failed hardware.
    return fingerprint({ref:{"mpn":p.get("sourcing",{}).get("mpn") or p.get("mpn"),
                        "pins":p["pins"],"package":p["package"],"value":p.get("value"),"kind":p["kind"]}
                        for ref,p in graph["parts"].items()})


def load(path,graph,brief):
    from engineering_decision import read_json
    verify_graph(graph)
    packet=read_json(hardware_tool.local_file(path))
    check_fields(packet,set(template(graph)),"观测回流")
    for field in ("schema","graph_sha256","variant","hardware_revision"):
        if packet.get(field)!=template(graph)[field]:
            raise ValueError("观测不是同一设计、变体或版次 "+field)
    kind=packet["kind"]
    if kind not in ("bench_record","simulation","synthetic"):
        raise ValueError("需要区分 bench_record、simulation 与 synthetic")
    clean(packet["acquisition"],"仪器/仿真及接法依据",500)
    filename=packet["csv"]
    if not isinstance(filename,str) or not re.fullmatch(r"[^\\/:*?\x00-\x1f]{1,128}\.csv",filename,re.I):
        raise ValueError("CSV 必须是与观测说明同目录的单一本机文件")
    capture=hardware_tool.local_file(Path(path).parent/filename)
    if capture.stat().st_size>8_000_000 or digest(capture)!=packet.get("csv_sha256"):
        raise ValueError("观测源文件摘要错配或过大")
    points=packet["points"]
    expected=metrics(graph)
    if not isinstance(points,dict) or not points or any(k not in expected or value!=expected[k] for k,value in points.items()):
        raise ValueError("观测不能改判据、网名、通道、单位或试验条件")
    uncertainty=packet["uncertainty"]
    if not isinstance(uncertainty,dict) or set(uncertainty)!=set(points):
        raise ValueError("每项观测必须记录同单位的绝对不确定度")
    limits={k:{n:v for n,v in item.items() if n in ("unit","min","max")} for k,item in points.items()}
    blocks={b["id"]:b for b in brief.get("blocks",[])}
    refined=deepcopy(brief)
    targets={b["id"]:b for b in refined.get("blocks",[])}
    changes=[]
    for row in packet.get("refine",[]):
        check_fields(row,{"block","field","net","unit","uncertainty"},"工况实测")
        block,key=row["block"],row["field"]
        original=blocks[block]
        if key not in PARAMS or key not in original or row["unit"]!=PARAMS[key]:
            raise ValueError("只能校正声明过的负载、源阻、寄生或泄漏，禁止借观测放宽验收")
        pin="input" if key in ("source_ohm","reset_leak_a") else "output"
        if row["net"]!=original[pin]:
            raise ValueError("工况实测未绑定到该接口")
        token="condition."+block+"."+key
        if token in limits:
            raise ValueError("重复工况回流")
        number(row["uncertainty"],"工况绝对不确定度",nonnegative=True)
        limits[token]={"unit":row["unit"],"min":0}
        changes.append((token,row))
    spec={"schema_version":1,"limit_set_id":graph["snapshot"],"tests":limits,
          **{k:packet[k] for k in bench.IDENTITY}}
    report=bench.check(json.dumps(spec,allow_nan=False).encode(),capture.read_bytes())
    if report["sha256"]["measurements"]!=packet["csv_sha256"] or report["status"] not in ("pass","fail"):
        raise ValueError("bench-check 身份、单位、指纹或测量行不成立 "+str(report["issues"] or report["counts"]))
    rows={entry["test_id"]:entry for entry in report["results"]}
    failed=[]
    grey=[]
    for key,point in points.items():
        center=Decimal(rows[key]["value"])
        span=Decimal(str(number(uncertainty[key],key,nonnegative=True)))
        lo=Decimal(str(point.get("min","-Infinity")))
        hi=Decimal(str(point.get("max","Infinity")))
        if center-span>hi or center+span<lo:
            failed.append(key)
        elif center-span<lo or center+span>hi:
            grey.append(key)
    updates=[]
    for token,row in changes:
        value=number(float(rows[token]["value"]),token,positive=True)
        key,block=row["field"],row["block"]
        previous=number(blocks[block][key],key,nonnegative=True)
        lower=key=="load_ohm"
        guard=value-row["uncertainty"] if lower else value+row["uncertainty"]
        if guard<=0 or (guard>=previous if lower else guard<=previous):
            raise ValueError("观测值必须收严工作边界。放宽约束须另行评审")
        targets[block][key]=guard
        updates.append({"id":token,"net":row["net"],"previous":previous,"measured":value,"guard":guard})
    execution=verify_execution(packet,graph,brief,updates,rows,Path(path).parent)
    return refined,{"kind":kind,"observation_sha256":digest(path),"csv_sha256":packet["csv_sha256"],
             "baseline_test_sha256":{k:v["test_sha256"] for k,v in points.items()},"execution":execution,
             "applicability":"expanded_conditions" if updates else "original_test",
             "baseline_retracted":bool(failed and not updates),
             "effect":"仅在扩展工况内重选，原工况结论不变" if updates else "仅按本次实际观察的工况判定",
             "graph_sha256":graph["snapshot"],"counterexamples":failed,"ambiguous":grey,
             "unmeasured":sorted(set(expected)-set(points)),"condition_changes":updates,
             "invalidate":signature(graph) if failed and not updates else None,"bench_check":report,
             "scope":"结果仅用于设计迭代，未认证采集来源、接线或实板验收。"}
