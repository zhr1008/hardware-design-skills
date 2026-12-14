"""Cross-check circuit-selection boundaries and independent simulation, without supplier claims."""
import math
import os
from pathlib import Path
import sys

import pytest

ROOT=Path(__file__).resolve().parents[1]/"skills"
sys.path.insert(0,str(ROOT/"hardware/scripts"))
sys.path.insert(0,str(ROOT/"design-and-review-circuit/scripts"))
import circuit_study
import design_studies as studies
import engineering_iteration as iteration
import engineering_work as work
import engineering_experience
import method_experiments


def trial(key,**inputs):
    defaults={k:v["example"] for k,v in studies.STUDIES[key]["fields"].items()}
    return studies.run(key,{**defaults,**inputs})


@pytest.mark.parametrize("query,expected",[
    ("光敏二极管输出电流接跨阻放大前端","tia-stage"),
    ("开漏比较器要带滞回","hysteresis"),
    ("二阶巴特沃斯低通电路接在传感器输出","sk-lowpass")])
def test_free_text_offers_typed_inputs_without_invented_values(query,expected):
    options=work.recommend(["architecture"],query,None)
    assert options[0]==expected
    assert studies.run(expected,{})["status"]=="needs_inputs"


@pytest.mark.parametrize("query,avoid",[
    ("交流耦合光电流检测","tia-stage"), ("窗口比较器迟滞","hysteresis"),("无须查询，非反相比较器的阈值迟滞","hysteresis"),
    ("切比雪夫二阶低通滤波","sk-lowpass"), ("不考虑光电二极管，测电阻","tia-stage"),
    ("非单位增益 Sallen-Key 低通","sk-lowpass")])
def test_unsupported_circuit_does_not_recommend_wrong_branch(query,avoid):
    assert avoid not in work.recommend(["analog","filters"],query,None)


@pytest.mark.parametrize("text,solver,lesson",[
    ("光敏电阻分压读取电压", "tia-stage", "input-capacitance-sum"),
    ("光敏三极管输出电流用集电极电阻读取", "tia-stage", "input-capacitance-sum"),
    ("同相迟滞比较器", "hysteresis", "hysteresis-loaded"),
    ("同相滞环比较器", "hysteresis", "hysteresis-loaded"),
    ("同相输入的迟滞比较器", "hysteresis", "hysteresis-loaded"),
    ("Sallen-Key 低通，要求 Q 值为 1.2", "sk-lowpass", "loaded-filter"),
    ("Sallen-Key 低通，通带要求 2 倍增益", "sk-lowpass", "loaded-filter"),
    ("非反相比较器输出需要滞回", "hysteresis", "hysteresis-loaded"),
    ("Sallen-Key 低通，通带增益 2 倍", "sk-lowpass", "loaded-filter"),
    ("巴特沃斯二阶低通，通带增益 6 dB", "sk-lowpass", "loaded-filter"),
    ("Sallen-Key 低通，要求 Q=1.2", "sk-lowpass", "loaded-filter"),
])
def test_scope_keeps_wrong_solver_and_lesson_out_of_workflow(text,solver,lesson,tmp_path):
    blocked={}
    assert solver not in work.recommend(["analog","filters"],text,None,excluded=blocked)
    assert blocked.get(solver)
    with pytest.raises(ValueError):
        work.recommend(["analog"],text,solver)
    screen=engineering_experience.collect(work.Library(tmp_path),text)
    assert lesson not in {r["id"] for r in screen.get("lessons",[])}


@pytest.mark.parametrize("text,model",[
    ("Q1 前面的 Sallen-Key 低通，通带增益 0 dB，Q=0.707", "sk-lowpass"),
    ("Sallen-Key 单位增益低通，检查 Q 值为 0.7071", "sk-lowpass"),
    ("反相比较器的同相端有外接迟滞电阻", "hysteresis"),
    ("不涉及光敏电阻，复核光电二极管的跨阻放大", "tia-stage"),
])
def test_topology_boundaries_preserve_compatible_requests(text,model):
    assert model in work.recommend(["analog"],text,None)


def test_explicit_comparison_with_mismatched_document_stays_reference_only(tmp_path,monkeypatch):
    source=work.task_sources
    item={"id":"A","page":2,"terms":["SNOA997A","比较器+迟滞"]}
    monkeypatch.setattr(source,"_load",lambda root:([item],{}))
    monkeypatch.setattr(source,"_page",lambda *args:{"id":"A","status":"page_read"})
    library=work.Library(tmp_path)
    assert not source.resolve(library,"同相迟滞比较器")
    evidence=source.resolve(library,"同相迟滞比较器，对照 SNOA997A")[0]
    assert evidence["reference_only"] and "反相比较器" in evidence["scope_conflict"]


