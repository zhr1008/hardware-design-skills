"""The native tools are optional. Fixtures are synthetic and never represent field measurements."""
from copy import deepcopy
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT=Path(__file__).resolve().parents[1]/"skills"
HOME=ROOT/"hardware"
S=HOME/"scripts"
sys.path.insert(0,str(S))
import design_realization as flow
import design_graph as graph
import synthesize
import design_constraints as screening
import design_feedback
import ac_crosscheck
import board_candidate
import graph_kicad
import graph_spice
import land_patterns
import design_view
import kicad_saved_readback


def sample(name):
    return flow.read(HOME/"assets/design-briefs"/(name+".json"))


def prepared(brief,n=0):
    trials,_=synthesize.plan(brief)
    g=synthesize.realize(brief,trials[n])
    g["land_patterns"]=land_patterns.resolve(g)
    g["snapshot"]=graph.freeze(g)
    return g


def call(*args):
    return subprocess.run([sys.executable,"-X","utf8","-B",str(S/"design_flow.py"),"realize",*map(str,args)],
                          capture_output=True,encoding="utf8",timeout=60)


def test_mask_can_invent_a_topology_and_match_independent_node_equations():
    brief=sample("mask")
    trials,trace=synthesize.plan(brief)
    assert trace[0]["structures"]>4 and trace[0]["examined"]>=80
    assert trials[0][0]["confirm"] and not trials[1][0]["confirm"]
    g=prepared(brief,1)
    for target,test in zip(g["choices"][0]["settings"]["corner_checks"],g["tests"]):
        values=ac_crosscheck.solve(g,test,target["hz"])
        db=20*math.log10(abs(values["OUTPUT"]))
        assert db==pytest.approx(target["gain_db"],abs=1e-8)
    assert g["choices"][0]["settings"]["corners_per_point"]==8


def test_formerly_unknown_topology_is_not_a_solver_case():
    b=sample("pins")
    assert "blocks" not in b
    trial_list,_=synthesize.plan(b)
    assert len(trial_list)==4
    gains=[]
    for trial in trial_list:
        g=synthesize.realize(b,trial)
        gains.append([20*math.log10(abs(ac_crosscheck.solve(g,t,t["metrics"][0]["at"])["OUTPUT"])) for t in g["tests"]])
    assert gains[0][1]<-35 and gains[0][2]<-1
    assert gains[-1][0]>-1 and gains[-1][1]<-35 and gains[-1][2]>-1


def test_mix_and_override_preserves_external_tests():
    b=sample("chain")
    g=prepared(b)
    assert g["tests"]==b["tests"]
    assert len(g["nets"]["MID"])==3
    assert {o["function"] for o in g["choices"]}=={"lowpass","attenuate"}
    b.pop("tests")
    with pytest.raises(ValueError,match="external"):
        prepared(b)


@pytest.mark.parametrize("edit",["wrong_id","renamed_net","floating","disconnected","changed","short",
                                 "illegal","duplicate","ambiguous","nonfinite","untyped","injection"])
def test_pin_graph_rejects_unreliable_input(edit):
    b=sample("pins")
    if edit=="wrong_id": b["schema"]="other"
    elif edit=="renamed_net": b["parts"]["R1"]["pins"][0]="input"
    elif edit=="floating": b["parts"]["R1"]["pins"][0]="UNKNOWN"
    elif edit=="disconnected": b["parts"]["R1"]["pins"][0]=None
    elif edit=="short": b["parts"]["R1"]["pins"][0]="TR"
    elif edit=="illegal": b["parts"]["R1"]["pins"][0]="N\n.include extra"
    elif edit=="duplicate": b["search"][0]["refs"].append("R1")
    elif edit=="nonfinite": b["search"][1]["values"]=[float("nan")]
    elif edit=="untyped": b["parts"]["D1"]={"kind":"D","pins":["INPUT","OUTPUT"]}
    elif edit=="injection": b["parts"]["R1"]["netlist"]="not accepted"
    with pytest.raises(ValueError):
        g=prepared(b)
        if edit=="changed":
            g["parts"]["R1"]["value"]=999.0
        if edit=="ambiguous":
            del g["nets"]["TR"]
            g["snapshot"]=graph.freeze(g)
        graph.verify_graph(g)


