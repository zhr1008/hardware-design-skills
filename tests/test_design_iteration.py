"""从工作态选择、回读、独立重算到输出。合成输入均不作为生产验收。"""
from contextlib import closing
from copy import deepcopy
import gzip
import json
import math
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
import pytest

REPO=Path(__file__).resolve().parents[1]
ROOT=REPO/"skills/hardware"
S=ROOT/"scripts"
sys.path.insert(0,str(S))
import design_studies as studies
import engineering_work as work
import engineering_iteration as iteration
import circuit_study
import reference_index as shelf
import reference_ocr as ocr
import workbench_server as server


def run(*args, expected=0):
    proc=subprocess.run([sys.executable,"-B","-X","utf8",str(S/"design_flow.py"),*map(str,args)],
                        capture_output=True,encoding="utf-8",timeout=240)
    assert proc.returncode in (expected if isinstance(expected,tuple) else (expected,)),(proc.stderr,proc.stdout[:560])
    return json.loads(proc.stdout) if proc.stdout else proc.stderr


def write(path, obj):
    path.write_text(json.dumps(obj,ensure_ascii=False),encoding="utf-8")
    return path


def trial(key,**settings):
    return studies.run(key,settings,example=True)


def provided(key,**settings):
    return studies.run(key,trial(key,**settings)["inputs"])


def record(study):
    return {"schema":"hardware-work-v1","calculation":study,"mode":"design","baseline":None}


def get_metrics(entry,n=0):
    return {item["id"]:item for item in entry["candidates"][n]["metrics"]}


@pytest.mark.parametrize("question,model",[
    ("SAR ADC，多通道采样和低通","adc-chain"),("两线总线上拉温漂与并联","bus-corners"),
    ("隔离 SPI 往返时序","spi-link"),("LDO 低压差与板上结温","rail-thermal"),
    ("Buck 满载纹波","buck-stage"),("散热片导热垫厚度选择","pad-stack"),
    ("满配端子与线束压降","harness"),("BLE 天线发射功率与通信距离","rf-link"),
])
def test_work_opens_only_relevant_questions(question,model):
    outcome=run("start","design","--work","--compact","--intent",question)
    action=outcome["next_study"]
    assert action["model"]==model and action["confirm"] and "example" not in action["inputs"]
    assert set(action["inputs"])==set(studies.STUDIES[model]["fields"])
    assert outcome["calculation"] is None and outcome["decision"]["formal_decision"]=="not_assessed"
    assert outcome["projects"][0]["status"]=="official_link_only"


def test_dispatch_without_out_of_scope_tools():
    r=run("start","release","--work","--compact","--intent","工位接线图、BOM、实际装配版与底板")
    assert {"wiring","manufacturing"}.issubset(r["route"])
    assert "stencil" not in r["suggested_studies"] and "harness" not in r["suggested_studies"]
    assert "stencil" in run("start","release","--work","--compact","--intent","钢网开口")["suggested_studies"]
    r=run("start","review","--work","--compact","--intent","隔离 SPI 延迟")
    assert "ad-saved" not in [t["action"] for t in r["tools"]]
    for prompt in ("多相 Buck 故障","ΔΣ ADC 低通","核对 BOM，不涉及钢网"):
        assert not {"buck-stage","adc-chain","stencil"}.intersection(work.recommend(["power","conversion","manufacturing"],prompt,None))


def test_numeric_boundaries_do_not_hide_bad_candidates():
    adc=trial("adc-chain")
    assert [x["screen"] for x in adc["candidates"]]==["outside","outside","inside"]
    metrics=get_metrics(adc,2)
    assert metrics["window"]["value"]==2
    assert metrics["settling"]["value"]==pytest.approx(2.5e6*math.exp(-2e-6/(152*1.038e-9)))
    assert get_metrics(trial("adc-chain",rate=2))["nyquist"]["screen"]=="outside"
    none=get_metrics(trial("adc-chain",rate=500))
    assert none["window"]["screen"]=="outside" and none["settling"]["screen"]=="uncertain"
    bus=trial("bus-corners",cap=210)
    assert get_metrics(bus)["low"]["value"]==pytest.approx(3400/(1150*.99*.994))
    assert get_metrics(bus)["low"]["screen"]=="outside" and get_metrics(bus)["rise"]["screen"]=="inside"
    assert trial("bus-corners",cap=210,ohm=1200)["status"]=="within_model"
    assert get_metrics(trial("bus-corners",cap=210,ohm=1200,parallel=1000))["low"]["screen"]=="outside"
    assert get_metrics(trial("bus-corners",cap=281,ohm=1200))["rise"]["screen"]=="outside"


