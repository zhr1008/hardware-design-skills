"""Verify the independent ECAD save. The intent comes from the selected pin graph, never an export."""
import json
import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import graph_kicad
import kicad_saved_readback as readback
import run_kicad_checks as runner
from design_graph import digest, verify_graph


def write(path,data):
    with path.open("x",encoding="utf-8",newline="\n") as stream:
        json.dump(data,stream,ensure_ascii=False,indent=2,allow_nan=False)
        stream.write("\n")


def visible_wires(schematic,svg):
    """Match each saved wire by its two endpoints against the actual rendered stroke."""
    def segment(values):
        x,y,a,b=[round(float(x),3) for x in values]
        return tuple(sorted(((x,y),(a,b))))
    pattern=r"\(wire\s+\(pts\s+\(xy\s+([-\d.]+)\s+([-\d.]+)\)\s+\(xy\s+([-\d.]+)\s+([-\d.]+)\)"
    wanted={segment(row) for row in re.findall(pattern,schematic.read_text(encoding="utf-8-sig"))}
    painted=set()
    def visit(node,inherited):
        style={**inherited,**node.attrib}
        for part in node.get("style","").split(";"):
            k,_,v=part.partition(":")
            if k.strip():
                style[k.strip()]=v.strip()
        if style.get("visibility")=="hidden" or style.get("display")=="none" or style.get("opacity")=="0":
            return
        if node.tag.rsplit("}",1)[-1]=="path" and style.get("stroke","none").lower() not in ("none","transparent"):
            width=re.match(r"[\d.]+",style.get("stroke-width","0"))
            if width and float(width[0])>=.1 and float(style.get("stroke-opacity","1"))>0:
                for row in re.findall(r"M\s*([-\d.]+)[\s,]+([-\d.]+)\s*L\s*([-\d.]+)[\s,]+([-\d.]+)",node.get("d","")):
                    painted.add(segment(row))
        for child in node:
            visit(child,style)
    visit(ET.parse(svg).getroot(),{})
    return {"expected":len(wanted),"visible":len(wanted&painted),"missing":sorted(wanted-painted),
            "status":"pass" if wanted and wanted<=painted else "needs_review"}