def test_tia_recomputes_inconsistent_published_sum_and_keeps_feedback_parasitics_separate():
    work1=trial("tia-stage",stray_pf=0)
    for row in work1["candidates"]:
        d=row["details"]
        assert d["ci_pf"]==14
        expect=1.05*d["cf_pf"]+.45
        assert d["actual_cf_pf"][1]==pytest.approx(expect)
        cf=d["actual_cf_pf"][0]*1e-12
        expected=(14e-12+cf)/(2*math.pi*d["rf_kohm"]*1000*.99*cf**2)/1000
        assert expected==pytest.approx(next(x["value"] for x in row["metrics"]if x["id"]=="gbw"))


def test_tia_empty_window_and_changed_input_cannot_reuse_old_work():
    old=trial("tia-stage",gbw_khz=50)
    new=trial("tia-stage",gbw_khz=3000)
    assert old["status"]=="revisit_model_or_design" and old["windows"][1]["empty"]
    assert new["status"]=="within_model"
    assert iteration.delta(old,new)["changed_inputs"]=={"gbw_khz":[50,3000]}
    assert old["snapshot"]!=new["snapshot"]
    with pytest.raises(ValueError):trial("tia-stage",cf_min_pf=3,cf_max_pf=.5)
    with pytest.raises(ValueError):trial("tia-stage",ctol=100)


def test_comparator_thevenin_check_and_push_pull():
    for rpu in [0,100]:
        result=trial("hysteresis",pull_k=rpu)
        row=result["candidates"][0]
        deck,spec,pred=method_experiments.deck(result,row)
        assert ("Rphi" in deck)==bool(rpu)
        assert len(spec["measurements"])==(48 if rpu else 32)
        assert all(t['unit']=="V"for t in spec['measurements'].values())
        for key,field in (("hi","rising_v"),("lo","falling_v")):
            samples=[v for name,v in pred["expected"].items() if name.startswith(key)]
            assert row["details"][field]==pytest.approx([min(samples)-.005,max(samples)+.005])
    with pytest.raises(ValueError):trial("hysteresis",rise_v=1)
    assert trial("hysteresis",rtol=12)["status"]=="revisit_model_or_design"


def test_resistor_source_upper_limit_and_conservative_filter_envelope():
    result=trial("sk-lowpass",freq_tol=6)
    best=next(v for v in result["candidates"] if v["details"]["cf_nf"]==2.2 and v["details"]["cg_nf"]==1.1)
    assert best["details"]["f3_reachable_corners_hz"][1]<10600
    assert best["details"]["f3_envelope_hz"][1]>10600
    assert best["screen"]=="uncertain" and best["unresolved"]==["band_high"]
    assert trial("sk-lowpass",source_k=18)["status"]=="revisit_model_or_design"
    assert trial("sk-lowpass",gbw_mhz=.5)["status"]=="indeterminate"
    with pytest.raises(ValueError):trial("sk-lowpass",q_min=.9,q_max=1)


def test_electrical_nodes_not_ambiguous_reference_designators():
    result=trial("sk-lowpass")
    row=result["candidates"][0]
    body,_,expected=method_experiments.deck(result,row)
    assert "Cf mid out" in body and "Cg sense 0" in body
    bad={"schema":"hardware-work-v1","calculation":result}
    wrong=bad["calculation"]["candidates"][0]["details"]
    wrong["cf_nf"],wrong["cg_nf"]=wrong["cg_nf"],wrong["cf_nf"]
    with pytest.raises(iteration.Conflict):iteration.validated_work(bad)
    assert expected["unit"]=="dBV"


@pytest.mark.parametrize("model",["hysteresis","sk-lowpass","tia-stage"])
def test_native_experiment_keeps_simulation_separate_from_release(model,tmp_path):
    executable=os.environ.get("HARDWARE_TEST_NGSPICE_CLI")
    if not executable:pytest.skip("optional native ngspice CLI")
    workfile={"schema":"hardware-work-v1","calculation":trial(model)}
    result,code=circuit_study.experiment(workfile,tmp_path/"one",Path(executable),1)
    assert code==0 and result["model_agreement"]
    assert not result["physical_validation"] and not result["may_release"]
    assert result["independent_source_check"]=="not_bound"
    with pytest.raises((ValueError,KeyError)):
        engineering_experience.propose(workfile,workfile,tmp_path/"one",tmp_path/"one")
