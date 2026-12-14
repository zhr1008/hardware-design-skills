"""Offline contract challenges. Inputs are synthetic and contain no supplier payload."""
from pathlib import Path
import sys

import pytest

ROOT=Path(__file__).resolve().parents[1]/"skills"
HOME=ROOT/"hardware"
sys.path.insert(0,str(HOME/"scripts"))
import design_realization as flow
import design_graph as graph
import synthesize
import graph_kicad
import board_candidate
import copper_audit
import knowledge_use
import multilayer
import ac_crosscheck
import land_patterns
import engineering_work


def load(key):
    return flow.read(HOME/"assets/design-briefs"/(key+".json"))


def realize(brief, choice=0):
    plans,_=synthesize.plan(brief)
    result=synthesize.realize(brief,plans[choice])
    result["land_patterns"]=land_patterns.resolve(result)
    result["snapshot"]=graph.freeze(result)
    return result


def test_knowledge_has_single_owner_and_hits_from_facts():
    pack,index,rules,_=knowledge_use.policy()
    assert set(rules)==set(index) and len(rules)>=98
    assert len({g["id"]for g in pack["groups"]})==len(pack["groups"])
    for rule,spec in index.items():
        assert spec["topic"] in engineering_work.playbook()["topics"]
        assert rules[rule]["evidence"] and rule in knowledge_use.match(spec["terms"][0])
    raw=load("dual-filter")
    raw["intent"]="接口甲与乙"
    keys=knowledge_use.match(raw["intent"],knowledge_use.features(raw))
    assert {"filter-q-gain","adc-antialias-budget","decoupling-via-pair","analog-capacitive-load"}<=set(keys)
    assert not knowledge_use.match("指示灯参数微调，不涉及高速和功率级")
    for phase in knowledge_use.PHASE:
        report=knowledge_use.outline("ADC 前端和抗混叠",phase,[])
        assert report["screened"]==len(index) and report["prompts"]


def test_active_filter_generated_and_loaded_from_real_pin_order():
    b=load("dual-filter")
    plans,trace=synthesize.plan(b)
    assert trace[0]["structures"]==3 and plans[0][0]["hard_conflicts"]
    selected=next(p for p in plans if p[0]["topology"]=="RC_SK" and not p[0]["hard_conflicts"])
    physical=synthesize.realize(b,selected)
    assert len(physical["placement_intent"])==4
    assert all(row["basis"]=="prototype_assumption" for row in physical["placement_intent"])
    assert physical["parts"]["U1"]["pins"]["6"]==physical["parts"]["U1"]["pins"]["7"]
    from math import log10
    for m in physical["tests"][0]["metrics"]:
        f=m["at"]
        v=ac_crosscheck.solve(physical,physical["tests"][0],f)
        point=next(k for k in selected[0]["settings"]["ranges"] if k["hz"]==f)
        assert 20*log10(abs(v["Y1"]))==pytest.approx(point["nominal_db"],abs=1e-8)
    b["blocks"][0]["pinmap"].update({"1":"minus_a","2":"out_a"})
    with pytest.raises(ValueError,match="顺序"):
        synthesize.realize(b,selected)


def test_substitution_unknown_and_operating_limits_are_distinct():
    b=load("dual-filter")
    g=realize(b,1)
    ev=knowledge_use.evaluate(g,b,{},[])
    assert any(x["action"]=="needs_evidence" and "介质" in x["reason"] for x in ev)
    b["blocks"][0]["supply_v"]=5.9
    assert any(e["action"]=="revise" and e["rule"]=="absolute-max-is-not-operating"
               for e in knowledge_use.evaluate(g,b,{},[]))


def test_replan_changes_failed_block_instead_of_repeating_other_sweeps():
    b={"blocks":[{"id":"sense"},{"id":"io"}]}
    a={"topology":"simple"}
    alt={"topology":"different"}
    queue=[(a,a),(a,alt),(alt,a)]
    report={"rejected_tests":["sense_band"]}
    flow.steer(b,queue,1,report,queue[0])
    assert queue[1]==(alt,a) and report["retry"]["failed_blocks"]==["sense"]
    other={"rejected_tests":["unrelated"]}
    flow.steer(b,queue,1,other,queue[0])
    assert "retry" not in other


