"""Generate an opt-in, offline view of one experiment. No executable commands or remote requests."""
import json
from pathlib import Path


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def build(root):
    record={}
    for name in ("brief","decision","trials","knowledge","exploration","layout","library","ecad","feedback"):
        source=root/(name+".json")
        if source.is_file():
            record[name]=load(source)
    for t in record["trials"]:
        folder=root/f"trial-{t['trial']:02d}"
        if (folder/"graph.json").is_file():
            graph=load(folder/"graph.json")
            t["parts"]=[{"ref":ref,"value":p["display"],"pins":p["pins"],"mpn":p.get("sourcing",{}).get("mpn"),
                         "package":p["package"],"code":p.get("sourcing",{}).get("lcsc_code")} for ref,p in graph["parts"].items()]
            if (folder/"constraints.json").is_file():
                t["proof"]=load(folder/"constraints.json")
                t["channels"]=graph.get("channels",[])
            t["results"]=load(folder/"measurements.json")
            t["reports"]=load(folder/"sourcing.json")["groups"]
            t["limits"]={test["id"]:{m["id"]:{k:m[k] for k in ("net","min","max") if k in m}|
                          ({"hz":m["at"]} if test.get("mode")=="ac" and "at" in m else {})
                          for m in test["metrics"]} for test in graph["tests"]}
    record["ad"]=(root/"ad-fields.html").is_file()
    if (root/"knowledge-ledger.json").is_file():
        record["ledger"]=load(root/"knowledge-ledger.json")
    if (root/"altium.json").is_file():
        record["altium"]=load(root/"altium.json")
    if (root/"firmware-interface.json").is_file():
        record["firmware"]=load(root/"firmware-interface.json")
    record["plots"]={key:filename for key,filename in (
        ("原理图","ecad/preview/Design.svg"),("顶层","ecad/F.svg"),("底层","ecad/B.svg"))
        if (root/filename).is_file()}
    for i in range(1,5):
        if (root/"ecad"/f"In{i}.svg").is_file():
            record["plots"][f"内层 {i}"]=f"ecad/In{i}.svg"
    if record.get("decision",{}).get("altium",{}).get("status")=="offline_readback":
        ad_plots={"AD 原理图":"altium/preview/Schematic.svg"}
        for p in sorted((root/"altium/preview").glob("*.svg")):
            if p.stem!="Schematic":
                ad_plots["AD "+p.stem]=p.relative_to(root).as_posix()
        record["plots"]={**ad_plots,**record["plots"]}
    sample=json.dumps(record,ensure_ascii=False,separators=(",",":"),allow_nan=False)
    sample=sample.replace("<",r"\u003c").replace(">",r"\u003e").replace("&",r"\u0026")
    template=(Path(__file__).resolve().parents[1]/"assets"/"design-view.html").read_text(encoding="utf-8")
    with (root/"design.html").open("x",encoding="utf-8",newline="\n") as out:
        out.write(template.replace("__EXPERIMENT__",sample))