def test_mixed_limits_independent_and_backtracking():
    spi=trial("spi-link",frames=1e6)
    assert all("throughput" in c["violations"] for c in spi["candidates"])
    assert trial("spi-link",setup=1000)["status"]=="revisit_model_or_design"
    r=trial("rail-thermal",vin_min=3.4)
    assert all("headroom" in c["violations"] for c in r["candidates"])
    assert get_metrics(r,0)["junction"]["value"]==pytest.approx(55+85*((5.25-3.3*.98)*.4+5.25*.001))
    a=get_metrics(trial("buck-stage",amps=.1,light=.1))
    assert a["ccm"]["screen"]=="outside" and a["ripple"]["screen"]=="uncertain"
    assert a["current_limit"]["screen"]=="uncertain"
    b=get_metrics(trial("buck-stage"))
    assert b["current_limit"]["value"]==pytest.approx(3+5*(1-5/30)*1000/(6.8*400)/2)
    pad=get_metrics(trial("pad-stack",gap_max=1.5))
    assert pad["contact"]["screen"]=="outside" and pad["temperature"]["screen"]=="uncertain"
    h=get_metrics(trial("harness"))
    assert h["at_load"]["value"]==pytest.approx(12-6*(4*.01724*(1+65*.00393)+.020))
    assert h["contact"]["value"]==pytest.approx(.18)
    rf=get_metrics(trial("rf-link",tx=15))
    assert rf["eirp"]["screen"]=="outside" and rf["link_margin"]["screen"]=="inside"
    for obj,bad in [("bus-corners",{"external_tol":1}),("buck-stage",{"vout":19}),
                    ("spi-link",{"duty_min":95}),("rf-link",{"distance":0}),
                    ("rail-thermal",{"vin_min":7}),("harness",{"contacts":.5}),
                    ("pad-stack",{"strain_min":0}),("adc-chain",{"channels":1.5})]:
        with pytest.raises(ValueError):
            trial(obj,**bad)


def test_single_run_reusable_artifact_and_bounded_output(tmp_path):
    path=tmp_path/"多通道采样工作单.json"
    cmd=["start","design","--work","--compact","--study","adc-chain","--example","--save-work",path]
    response=run(*cmd)
    source=json.loads(path.read_bytes())
    assert source["schema"]=="hardware-work-v1" and source["decision"]==response["decision"]
    assert response["work_sha256"]==shelf.digest(path) and response["candidate_count"]==3
    assert len(json.dumps(response,ensure_ascii=False).encode())<len(path.read_bytes())/2
    assert run(*cmd,expected=2) and response["work_sha256"]==shelf.digest(path)
    assert "--work" in run("start","plan","--save-work",tmp_path/"unexpected.json",expected=2)
    diff=run("start","design","--work","--previous-work",path,"--value","dead=1.5")
    assert diff["calculation"]["input_kind"]=="example" and diff["change"]["changed_inputs"]["dead"]==[.5,1.5]
    assert not (tmp_path/"unexpected.json").exists()


def test_previous_work_metric_reuse_and_counterexample(tmp_path):
    prior=provided("bus-corners",ohm=1200,cap=210)
    path=write(tmp_path/"工作单.json",record(prior))
    args=["start","eco","--work","--compact","--previous-work",path,"--value","cap=450"]
    r=run(*args)
    assert r["decision"]["model"]=="revisit_model_or_design"
    assert r["change"]["recheck"]==["1200 Ω/rise"] and r["change"]["unchanged_numeric_checks"]==["1200 Ω/low"]
    assert r["decision"]["operation_authorized"] is False and not r["change"]["old_receipt_valid_for_new_snapshot"]
    assert "混入" in run(*args,"--example",expected=2)
    z=record(prior)
    z["baseline"]={"variant":"other"}
    write(path,z)
    assert "变体" in run(*args,expected=1)
    z=record(prior)
    z["calculation"]["inputs"]["cap"]=200
    write(path,z)
    assert "修改" in run(*args,expected=1)
    write(path,record(trial("bus-corners")))
    assert run(*args)["decision"]["input_kind"]=="example"


