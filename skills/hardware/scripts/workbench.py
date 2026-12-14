"""导出单文件离线工作台。只在用户需要交互时生成，所有数值调用设计工作态同一内核。"""
import argparse
from datetime import datetime
import json
from pathlib import Path
import os
from urllib.parse import quote

import design_studies
import engineering_work as work
import knowledge

TITLES = {"mechanical":"板壳与装配公差","rf":"射频匹配与天线","wiring":"工位接线与线束",
          "library":"封装与模型交付","reliability":"故障与可靠性"}
GROUPS = [
    ["定义与选型",["architecture","substitution","reliability"]],
    ["电路与供电",["analog","filters","conversion","power","pdn","power-path","protection"]],
    ["数字与通信",["mcu","open-drain","si","rf","emc"]],
    ["实现与集成",["layout","thermal","mechanical","wiring","library"]],
    ["验证与交付",["simulation","bench","manufacturing"]]
]


def from_work(file):
    data=json.loads(Path(file).read_text(encoding="utf-8-sig"))
    original=data.get("calculation") or {}
    if data.get("schema")!="hardware-work-v1" or original.get("input_kind")!="provided":
        raise ValueError("须提供工作态的完整实参计算，禁止将教学示例导入为工程数据")
    return work.iteration.validated_work(data)


def payload(root, output, record=None):
    lib = work.Library(root)
    play = work.playbook()
    panels = {}
    # 导出到技能之外时不创建指向原目录的绝对链接。
    def href(src,page):
        target = src.resolve()
        if not target.is_relative_to(root) or not output.parent.is_relative_to(root):
            return None
        return quote(Path(os.path.relpath(target,output.parent)).as_posix(),safe="/.")+(
            "#page="+str(page) if type(page) is int and target.suffix.lower()==".pdf" else "")
    for key,spec in play["topics"].items():
        readings = lib.sources(spec)
        for row in readings:
            if row["status"]=="page_read":
                file = lib.documents[row["id"]]["source_file"]
                row["link"] = href(knowledge.library_path(root,file),row["position"])
        refs = [lib.project(v) for v in play["references"] if key in v["topics"]]
        for ref in refs:
            if ref["status"]=="local_file_verified":
                ref["link"] = href(lib.index.parent/ref["asset"],ref["page"])
        theme = lib.mapping["themes"][spec["theme"]]
        panels[key]={**spec,"title":TITLES.get(key,theme["title"]),
                     "pages":readings,"refs":refs,"related":theme["related"],
                     "operations":work.dispatch([key],play,"")}
    models={}
    for key,spec in design_studies.STUDIES.items():
        trials=[]
        own = record and record["model"]==key
        inputs = record["inputs"] if own else {}
        axis = spec["sweep"]
        centre = inputs.get(axis)
        grid = spec["values"]
        if own:
            # 只传标量和已核验的计算模型，原任务名、工件路径及商业信息不进页面。
            if centre:
                grid=sorted(set(round(centre*n/10,12) for n in (7,8,9,11,12,13)) | {centre})
            else:
                grid=sorted(set(grid) | {centre})
        kept=[]
        for x in grid:
            try:
                result=design_studies.run(key,{**inputs,axis:x},example=not own or x!=centre)
            except (ValueError,ArithmeticError):
                if not own or x==centre:
                    raise
                continue
            kept.append(x)
            trials.append({k:result[k] for k in ("inputs","candidates","snapshot","status","windows","input_kind") if k in result})
        if len(kept)<2:
            raise ValueError("有效扫描范围不足，请使用 CLI 单点核算")
        models[key]={**spec,"trials":trials,"values":kept,"workingValue":centre}
    return {"topics":panels,"groups":GROUPS,"phases":play["phases"],"models":models,
            "active":record["model"] if record else "filter",
            "roles":lib.mapping["roles"],"created":datetime.now().date().isoformat(),
            "shelf":work.shelf.summary(lib.index) if lib.index.is_file() else None}


def html(data):
    template=(work.ROOT/"assets"/"workbench.html").read_text(encoding="utf-8")
    if template.count("__WORK_DATA__")!=1:
        raise ValueError("找不到唯一数据槽")
    text=json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(",",":")).replace("<","\\u003c")
    if data.get("interactive"):
        template=template.replace("default-src 'none';", "default-src 'none'; connect-src 'self';")
    return template.replace("__WORK_DATA__",text)


def build(root,output,from_file=None):
    root,output=Path(root).resolve(),Path(output).absolute()
    if output.suffix.lower()!=".html" or output.is_symlink():
        raise ValueError("指定新的 .html 文件")
    data=payload(root,output,from_work(from_file) if from_file else None)
    page=html(data)
    with output.open("x",encoding="utf-8",newline="\n") as stream:
        stream.write(page)
    return {"file":output.name,"topics":len(data["topics"]),"models":len(data["models"]),
            "trials":sum(len(m["trials"]) for m in data["models"].values()),"shelf":data["shelf"]}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--library",type=Path,default=work.ROOT)
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output",type=Path)
    mode.add_argument("--serve",action="store_true",help="临时启动本机交互工作台，空闲 30 分钟结束")
    p.add_argument("--open",action="store_true",help="仅用户明确要求时使用系统浏览器打开本次会话")
    p.add_argument("--from-work",type=Path,help="载入已核对的工作态实参，在当前工作点附近重算参数扫描")
    args=p.parse_args()
    try:
        if args.serve:
            import workbench_server
            root=args.library.resolve()
            record=from_work(args.from_work) if args.from_work else None
            service=workbench_server.prepare(root,payload(root,root/"work.html",record))
            print(service.page,flush=True)
            if args.open:
                import webbrowser
                webbrowser.open(service.page)
            service.serve_session()
        elif args.open:
            raise ValueError("--open 仅与 --serve 一起使用")
        else:
            print(json.dumps(build(args.library,args.output,args.from_work),ensure_ascii=False))
    except (OSError,ValueError,KeyError,TypeError,AttributeError,ArithmeticError) as exc:
        p.exit(2,str(exc)+"\n")
