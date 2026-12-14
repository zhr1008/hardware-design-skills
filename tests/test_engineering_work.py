"""Work-state engineering, portable evidence and independent model checks."""
from contextlib import closing
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

BASE = Path(__file__).resolve().parents[1]
SKILL = BASE / "skills/hardware"
SCRIPTS = SKILL / "scripts"
sys.path.insert(0,str(SCRIPTS))
import design_studies as studies
import engineering_work as work
import reference_index as shelf
import filter_experiment
import workbench


def cli(*args,code=0):
    p=subprocess.run([sys.executable,"-X","utf8","-B",str(SCRIPTS/"design_flow.py"),*map(str,args)],
                     capture_output=True,encoding="utf-8",timeout=30)
    assert p.returncode==code,(p.stderr,p.stdout[:200])
    return json.loads(p.stdout) if code==0 else p.stderr


def write(file,data):
    file.write_text(json.dumps(data,ensure_ascii=False),encoding="utf-8")


def test_public_route_and_bypass():
    out=cli("start","design","--compact","--intent","SPI 读时序")
    assert out["schema"]=="hardware-design-flow-compact-v1" and "reading" not in out
    assert "module_catalogues" not in out
    public=cli("start","design","--compact","--work","--intent","SAR ADC","--study","acquire")
    assert "conversion" in public["route"] and public["loop"]["state"]=="needs_inputs"
    assert public["calculation"]["inputs"]=={} and public["module_catalogues"]==[]
    assert all(v["status"]=="not_installed" for v in public["reading"])
    assert public["projects"][0]["name"]=="TIPD173"
    assert public["projects"][0]["status"]=="official_link_only"
    assert "acquire" in public["suggested_studies"]
    assert "工作态" in public["scope"]
    assert "--work" in cli("start","design","--study","i2c",code=2)


@pytest.mark.parametrize("mode,intent,must",[
    ("plan","整机架构，电源树与二供",{"architecture","power","substitution"}),
    ("design","MCU 的 I²C 和 BLE 天线",{"mcu","open-drain","rf"}),
    ("review","Altium 白模 STEP 以及工位接线图",{"library","wiring"}),
    ("eco","PCB 改用国产隔离 CAN 器件，板壳和散热复核",{"layout","substitution","mechanical","thermal","protection","si"}),
    ("verify","SPICE 仿真 ADC 回踢",{"simulation","conversion"}),
    ("bringup","多相 Buck 炸管与测量伪影",{"bench","power","power-path"}),
    ("release","BOM 和装配首件",{"manufacturing"}),
])
def test_seven_modes(mode,intent,must):
    out=cli("start",mode,"--work","--compact","--intent",intent)
    assert must.issubset(out["route"])
    assert all(v["challenge"] and len(v["compare"])==2 for v in out["actions"])
    assert len(out["actions"])==len(set(out["route"]))
    if mode=="bringup":
        assert {"P2","T3"}.issubset(out["branches"])
    if mode=="review":
        assert {"library-link-check","board-step-check","wiring-label-check"}.issubset(t["action"] for t in out["tools"])
    if mode=="design":
        assert "stub" not in out["suggested_studies"]
    if mode=="release":
        assert "release-check" in [x["action"] for x in out["tools"]]


def test_all_topics_have_one_owner_and_action():
    data=work.playbook()
    assert set(data["topics"])=={x for _,keys in workbench.GROUPS for x in keys}
    for key,item in data["topics"].items():
        for k in ("owner","receiver"):
            assert (BASE/"skills"/item[k]/"SKILL.md").is_file()
        assert item["theme"] in work.reading_map.load_map()["themes"]
        assert all(x["script_present"] for x in work.dispatch([key],data,""))
    assert not any(t["action"]=="ad-saved" for t in work.dispatch(["layout"],data,"KiCad"))
    assert not any(t["action"]=="kicad-native-check" for t in work.dispatch(["layout"],data,"Altium"))
    from urllib.parse import urlsplit
    import re
    assert len({x["id"] for x in data["references"]})==len(data["references"])
    assert set(id for ids in work.REFERENCE_ORDER.values() for id in ids)<={x["id"] for x in data["references"]}
    for ref in data["references"]:
        source=urlsplit(ref["file"])
        host={"terminal":"assets.dam.weidmueller.com","fojan":"atta.szlcsc.com"}.get(ref["id"],"www.ti.com")
        assert source.scheme=="https" and source.netloc==host and source.path.lower().endswith(".pdf")
        assert re.fullmatch("[0-9a-f]{64}",ref["sha256"]) and ref["page"]>0