def test_reverse_windows_and_new_boundary_artifacts():
    bus=trial("bus-corners")
    window=bus["windows"][0]
    assert window["lower"]==pytest.approx(3400/3/.99/.994)
    assert window["upper"]==pytest.approx(300000/(.8473*300)/1.01/1.006)
    assert trial("bus-corners",parallel=820)["windows"][0]["empty"]
    assert trial("bus-corners",cap=50,parallel=4000)["windows"][0]["upper"] is None
    assert trial("spi-link",frames=20000)["windows"][0]["empty"]
    assert trial("pad-stack",gap_max=1.6)["windows"][0]["empty"]
    assert trial("buck-stage",imax=2)["windows"][0]["empty"]
    assert trial("rail-thermal",ambient=120)["windows"][1]["empty"]
    assert trial("harness",contact=120)["windows"][0]["empty"]
    assert trial("rf-link",distance=5000)["windows"][0]["empty"]
    assert trial("adc-chain",dead=700)["windows"][0]["empty"]
    bus["windows"][0]["upper"]=999999
    with pytest.raises(iteration.Conflict):
        iteration.validated_work(record(bus))


def test_observation_binds_metric_unit_and_raw_artifact(tmp_path):
    study=provided("bus-corners",ohm=1200,cap=210)
    payload=dict(snapshot=study["snapshot"],choice="1200 Ω",unit="ns",metric="rise",method="simulation")
    raw=tmp_path/"synthetic.json"
    ticket=tmp_path/"receipt.json"
    for n,result in [(220,"within_observed_limit"),(300,"overlap"),(310,"contradiction")]:
        write(raw,dict(payload,value=n,uncertainty=1))
        write(ticket,dict(payload,artifact=raw.name,sha256=shelf.digest(raw)))
        assert work.feedback(study,ticket)["result"]==result
    with pytest.raises(iteration.Conflict):
        work.feedback(provided("bus-corners",ohm=1200,cap=211),ticket)
    write(ticket,dict(payload,metric="low",unit="mA",artifact=raw.name,sha256=shelf.digest(raw)))
    with pytest.raises(iteration.Conflict):
        work.feedback(study,ticket)
    write(ticket,dict(payload,metric=None,artifact=raw.name,sha256=shelf.digest(raw)))
    with pytest.raises(ValueError):
        work.feedback(study,ticket)


def test_supply_must_be_suitable_for_circuit_and_order_separately():
    r=provided("bus-corners",cap=210,ohm=1200)
    items=[]
    for resistance,tag in [(1150,"comparable"),(1200,"pending"),(1200,"comparable")]:
        items.append(dict(mpn="EX-"+str(len(items)),lcsc_code="C"+str(len(items)+1),domestic_preference=False,
                          card_parameters={"ohm":str(resistance),"tol":"1","ppm":"100"},status=tag,conflicts=[]))
    body={"report":{"results":items}}
    iteration.supply_fit(r,body)
    assert items[0]["design_fit"]["violations"]==["low"]
    assert items[1]["design_fit"]["status"]=="within_model"
    assert [v["mpn"] for v in body["eligible"]]==["EX-2"] and not body["automatic_selection"]
    iteration.supply_fit(trial("bus-corners",ohm=1200,cap=210),body)
    assert not body["eligible"] and body["status"]=="example_only"
    del items[2]["card_parameters"]["ppm"]
    iteration.supply_fit(r,body)
    assert items[2]["design_fit"]["missing"]==["ppm"] and not body["eligible"]
    iteration.supply_fit(provided("rail-thermal"),body)
    assert body["binding"]=="unbound_to_numeric_model"