def test_no_remote_control_text_and_no_unmatched_model(tmp_path):
    g=prepared(sample("pins"))
    bad=deepcopy(g["tests"][0])
    bad["sources"][0]["ac"]="1\n.control"
    with pytest.raises(ValueError):
        graph_spice.compile_test(g,bad)
    for no in ("bad.lib","../bad.lib","x.lib"):
        f=tmp_path/"bad.lib"
        f.write_text(".subckt basic a b\n.control\n.endc\n.ends\n",encoding="ascii")
        with pytest.raises(ValueError):
            graph_spice.include({"file":no,"mpn":"DEMO","name":"basic","sha256":graph.digest(f),
                                 "order":["1","2"],"evidence":"synthetic"},{"mpn":"DEMO"},tmp_path,{})
    f.write_text(".subckt basic a b\nRtest a b 5\n.ends\n",encoding="ascii")
    with pytest.raises(ValueError,match="端口表"):
        graph_spice.include({"file":f.name,"mpn":"DEMO","name":"basic","sha256":graph.digest(f),
                             "order":["1","2"],"ports":["b","a"],"evidence":"synthetic"},
                            {"mpn":"DEMO"},tmp_path,{})


def test_custom_device_cannot_swap_input_and_output():
    spec=sample("pins")
    spec.pop("parts")
    spec.pop("search")
    spec.pop("tests")
    spec["ports"]["J1"]["pins"]=["GND","INPUT","OUTPUT","VCC"]
    spec["devices"]={"op":{"kind":"IC","package":"SOT23_5","names":["OUT","IN-","IN+","VEE","VCC"],
        "models":[{"type":"opamp","order":["3","2","5","4","1"]}]}}
    pinmap={"1":"out","2":"in-","3":"in+","4":"gnd","5":"vdd"}
    spec["blocks"]=[dict(id="stage",function="gain",input="INPUT",output="OUTPUT",supply="VCC",
        supply_v=5,input_max_v=1,gain=2,accuracy=.04,headroom_v=.25,r_tol=.01,resistors=[1000],
        driver="op",pinmap=pinmap,bypass_f=1e-7)]
    assert prepared(spec)["parts"]["U1"]["pins"]["1"]=="OUTPUT"
    pinmap["3"],pinmap["1"]=pinmap["1"],pinmap["3"]
    with pytest.raises(ValueError,match="端口顺序"):
        prepared(spec)


def test_no_model_does_not_become_a_wire_or_a_pass(tmp_path):
    b=sample("pins")
    b["parts"]["U1"]=dict(kind="IC",pins=["INPUT","OUTPUT"],names=["A","Y"])
    g=prepared(b)
    result=graph_spice.experiments(g,tmp_path)
    assert result and all(x["status"]=="needs_evidence" and "缺少仿真模型" in x["error"] for x in result)


def test_deterministic_board_and_actual_pad_readback(tmp_path):
    g=prepared(sample("chain"))
    meta=graph_kicad.generate(tmp_path,g)
    assert meta["library_readback"]["complete_pairs"]
    board=board_candidate.build(tmp_path,g,meta)
    assert board["bounded"] and len(board["candidates"])>=2 and board["segments"]>0
    _,expected,_=graph_kicad.expectations(g,meta["keys"])
    path=tmp_path/"Design.kicad_pcb"
    assert kicad_saved_readback.read_board(path)==expected
    fp=next((tmp_path/"Local.pretty").glob("*.kicad_mod"))
    fp.write_text(fp.read_text(encoding="utf8").replace('(pad "1"','(pad "99"',1),encoding="utf8")
    with pytest.raises(ValueError,match="焊盘"):
        graph_kicad.library_check(tmp_path,g,meta["keys"])


def test_hidden_board_collision_and_wrong_layer(tmp_path):
    b=sample("chain")
    b["board"]={"anchors":{"J1":[10,10],"R1":[10,10]}}
    g=prepared(b)
    with pytest.raises(ValueError,match="冲突"):
        board_candidate.placement(g,board_candidate.rules(g),0)
    g["board"].update(layers=4)
    with pytest.raises(ValueError):
        board_candidate.rules(g)
    with pytest.raises(ValueError):
        land_patterns.canonical_pads({"1":dict(x=0,y=0,width=1,height=1,drill=1)})