@pytest.mark.parametrize("key",list(studies.STUDIES))
def test_each_model_missing_assumptions_and_determinism(key):
    assert studies.run(key,{})["status"]=="needs_inputs"
    spec=studies.STUDIES[key]
    r=studies.run(key,{},example=True)
    same=studies.run(key,r["inputs"])
    assert r["snapshot"]!=same["snapshot"]
    assert r["candidates"]==same["candidates"] and not r["physical_validation"]
    assert r["input_kind"]=="example"
    for x in spec["values"]:
        case=studies.run(key,{spec["sweep"]:x},example=True)
        assert case["candidates"] and case["snapshot"]
    with pytest.raises(ValueError):
        studies.run(key,{spec["sweep"]:float("nan")},example=True)
    with pytest.raises(ValueError):
        studies.run(key,{"extra":42})


def test_direction_topology_and_inconclusive_edges():
    narrow=studies.run("i2c",{"vdd":3.8,"cap":300},example=True)
    assert narrow["status"]=="within_model"
    assert any(v["choice"]=="1150 Ω" and v["screen"]=="inside" for v in narrow["candidates"])
    continuous=studies.run("i2c",{"vdd":3.8,"cap":305},example=True)
    assert continuous["status"]=="seek_other_nominal"
    for args in ([],["--focus","mechanical"]):
        fit=cli("start","design","--work","--compact","--study","fit","--example",*args)
        assert fit["route"][0]=="mechanical"
        assert "board-step-check" in [t["action"] for t in fit["tools"]]
    f=studies.run("filter",{},example=True)
    assert [t["screen"] for t in f["candidates"]]==["outside","outside","inside"]
    assert f["candidates"][2]["stop_db"]==pytest.approx(32.9862,abs=0.0001)
    assert studies.run("filter",{"stop_hz":8000},example=True)["status"]=="revisit_model_or_design"
    assert studies.run("fit",{"hole":4.1},example=True)["status"]=="indeterminate"
    assert studies.run("fit",{"hole":3.6},example=True)["status"]=="revisit_model_or_design"
    assert studies.run("measurement",{"value":3.39},example=True)["status"]=="indeterminate"
    assert studies.run("i2c",{"cap":400},example=True)["status"]=="revisit_model_or_design"
    assert studies.run("stub",{},example=True)["candidates"][0]["limit"]==pytest.approx(0.197863,abs=1e-5)
    assert studies.run("i2c",{},example=True)["candidates"][0]["choice"]=="1300 Ω"
    assert studies.run("acquire",{},example=True)["candidates"][2]["value"]==pytest.approx(7.81154,rel=1e-5)
    assert studies.run("stencil",{"width":0.15,"area":0.1},example=True)["status"]=="revisit_model_or_design"
    with pytest.raises(ValueError):
        work.unpack(["r=1","r=2"])


def test_relocated_shelf_and_change_detection(tmp_path):
    source=tmp_path/"资料"/"技术文档"
    source.mkdir(parents=True)
    for name in ("原件","重复"):
        (source/(name+".txt")).write_text("温度漂移与热阻，非理想条件。\nADC acquisition",encoding="utf-8")
    (source/"example.exe").write_bytes(b"opaque")
    target=tmp_path/"library"
    info=shelf.make_index([source.parent],target/shelf.STORE)
    assert info["files"]==3 and info["unique"]==2 and info["attached"]==1
    target.rename(tmp_path/"迁移版")
    source.parent.rename(tmp_path/"撤除原位置")
    db=tmp_path/"迁移版"/shelf.STORE
    rows=shelf.lookup(db,["温度漂移","adc"],verify=True)
    assert len(rows)==1 and rows[0]["location"]=="行 1–2"
    assert shelf.lookup(db,["example"],names=True)[0]["use"]=="catalogue_only"
    assert not (db.parent/rows[0]["asset"]).is_symlink()
    (db.parent/rows[0]["asset"]).write_bytes(b"changed")
    assert not shelf.lookup(db,["温度漂移"],verify=True)
    assert not shelf.lookup(db,["热阻"])
    with pytest.raises(ValueError):
        shelf.make_index([db.parent],db)