@pytest.mark.parametrize("layers",[4,6])
def test_real_copper_is_on_the_requested_layers(tmp_path,layers):
    b=load("paired-link")
    b["board"]["layers"]=layers
    if layers==6:
        b["board"]["routing"]["pairs"][0]["layer"]="In2.Cu"
    g=realize(b)
    meta=graph_kicad.generate(tmp_path,g)
    result=board_candidate.build(tmp_path,g,meta)
    assert result["bounded"] and result["integrity"]["ok"]
    assert result["copper"]["planes"][0]["layers"]==[1,layers-2]
    report=result["integrity"]["limits"][-1]
    assert report["actual_mm"]==0 and report["parallel_mm"]>=32 and report["impedance"]=="not_solved"
    traces=result["copper"]["segments"]
    assert all(t[1]==(2 if layers==6 else 0)for t in traces if t[0] in ("DIFFN","DIFFP"))
    assert '(filled_polygon' in (tmp_path/"Design.kicad_pcb").read_text(encoding="utf8")


def test_invalid_layer_and_return_window():
    b=load("paired-link")
    g=realize(b)
    g["board"]["layers"]=3
    with pytest.raises(ValueError,match="层"):
        board_candidate.rules(g)
    g["board"]["layers"]=4
    g["board"]["routing"]["pairs"][0]["layer"]="In1.Cu"
    with pytest.raises(ValueError,match="差分"):
        board_candidate.rules(g)
    b=load("paired-link")
    b["ports"]["J2"]["pins"][1:3]=["DIFFN","DIFFP"]
    g=realize(b)
    r=board_candidate.rules(g)
    grid=multilayer.MultilayerGrid(g,r,board_candidate.placement(g,r,0))
    with pytest.raises(ValueError,match="极性"):
        grid.route(0)
    assert multilayer.hits_window((0,0),(5,5),(1,1,3,3),0)
    assert not multilayer.hits_window((0,0),(5,5),(1,3,2,4),0)


def test_copper_audit_detects_open_short_and_missing_window():
    r=dict(stack=["F","G1","G2","B"],references=[1,2],signals=[0,3],height_mm=20,width_mm=24,
           clearance_mm=.2,edge_mm=1,trace_mm=.2,keepouts=[],via_mm=.7)
    def pad(net,x,y,hole=0):
        return dict(net=net,xy=[x,y],height=1,width=1,drill=hole,shape="rect")
    pads={"U.1":pad("SIG",3,3),"U.2":pad("SIG",19,3),"U.3":pad("GND",5,7,.4)}
    line=[("SIG",0,(3,3),(19,3))]
    plane=[dict(net="GND",bounds=[1,1,23,19],layers=[1,2],voids=[[10,2,12,4]])]
    assert copper_audit.audit(r,pads,line,[("SIG",(11,3))],plane)["status"]=="pass"
    assert copper_audit.audit(r,pads,[],[],plane)["status"]=="fail"
    assert copper_audit.audit(r,pads,line,[("SIG",(7,3))],plane)["status"]=="fail"
    assert copper_audit.audit(r,pads,line+[("BAD",0,(10,2),(10,6))],[],plane)["status"]=="fail"