def evidence(project,graph,metadata,out,executable,board):
    verify_graph(graph)
    out.mkdir()
    footprint_files=sorted((project/"Local.pretty").glob("*.kicad_mod"))
    companions=[project/"Local.kicad_sym",*footprint_files]
    root=project/"Design.kicad_sch"
    layout=project/"Design.kicad_pcb"
    expected_sch,expected_pcb,_=graph_kicad.expectations(graph,metadata["keys"])
    files=runner.input_bundle(layout if board else root,[*companions,*([root] if board else [])])
    sources={p.relative_to(project).as_posix():digest(p) for p in files}
    report={"sources":sources,"graph_sha256":graph["snapshot"],"native":"not_executed",
            "libraries":graph_kicad.library_check(project,graph,metadata["keys"]),
            "board_graph":None,"schematic_graph":None,"findings":{},"exports":{}}
    if board:
        report["board_graph"]=readback.compare_graphs(expected_pcb,readback.read_board(layout))
    intent=graph_kicad.contract(graph,metadata["keys"],sources)
    write(out/"intent.json",intent)
    if not executable:
        report["status"]="needs_evidence"
        return report
    native=out/"native"
    native.mkdir()
    if board:
        receipt=runner.run_paired(layout,root,out/"intent.json",native,executable=str(executable),companions=companions)
    else:
        receipt=runner.run(root,native,executable=str(executable),companions=companions)
    write(out/"evidence.json",receipt)
    tool=receipt["native"]
    version=tool.get("engine_version")
    report.update(version=version,native=receipt["verification_status"],executed=receipt["checks_executed"])
    checked=tool.get("commands") if board else {"erc":tool}
    for kind in (("erc","drc") if board else ("erc",)):
        entry=(checked or {}).get(kind,{})
        result=entry.get("report") or {}
        report["findings"][kind]={"counts":result.get("counts"),"status":result.get("status"),
                                  "missing_severities":result.get("missing_severities"),
                                  "ignored_checks":result.get("ignored_checks"),"error":entry.get("error")}
    if receipt["execution_status"]!="completed":
        report["status"]="needs_evidence"
        report["error"]=str(tool.get("identity") or tool.get("error") or "后端未执行完成")
        return report
    work=native/"source-copy"
    environment={**os.environ,"KICAD_CONFIG_HOME":str(native/"config"),
                 "KICAD_DOCUMENTS_HOME":str(native/"documents")}
    exports=[("Design.pdf",["sch","export","pdf"],root.name)]
    if not board:
        exports.append(("schematic.xml",["sch","export","netlist","--format","kicadxml"],root.name))
    else:
        for index in range(1,graph["board"].get("layers",2)-1):
            exports.append((f"In{index}.svg",["pcb","export","svg","--layers",f"In{index}.Cu,Edge.Cuts",
                            "--mode-single","--fit-page-to-board","--exclude-drawing-sheet"],layout.name))
        for side in ("F","B"):
            exports.append((side+".svg",["pcb","export","svg","--layers",side+".Cu,"+side+".SilkS,Edge.Cuts",
                            "--mode-single","--fit-page-to-board","--exclude-drawing-sheet"],layout.name))
    for filename,flags,source in exports:
        command=[str(executable),*flags,"-o",str(out/filename),str(work/source)]
        p,error=runner.process(command,work,environment,70,log=out/(filename+".log"))
        if error or p.returncode or not (out/filename).is_file():
            report["exports"][filename]={"status":"not_executed","error":error or "导出未生成文件"}
        else:
            report["exports"][filename]={"status":"saved","sha256":digest(out/filename)}
    netlist=(native if board else out)/"schematic.xml"
    preview=out/"preview"
    preview.mkdir()
    cmd=[str(executable),"sch","export","svg","--no-background-color","-o",str(preview),str(work/root.name)]
    p,error=runner.process(cmd,work,environment,60,log=out/"svg.log")
    if not error and p.returncode==0 and (preview/"Design.svg").is_file():
        report["exports"]["preview/Design.svg"]={"status":"saved","sha256":digest(preview/"Design.svg")}
        report["visible_wires"]=visible_wires(work/root.name,preview/"Design.svg")
    if netlist.is_file() and version:
        actual=readback.read_schematic(netlist,work/root.name,version)
        report["schematic_graph"]=readback.compare_graphs(expected_sch,actual)
    for filename,value in sources.items():
        if digest(project/filename)!=value or digest(work/filename)!=value:
            raise ValueError("原生回读期间项目、符号或焊盘快照改变")
    comparisons=[report["schematic_graph"]]+([report["board_graph"]] if board else [])
    negative=any(row and row["status"]!="pass" for row in comparisons)
    rules=list(report["findings"].values())
    violations=any(any((row["counts"] or {}).get(k,0)>0 for k in ("error","warning","excluded")) for row in rules)
    complete=all(row is not None and row["status"]=="pass" for row in comparisons)
    complete=complete and all(row["counts"] is not None and not row.get("error") for row in rules)
    complete=complete and all(rec["status"]=="saved" for rec in report["exports"].values())
    complete=complete and report.get("visible_wires",{}).get("status")=="pass"
    if board:
        report["parity"]=receipt["coverage"].get("native_schematic_parity")
        complete=complete and report["parity"]=="executed" and tool["identity"].get("status")=="pass"
    report["status"]=("fail" if negative or violations or report["native"] in {"fail","review_required"}
                      else "graph_checked" if complete and report["native"] not in {"missing","invalid"}
                      else "needs_evidence")
    report["scope"]="仅声明的保存态、原生连接和已报告的规则结果，未证明未公开的逐项覆盖。"
    return report
