"""Port and truth-table synthesis from vendor-independent engineering requirements."""
from copy import deepcopy
from itertools import product
import json
from pathlib import Path
import sys
import subprocess

import pytest

ROOT=Path(__file__).resolve().parents[1]/"skills"
HOME=ROOT/"hardware"
sys.path.insert(0,str(HOME/"scripts"))
import design_realization as flow
import design_graph as wire
import design_target
import synthesize
import logic_synthesis as logic
import port_synthesis as analog
import port_evidence
import graph_drawing
import graph_kicad
import land_patterns
import fit_parts
import functional_route
import functional_placement
import multilayer


def sample(key):
    return flow.read(HOME/"assets/port-targets"/(key+".json"))


def build(request):
    brief=design_target.expand(request)
    plans,summary=synthesize.plan(brief)
    g=synthesize.realize(brief,plans[0])
    g["land_patterns"]=land_patterns.resolve(g)
    g["snapshot"]=wire.freeze(g)
    return brief,g,summary[0]


def missing(g):
    return {"brief_sha256":g["brief_sha256"],"source_pages":[],"primary":[]}


def test_inference_creates_new_brief_exclusively(tmp_path):
    path=tmp_path/"物理输入.json"
    command=[sys.executable,"-X","utf8","-B",str(HOME/"scripts/design_flow.py"),"infer",
             str(HOME/"assets/port-targets/logic.json"),"--save-brief",str(path)]
    def invoke():
        return subprocess.run(command,text=True,capture_output=True,encoding="utf-8",timeout=30)
    first=invoke()
    assert first.returncode==0,first.stderr
    raw=flow.read(path)
    assert raw["behavior"]["technology"]=="SN74HC00DR"
    assert not set(raw)&{"blocks","parts","tests"}
    before=wire.digest(path)
    assert json.loads(first.stdout)["brief_file_sha256"]==before
    assert invoke().returncode==2 and wire.digest(path)==before


def test_inference_requires_an_interface_policy_and_forbids_seeded_connections():
    raw=sample("logic")
    del raw["bench_headers"]
    with pytest.raises(ValueError,match="ports"):
        design_target.expand(raw)
    raw["bench_headers"]=True
    raw["parts"]={"X1":{}}
    with pytest.raises(ValueError,match="未识别"):
        design_target.expand(raw)


def test_rational_matrix_is_independent_of_row_order_and_project_name():
    data=sample("matrix")
    b=data["behavior"]
    expected=analog.matrix(b)
    assert expected["TW"]=={"A":.25,"B":-.25,"C":-.25,"D":.25,"VM":1.0}
    b["calibration"].reverse()
    assert analog.matrix(b)==expected
    b["calibration"][-1]["TW"]+=.025
    with pytest.raises(analog.Infeasible,match="线性关系"):
        analog.matrix(b)


def test_negative_voltage_exposes_exact_input_vertex():
    b=sample("cross")["behavior"]
    for key in b["inputs"]:
        b["inputs"][key]["range_v"]=[.5,2]
    with pytest.raises(analog.Infeasible)as exc:
        analog.matrix(b)
    assert exc.value.witness["input_v"]=={"X":.5,"Y":2}
    assert exc.value.witness["target_v"]==-.25


def test_rank_loss_and_mismatched_profile_are_distinct():
    root=sample("cross")
    data=deepcopy(root["behavior"])
    data["calibration"]=[data["calibration"][0]]*3
    with pytest.raises(ValueError,match="秩不足"):
        analog.matrix(data)
    brief=design_target.expand(root)
    brief["devices"]["op1"]["models"][0]["sha256"]="1"*64
    with pytest.raises(analog.Infeasible,match="模型指纹"):
        synthesize.plan(brief)
    root["behavior"]["supply"]["v"]=3.3
    with pytest.raises(ValueError,match="电源工况"):
        design_target.expand(root)


def test_passive_no_driver_and_no_unearned_evidence():
    b,g,_=build(sample("passive"))
    assert not any(v["kind"]=="IC" for v in g["parts"].values())
    proof=port_evidence.trace(b,g,missing(g))
    assert not proof["summary"]["sources_complete"] and proof["summary"]["within_nominal"]
    assert all(c["input_vertices"]==4 for c in proof["dc"])
    # Re-evaluate a materially different actual resistor despite unchanged target equations.
    r=next(p for p in g["parts"].values() if p["kind"]=="R")
    r["value"]*=3
    g["snapshot"]=wire.freeze(g)
    assert not port_evidence.trace(b,g,missing(g))["summary"]["within_nominal"]