def test_cli_offline_is_fresh_and_replay_rejects_tamper(tmp_path):
    b=sample("chain")
    b["intent"]="温度检测 </script><script>sentinel()</script>"
    spec=tmp_path/"input.json"
    flow.write(spec,b)
    target=tmp_path/"包"
    p=call(spec,"--output-dir",target,"--board","--view","--max-trials","1")
    assert p.returncode==2 and not p.stderr,p.stderr
    out=json.loads(p.stdout)
    assert out["status"]=="needs_evidence" and not out["hardware_tested"]
    assert "verified_pages" in flow.read(target/"knowledge.json")
    assert "</script><script>sentinel" not in (target/"design.html").read_text(encoding="utf-8")
    assert call(spec,"--output-dir",target).returncode==2
    assert flow.old_design(target,out["manifest_sha256"])[1]["snapshot"]==out["graph_sha256"]
    lib=target/"project/Local.kicad_sym"
    lib.write_bytes(lib.read_bytes()+b" ")
    check=call(spec,"--output-dir",tmp_path/"recheck","--recheck",target,"--expect",out["manifest_sha256"])
    assert check.returncode==1 and "Local.kicad_sym" in check.stderr


@pytest.mark.parametrize("what",["outside","stale","false_limit","wrong_revision","unit","guard","hash","omitted"])
def test_measurement_only_invalidates_the_correct_point(tmp_path,what):
    spec=sample("pins")
    g=prepared(spec,3)
    packet=design_feedback.template(g)
    tid="ac1600.gain"
    fw="a"*64
    packet.update(kind="synthetic",firmware_sha256=fw,acquisition="反例模拟",board_id="fixture",
                  points={tid:packet["points"][tid]},uncertainty={tid:.1},csv="raw.csv")
    file=tmp_path/"raw.csv"
    with file.open("w",encoding="utf-8-sig",newline="") as stream:
        rows=csv.writer(stream)
        rows.writerow(["test_id","value","unit","board_id","hardware_revision","firmware_sha256"])
        rows.writerow([tid,-34.95 if what=="guard" else -25,"dB" if what!="unit" else "V",
                       "fixture","A9" if what=="wrong_revision" else spec["revision"],fw])
    packet["csv_sha256"]=graph.digest(file)
    if what=="stale":packet["graph_sha256"]="b"*64
    if what=="false_limit":packet["points"][tid]["max"]=0
    if what=="hash":packet["csv_sha256"]="c"*64
    if what=="omitted":packet["uncertainty"]={}
    p=tmp_path/"feedback.json"
    flow.write(p,packet)
    if what in ("outside","guard"):
        _,result=design_feedback.load(p,g,spec)
        assert result["counterexamples"]==([tid] if what=="outside" else [])
        assert bool(result["invalidate"])==(what=="outside")
        assert result["ambiguous"]==([tid] if what=="guard" else [])
        assert result["unmeasured"]
    else:
        with pytest.raises(ValueError):
            design_feedback.load(p,g,spec)


@pytest.mark.skipif(not all(os.environ.get(key) for key in ("HARDWARE_TEST_NGSPICE_CLI","HARDWARE_TEST_KICAD_CLI")),
                    reason="需要本地 KiCad 和 ngspice 验证合成试件")
def test_real_cli_chain_and_independent_repeat(tmp_path):
    brief=HOME/"assets/design-briefs/mask.json"
    args=["--ngspice-cli",os.environ["HARDWARE_TEST_NGSPICE_CLI"],"--kicad-cli",os.environ["HARDWARE_TEST_KICAD_CLI"]]
    target=tmp_path/"case"
    p=call(brief,"--output-dir",target,"--board",*args,"--max-trials","2")
    assert p.returncode==2 and not p.stderr,p.stderr
    decision=json.loads(p.stdout)
    assert decision["selected"]==2 and decision["checks"]=="graph_checked" and not decision["stock_observed"]
    assert all(t["ac_check"][0]["agrees"] for t in flow.read(target/"trial-02/measurements.json"))
    report=flow.read(target/"ecad.json")
    assert report["schematic_graph"]["status"]==report["board_graph"]["status"]=="pass"
    replay=call(brief,"--recheck",target,"--expect",decision["manifest_sha256"],
                "--output-dir",tmp_path/"checked",*args)
    assert replay.returncode==2 and not replay.stderr,replay.stderr
    assert flow.read(tmp_path/"checked/ecad.json")["status"]=="graph_checked"