def test_portable_ocr_rejects_unbound_or_damaged_content(tmp_path):
    pdf=pytest.importorskip("pymupdf")
    src=tmp_path/"资料"/"书籍"
    src.mkdir(parents=True)
    file=src/"样本.pdf"
    with pdf.open() as doc:
        page=doc.new_page()
        page.insert_text((50,50),"An independent native paragraph for the page test.")
        doc.new_page()
        doc.new_page()
        doc.save(file)
    index=tmp_path/"skill"/shelf.STORE
    shelf.make_index([src.parent],index)
    original=shelf.digest(index)
    sha=shelf.digest(file)
    src.rename(tmp_path/"detached")
    assert ocr.plan(index)[0]["pages"]==[2,3]
    folder=tmp_path/"chunks"/sha
    folder.mkdir(parents=True)
    text="回流路径改变时检查参考平面的连续性并重新核对信号质量"
    rows=[dict(page=2,method="fixture",text=text,source_sha256=sha),dict(page=3,method="fixture",text="",source_sha256=sha)]
    out=index.with_name("combined.sqlite")
    def save(rows):
        with gzip.open(folder/"part.jsonl.gz","wt",encoding="utf8") as f:
            for row in rows:f.write(json.dumps(row,ensure_ascii=False)+"\n")
    for bad in (rows[:1],rows+rows,[dict(rows[0],page=1),rows[1]],[dict(rows[0],source_sha256="0"*64),rows[1]],
                [dict(rows[0],source_sha256=None),rows[1]]):
        save(bad)
        with pytest.raises(ValueError):
            ocr.merge(index,folder.parent,out)
        assert not out.exists() and shelf.digest(index)==original
    save(rows)
    result=ocr.merge(index,folder.parent,out)
    assert result["coverage"]["ocr_candidate"]==1 and result["coverage"]["inspect_image"]==1
    assert not ocr.plan(out)
    assert shelf.lookup(out,["回流路径"],verify=True,published_only=True)[0]["origin"]=="ocr_candidate"
    assert shelf.read_page(out,sha,1)["status"]=="source_index"
    assert shelf.read_page(out,sha,3,render=tmp_path/"page.png")["status"]=="inspect_image"
    assert (tmp_path/"page.png").read_bytes().startswith(b"\x89PNG")
    with closing(sqlite3.connect(out)) as db:
        db.execute("UPDATE units SET body='altered' WHERE loc='PDF 2'")
        db.commit()
    with pytest.raises(ValueError,match="摘要"):
        shelf.read_page(out,sha,2)


def test_local_workbench_numeric_allowlist():
    ok=provided("spi-link")["inputs"]
    assert server.calculate({"model":"spi-link","inputs":ok})["calculation"]==trial("spi-link")
    assert server.calculate({"model":"spi-link","inputs":ok,"input_kind":"provided"})["calculation"]==provided("spi-link")
    actual=server.calculate({"model":"spi-link","inputs":ok,"previous":dict(ok,mhz=1)})
    assert actual["change"]["changed_inputs"]["mhz"]==[1,ok["mhz"]]
    for bad in ({"model":"other","inputs":ok},{"model":"spi-link","inputs":{}},
                {"model":"spi-link","inputs":dict(ok,mhz=False)},{"model":"spi-link","inputs":dict(ok,mhz=math.inf)},
                {"model":"spi-link","inputs":ok,"path":"external"}):
        with pytest.raises(ValueError):
            server.calculate(bad)


def test_closed_window_round_trip_and_open_boundary():
    pad=dict(thickness=1,tol=0,gap_max=.9,gap_min=.8,strain_min=10,strain_max=25)
    assert get_metrics(trial("pad-stack",**pad))["contact"]["screen"]=="inside"
    assert get_metrics(trial("pad-stack",**dict(pad,thickness=.999999999)))["contact"]["screen"]=="outside"
    for model,k,bound,metric in [("adc-chain","rate","upper","settling"),("rail-thermal","vin_min","lower","headroom")]:
        x=trial(model)["windows"][0][bound]
        assert get_metrics(trial(model,**{k:x}))[metric]["screen"]=="inside"
        beyond=x+(1e-8 if bound=="upper" else -1e-8)
        assert get_metrics(trial(model,**{k:beyond}))[metric]["screen"]=="outside"
    assert get_metrics(trial("adc-chain",rate=2))["nyquist"]["screen"]=="outside"