def test_feedback_and_real_pin_order_are_inferred():
    b,g,report=build(sample("cross"))
    assert report["examined"]>1
    assert report["matrix"]["P"]=={"X":1.5,"Y":-.5}
    assert g["channels"][0]["active"] and g["channels"][0]["feed"]
    assert all(c["isolate"] for c in g["channels"] if c["active"] and not c.get("parked"))
    marks=functional_placement.connections(g)
    assert marks["loops"] and marks["nodes"]
    layout=graph_drawing.layout(g)
    assert layout["junctions"] and len(layout["units"]["U1"])==3
    assert all(a[0]==z[0] or a[1]==z[1] for _,a,z in layout["wires"])
    assert port_evidence.trace(b,g,missing(g))["summary"]["within_nominal"]
    for row in b["behavior"]["calibration"]:
        row["P"]=1.5*row["Y"]-.5*row["X"]
    assert analog.matrix(b["behavior"])["P"]=={"Y":1.5,"X":-.5}


def test_combination_full_table_shared_internal_nets_and_hazards():
    b,g,report=build(sample("logic"))
    assert len(report["connections"])==4 and report["propagation_screen_s"]==pytest.approx(69e-9)
    assert report["loads_f"]["BOTH_N"]==pytest.approx(34e-12)
    proof=logic.trace(b,g,missing(g))
    assert all(t["matched"] for t in proof["physical_truth"]) and not proof["origin_verified"]
    assert any(v["output"]=="ONE" and v["levels"]==[0,1,0] for v in proof["arrival"]["examples"])
    assert len(graph_drawing.layout(g)["units"]["U1"])==5
    assert len(graph_drawing.layout(g)["junctions"])>=3
    assert not g["logic"]["gates"][0]["parked"]


def test_two_input_family_is_not_a_fixed_xor_schematic():
    b=sample("logic")["behavior"]
    b["outputs"]=["Y"]
    seen=set()
    for mask in range(1,15):
        if mask in (3,5,10,12):
            continue
        table=[dict(L=a,R=z,Y=(mask>>i)&1) for i,(a,z) in enumerate(product((0,1),repeat=2))]
        ops,depth,_=logic.network(b,table)
        assert ops and depth["Y"]>=1
        for row in table:
            pins={"L":row["L"],"R":row["R"]}
            for op in ops:
                pins[op["out"]]=int(not (pins[op["a"]] and pins[op["b"]]))
            assert pins["Y"]==row["Y"]
        seen.add(len(ops))
    assert len(seen)>=4


def test_three_input_parked_unit_and_schematic_pad_name():
    b,g,_=build(sample("three"))
    trace=logic.trace(b,g,missing(g))
    assert trace["unused_gates"]==1 and len(trace["physical_truth"])==8
    item=g["parts"]["U1"]
    assert item["pins"]["12"]==item["pins"]["13"]=="GND" and item["pins"]["11"] is None
    assert len(graph_drawing.layout(g)["opened"])==1
    assert "U1D-4Y-Pad11" in str(graph_kicad.expectations(g,{k:k for k in g["parts"]}))
    item["pins"]["12"]="VCC"
    with pytest.raises(ValueError,match="悬空"):
        wire.normalize_part("U1",{k:v for k,v in item.items()if k!="display"},{})


def test_logic_voltage_threshold_cutoff_and_missing_rows():
    raw=sample("logic")
    b=design_target.expand(raw)
    b["behavior"]["high_v"]=2.9
    with pytest.raises(analog.Infeasible) as exc:
        synthesize.plan(b)
    assert exc.value.witness["allowed"][0]==3.15
    b["behavior"]["high_v"]=3.15
    assert synthesize.plan(b)[0]
    b["behavior"]["truth"].pop()
    with pytest.raises(ValueError,match="缺输入组合"):
        synthesize.plan(b)


def test_logic_draft_checks_authoritative_package_even_if_code_is_known():
    _,g,_=build(sample("logic"))
    part=g["parts"]["U1"]
    card={"mpn":part["mpn"],"lcsc_code":part["choices"][0],"package":"SOIC-14"}
    assert fit_parts.physical_fit(part,card) is None
    assert "封装" in fit_parts.physical_fit(part,{**card,"package":"SSOP-14"})