def test_nominal_notch_does_not_cover_worst_passive_mismatch():
    g=prepared(sample("pins"),3)
    result=ac_crosscheck.endpoint_scan(g)
    assert result["tested"]==768
    assert result["status"]=="corner_counterexample"
    assert result["ranges"][1]["max"]==pytest.approx(-25.23164,abs=.0001)
    for item in g["parts"].values():
        if item["kind"] in ("R","C"):
            item["tolerance"]=.003 if item["kind"]=="R" else .015
    assert ac_crosscheck.endpoint_scan(g)["status"]=="inside_endpoints"


def test_svg_without_visible_ink_is_not_a_drawing(tmp_path):
    schematic=tmp_path/"Design.kicad_sch"
    svg=tmp_path/"Design.svg"
    schematic.write_text("(wire (pts (xy 1.00000 2.00000) (xy 3.00000 2.00000)))",encoding="utf8")
    for stroke,width,expected in (("none",.254,0),("#000",.0001,0),("#005e00",.254,1)):
        svg.write_text(f'<svg><g style="stroke:{stroke};stroke-width:{width}"><path d="M3.0000 2.0000 L1.0000 2.0000"/></g></svg>',
                       encoding="utf8")
        check=flow.ecad.visible_wires(schematic,svg)
        assert check["expected"]==1 and check["visible"]==expected


def test_simulation_input_cannot_reuse_old_condition_digest(tmp_path):
    brief=sample("pins")
    g=prepared(brief,3)
    key="ac1600.gain"
    t=design_feedback.template(g)
    t.update(kind="simulation",points={key:t["points"][key]},execution={})
    with pytest.raises(ValueError,match="执行工况"):
        design_feedback.verify_execution(t,g,brief,[],{},tmp_path)
    t["execution"]["ac1600"]={"test_sha256":"f"*64}
    with pytest.raises(ValueError,match="试验摘要"):
        design_feedback.verify_execution(t,g,brief,[],{},tmp_path)


def test_alternate_device_needs_own_limits_and_pin_mapping():
    b=sample("chain")
    driver={"kind":"IC","names":["A","Y","VCC","GND"],"mpn":"DEMO","source":"example sheet"}
    b["devices"]={"a":driver,"b":dict(driver,mpn="DEMO2")}
    stage={"function":"logic_driver","id":"p","input":"IN","output":"OUT","supply":"VCC","driver":"a",
           "pinmap":{"1":"in","2":"out","3":"vdd","4":"gnd"},"vin_low_max":.4,"vin_high_min":2.8,
           "external_current_a":.005,"load_low_max":.8,"load_high_min":3.3,"absolute_max_v":5.25,
           "vol_max":.5,"voh_min":3.75,"sink_a":.008,"load_f":2e-10,"delay_s":2e-8,"edge_s":1e-6,
           "supply_max_v":5.1,"supply_min_v":4.8,"vt_fall_min":.5,"vt_rise_max":2,"reset_leak_a":6e-6,
           "control_max_a":.002,"series":[33],"bias":[47000,4700],"r_tol":.02,"frequency_hz":25000,
           "bypass_f":1e-7}
    limits={k:stage[k] for k in synthesize.DEVICE_BOUNDARIES["logic_driver"]}
    limits["reset_leak_a"]=15e-6
    stage["alternatives"]=[dict(driver="b",limits=limits,pinmap=stage["pinmap"],open=["典型值"])]
    b["blocks"]=[stage]
    b["ports"]["J1"]["pins"].append("VCC")
    options,_=synthesize.plan(b)
    assert options[1][0]["device_candidate"]=="b" and options[1][0]["settings"]["bias"]==4700
    assert options[1][0]["confirm"]==["典型值"]
    del limits["voh_min"]
    with pytest.raises(ValueError,match="原厂限值"):
        synthesize.plan(b)


def test_anchor_neighbour_first_avoids_avoidable_spacing_conflict():
    g=prepared(sample("chain"))
    g["board"]={"width_mm":36,"height_mm":26,"anchors":{"J1":[17,5]},
                "near":[{"pins":["J1.2","R1.1"],"max_mm":6.5}]}
    rules=board_candidate.rules(g)
    positions=board_candidate.placement(g,rules,1)
    assert board_candidate.proximity(g,positions,rules)[0]["within"]