def test_power_reset_retrieval_is_not_filled_by_unrelated_bus_sources():
    out=run("start","bringup","--work","--compact","--intent","负载阶跃后 MCU 复位，核查供电、温升和固件")
    assert out["route"][:2]==["mcu","pdn"]
    assert set(v["topic"] for v in out["reading"])=={"mcu","pdn"}
    assert {"PMP15039","SPRA953D"}<={x["name"] for x in out["projects"]}


def test_prepare_new_output_only_and_check_input_snapshot(tmp_path):
    sample=record(provided("bus-corners",cap=210,ohm=1200))
    folder=tmp_path/"prototype"
    report=circuit_study.generate(sample,folder)
    assert report["verification"]=="pending" and not report["may_release"] and not report["may_order"]
    assert {"study.kicad_sch","design-values.csv","pullup/experiment.cir"}.issubset(report["files"])
    with pytest.raises(FileExistsError):
        circuit_study.generate(sample,folder)
    altered=deepcopy(sample)
    altered["calculation"]["candidates"][0]["metrics"][0]["value"]=0
    with pytest.raises(iteration.Conflict):
        circuit_study.generate(altered,tmp_path/"fake")
    with pytest.raises(ValueError):
        circuit_study.generate(record(provided("bus-corners")),tmp_path/"unfit")
    assert not (tmp_path/"fake").exists() and not (tmp_path/"unfit").exists()


@pytest.mark.parametrize("model,kwargs,values",[
    ("adc-chain",{},33),
    ("bus-corners",dict(ohm=2200,cap=170,parallel=3300,external_tol=2,vdd=3.6),2),
])
@pytest.mark.skipif(not all(os.environ.get(k) for k in ("HARDWARE_TEST_NGSPICE_CLI","HARDWARE_TEST_KICAD_CLI")),
                    reason="需要 KiCad CLI 与 ngspice")
def test_generate_native_model_and_changed_net(tmp_path,model,kwargs,values):
    kicad=os.environ["HARDWARE_TEST_KICAD_CLI"]
    ng=os.environ["HARDWARE_TEST_NGSPICE_CLI"]
    working=write(tmp_path/"work.json",record(provided(model,**kwargs)))
    out=tmp_path/"prototype"
    receipt=run("prototype",working,"--output-dir",out,"--kicad-cli",kicad,"--ngspice-cli",ng,expected=(0,2))
    assert receipt["simulation_agrees"] and receipt["connectivity_matches"],receipt["issues"]
    assert sum(r["readings"] for r in receipt["checks"]["ngspice"].values())==values
    assert not receipt["may_release"] and receipt["checks"]["kicad"]["status"] in {"pass","pending"}
    if receipt["checks"]["kicad"]["erc"]=="coverage_incomplete":
        assert receipt["verification"]=="pending" and "erc_coverage" in receipt["issues"]
    doc=out/"study.kicad_sch"
    before=doc.read_text(encoding="utf8")
    token="2200R" if model=="bus-corners" else "4700R"
    assert token in before
    doc.write_text(before.replace(token,"9999R"),encoding="utf8",newline="\n")
    replay=run("prototype",working,"--recheck",out,"--output-dir",tmp_path/"again","--kicad-cli",kicad,expected=1)
    assert replay["status"]=="fail" and not replay["source_bytes_match"] and replay["connectivity"]["status"]!="pass"
    if model=="bus-corners":
        assert '(label "SCL"' in before
        doc.write_text(before.replace('(label "SCL"','(label "WRONG"'),encoding="utf8",newline="\n")
        replay=run("prototype",working,"--recheck",out,"--output-dir",tmp_path/"renamed","--kicad-cli",kicad,expected=1)
        assert replay["connectivity"]["status"]=="fail" and not replay["source_bytes_match"]