def test_local_signal_wires_do_not_bridge_channels_or_nc(monkeypatch):
    # Exercise the real symbol backend when installed, without opening the GUI.
    pytest.importorskip("altium_monkey")
    monkeypatch.syspath_prepend(str(ROOT/"altium-library/scripts"))
    import graph_altium as ad
    parts={"U1":{"kind":"IC","block":"a","names":{"4":"Y"},"pins":{"4":"S"}},
           "R1":{"kind":"R","block":"a","pins":{"1":"S","2":"Y"}},
           "C1":{"kind":"C","block":"b","pins":{"1":"Y","2":"GND"}}}
    locations={"U1":(900,900),"R1":(3000,900),"C1":(5000,900)}
    pins={("U1","1"):(400,1100,"FB"),("U1","2"):(400,1000,"FB"),
          ("U1","3"):(400,900,None),("U1","4"):(1400,900,"S"),
          ("R1","1"):(2800,900,"S"),("R1","2"):(3200,900,"Y"),
          ("C1","1"):(4800,900,"Y"),("C1","2"):(5200,900,"GND")}
    assert ad.signal_order(parts,["U1","R1"])==["U1","R1"]
    assert [(net,len(path)) for net,path,_ in ad.local_wires(parts,locations,pins)]==[("FB",4),("S",2)]
    pins["U1","2"]=(400,1000,"OTHER")
    pins["R1","1"]=(2800,1000,"S")
    assert not list(ad.local_wires(parts,locations,pins))


def test_saved_rules_and_return_scope(monkeypatch):
    import struct
    monkeypatch.syspath_prepend(str(ROOT/"altium-library/scripts"))
    from altium_rules import routing_rules, wanted
    r=dict(trace_mm=.18,clearance_mm=.2,hole_mm=.3,via_mm=.65,pairs=[{"gap_mm":.28}],
           critical=["CLK"],return_mm=2.5,references=[1,4])
    payload=b""
    for key,limits in wanted(r).items():
        scope="DifferentNets" if key=="Clearance" else "AnyNet"
        raw=(f"|RULEKIND={key}|SCOPE1EXPRESSION=All|SCOPE2EXPRESSION=All|NETSCOPE={scope}|ENABLED=TRUE"
             "|VIASTYLE=Through Hole"+"".join("|"+k+"=10mil" for k in limits)).encode()+b"\0"
        payload+=struct.pack("<HI",1,len(raw))+raw
    with pytest.raises(ValueError,match="Rules6"):
        routing_rules(payload,r)
    current=routing_rules(payload,r,author=True)
    assert routing_rules(current,r)==sorted(wanted(r))
    for bad in (current[:-1],current.replace(b"=All",b"=Top",1),
                current.replace(b"7.0866mil",b"9.0866mil",1)):
        with pytest.raises(ValueError,match="Rules6"):
            routing_rules(bad,r)
    route=dict(planes=[{"contacts":[[0,0]]}],vias=[("S",(6,6)),("CLK",(1,0))],
               segments=[(net,i,p,(10,5)) for net,p in [("S",(6,6)),("CLK",(1,0))] for i in [0,5]])
    audit=multilayer.return_coverage(r,route)
    assert [i["status"]for i in audit["items"]]==["review","near"]
    assert audit["review_count"]==1


def test_source_change_cannot_reuse_authority(tmp_path):
    import design_basis
    b=load("dual-filter")
    work=dict(schema="hardware-work-v1",mode="design",goal=b["intent"],route=["filters"],rules=[],actions=[],
              checks=[],branches=[],reading=[],projects=[])
    basis=design_basis.obtain(b,tmp_path,work,board=True)
    assert not basis["verified_pages"]
    assert all(r["status"]=="official_link_only" for r in basis["primary"])
    basis["use"]["rules_sha256"]="0"*64
    with pytest.raises(flow.decision.system_contract.ContractConflict,match="规则"):
        knowledge_use.recheck_sources(basis,tmp_path)
    folder=tmp_path/"assets/engineering-library/reference-projects/design-evidence"
    folder.mkdir(parents=True)
    (folder/"sloa049d.pdf").write_bytes(b"%PDF-replaced")
    basis=design_basis.obtain(b,tmp_path,work,board=True)
    assert basis["use"]["source_warnings"]==["TI SLOA049D"]
    assert any(r["action"]=="needs_evidence" and r["at"]=="TI SLOA049D"
               for r in knowledge_use.evaluate(realize(b,1),b,basis["use"],[]))