def test_no_logic_timing_credit_for_large_load_or_early_sampling():
    b=design_target.expand(sample("logic"))
    b["behavior"].update(load_f=1e-10,sample_s=25e-9)
    advice=synthesize.plan(b)[0][0][0]["confirm"]
    assert any("负载" in x for x in advice) and any("采样点" in x for x in advice)


def test_multidrop_trunk_and_exact_tap_boundaries():
    test={"nets":{"GND":[1,2],"A":[1,2,3]},"board":{"routing":{"trunks":{"A":"In2.Cu"}}}}
    assert "A" in multilayer.stack(test,6)["critical"]
    test["board"]["routing"]["max_length_mm"]={"A":60}
    with pytest.raises(ValueError,match="点对点"):
        multilayer.stack(test,6)
    route={"segments":[("A",2,(0,0),(4,0)),("A",2,(1,0),(1,2))],"vias":[("A",(2,0))]}
    updated=functional_route.split_taps(route)
    assert len(updated["segments"])==4 and updated["length_mm"]==6
    assert functional_placement.orient_pad({"x":1,"y":2,"width":1.5,"height":.6},90)["width"]==.6


def test_reference_text_boxes_skip_vias_and_detect_rotation(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.syspath_prepend(str(ROOT/"altium-library"/"scripts"))
    import overlay_labels
    graph={"parts":{"R27":{}}}
    libs={"R27":{"pads":{"1":{"x":.8,"y":0,"width":1,"height":1}}}}
    r={"width_mm":24,"height_mm":16,"via_mm":.6,"keepouts":[]}
    design={"positions":{"R27":[12,8]},"rules":r,"copper":{"vias":[]}}
    initial=overlay_labels.plan(graph,design,libs)
    design["copper"]["vias"]=[["GND",initial["R27"]]]
    updated=overlay_labels.plan(graph,design,libs)
    assert initial!=updated
    x,y=updated["R27"]
    label=SimpleNamespace(is_designator=True,component_index=0,x_mils=x/.0254,y_mils=(16-y)/.0254,
                          text_content="R27",rotation=0,layer=33,is_mirrored=False,
                          height_mils=.8/.0254,stroke_width_mils=.14/.0254)
    board=SimpleNamespace(texts=[label])
    assert overlay_labels.verify(board,["R27"],r,updated)["horizontal"]==1
    label.rotation=180
    with pytest.raises(ValueError,match="丝印"):
        overlay_labels.verify(board,["R27"],r,updated)


def test_dual_load_open_is_not_a_high_value_fixture():
    b,g,_=build(sample("passive"))
    assert b["behavior"]["loads"][0]["ohm"] is None
    assert not [s for s in g["tests"][0]["sources"] if s["kind"] in ("R","C")]
    assert any(s["kind"]=="R" and s["value"]==1e7 for s in g["tests"][-1]["sources"])
    dc,_=port_evidence.dc(b,g)
    assert len(dc)==2 and dc[0]["matrix"]!=dc[1]["matrix"]


def test_sampling_uses_end_of_edge_and_analog_uses_start():
    b,g,_=build(sample("logic"))
    timing=b["behavior"]
    event=next(t for t in g["tests"][0]["metrics"] if t["id"]=="row1_0")
    assert event["at"]==pytest.approx(timing["period_s"]+timing["edge_s"]+timing["sample_s"],abs=1e-15)
    b,g,_=build(sample("matrix"))
    test=next(t for t in g["tests"] if "_step" in t["id"])
    window=next(m for m in test["metrics"] if m["op"]=="min")
    assert window["from"]==pytest.approx(2*test["condition"]["period_s"]+b["behavior"]["settling"]["after_s"],abs=1e-15)


def test_rule_actions_appear_in_the_applicable_map(tmp_path):
    import design_basis
    for goal,owner in (("logic","decoupling-via-pair"),("three","decoupling-via-pair"),
                       ("passive","filter-source-loading"),("cross","filter-source-loading")):
        b=design_target.expand(sample(goal))
        work=dict(schema="hardware-work-v1",mode="design",goal=b["intent"],route=[],rules=[],actions=[],
                  checks=[],branches=[],reading=[],projects=[])
        evidence=design_basis.obtain(b,tmp_path,work,board=True)
        assert owner in evidence["use"]["applicable"]