def test_workpoint_feedback_and_drift(tmp_path):
    args=["start","verify","--work","--compact","--study","stub","--value","edge=10",
          "--value","length=0.15","--value","vf=0.66"]
    study=cli(*args)["calculation"]
    raw=tmp_path/"observation.json"
    receipt=tmp_path/"reference.json"
    base=dict(snapshot=study["snapshot"],method="independent_calculation",unit="m",choice="支线长度")
    for val,u,outcome in [(0.25,0.001,"backtrack"),(0.19,0.02,"resolve_uncertainty"),
                           (0.15,0.001,"corroborated_point_only")]:
        write(raw,dict(base,value=val,uncertainty=u))
        write(receipt,dict(base,artifact=raw.name,sha256=shelf.digest(raw)))
        assert cli(*args,"--observed",receipt)["loop"]["state"]==outcome
    args[-1]="vf=0.68"
    assert "失效" in cli(*args,"--observed",receipt,code=1)
    args[-1]="vf=0.66"
    raw.write_bytes(b"changed")
    assert "摘要" in cli(*args,"--observed",receipt,code=1)


def test_public_ui_without_private_sources(tmp_path):
    out=tmp_path/"演练.html"
    summary=workbench.build(SKILL,out)
    assert summary["shelf"] is None and summary["trials"]>=80
    html=out.read_text(encoding="utf-8")
    assert "__WORK_DATA__" not in html and "official_link_only" in html
    assert "page_read" not in html.split('id="data">')[1].split("</script>")[0]
    with pytest.raises(FileExistsError):
        workbench.build(SKILL,out)
    spec=importlib.util.spec_from_file_location("publish_check",BASE/"scripts/check_publication.py")
    scanner=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scanner)
    assert (0,"generated-workbench-with-local-data") in list(scanner.content_findings(out.read_bytes()))


def test_user_sweep_uses_bound_input_only(tmp_path):
    file=tmp_path/"work.json"
    row=studies.run("stub",dict(edge=7,vf=0.63,length=0.1))
    workrow={"schema":"hardware-work-v1","calculation":row,"goal":"私有项目标题不导出"}
    write(file,workrow)
    out=tmp_path/"project.html"
    workbench.build(SKILL,out,file)
    raw=out.read_text(encoding="utf-8")
    assert "私有项目标题不导出" not in raw
    data=json.loads(raw.split('id="data">')[1].split('</script>')[0])
    assert data["active"]=="stub" and data["models"]["stub"]["workingValue"]==7
    assert any(r["snapshot"]==row["snapshot"] for r in data["models"]["stub"]["trials"])
    row["inputs"]["edge"]=8
    write(file,workrow)
    with pytest.raises(ValueError):
        workbench.from_work(file)
    write(file,dict(workrow,calculation=studies.run("stub",{},example=True)))
    with pytest.raises(ValueError):
        workbench.from_work(file)


@pytest.mark.skipif(not os.environ.get("HARDWARE_TEST_NGSPICE_CLI"), reason="需要本机 ngspice")
def test_actual_ngspice_corner_replay(tmp_path):
    actual=filter_experiment.execute(tmp_path/"new",{},True,os.environ["HARDWARE_TEST_NGSPICE_CLI"])
    assert actual["agreement"] and actual["measurements"]==72
    assert actual["native_all_candidates"]=="fail"
    assert [x["screen"] for x in actual["comparison"]]==["outside","outside","inside"]
