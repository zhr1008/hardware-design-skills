"""Offline evidence selection and reference geometry. No model, private originals, or AD required."""
from pathlib import Path
import json
import math
import sys
from types import SimpleNamespace as NS

import pytest

SKILLS=Path(__file__).resolve().parents[1]/"skills"
sys.path.insert(0,str(SKILLS/"hardware/scripts"))
sys.path.insert(0,str(SKILLS/"pcb-layout-review/scripts"))
import engineering_work as work
import engineering_experience as experience
import semantic_library as sem
import task_sources
import reference_geometry as geo
import knowledge
import knowledge_use


def test_empty_optional_library_has_no_runtime_ocr_or_model(tmp_path,monkeypatch):
    def unexpected(*args,**kwargs):
        raise AssertionError("must not construct an encoder for missing data")
    monkeypatch.setattr(sem,"Encoder",unexpected)
    assert sem.search(work.Library(tmp_path),"不熟悉的噪声")["status"]=="not_installed"
    assert sem.info(tmp_path,verify=True)=={"status":"not_installed"}
    assert not list(tmp_path.iterdir())


def test_representation_excludes_hidden_paths_and_placeholder():
    text="## PDF page 16\n原资料定位 PDF page 16。[原件附件](../../../test.pdf#page=16)。\n> 这是要提取的文本，原文段含有反馈、偏置及器件输出摆幅。"
    result=sem.represent("书籍",text)
    assert "原件附件" not in result and "test.pdf" not in result and "反馈" in result
    assert not sem.represent("title","## PDF page 43\n该位置尚无可检索文字，需在资料维护阶段补充。")
    assert not sem.allowed({"access_status":"local_restricted","source_sha256":"1"})
    assert not sem.allowed({"source_status":"CONFIDENTIAL","source_sha256":"2"})


@pytest.mark.parametrize("text",["", "正向方案", "请比较两个工艺文件的文件名差别", "先不讨论主控上电，又不查模拟电源", "检查 TLV9002IDR 的输出规格",
                                "请对照 IEC 60664-1", "查找供应商物料 C9876543", "审查使用 74HC14 的输入端"])
def test_entity_and_metadata_do_not_go_to_embeddings(text):
    normalized=task_sources._query_text(text,())
    assert not sem.automatic_allowed(normalized,standards=task_sources._standard_requests(normalized))


@pytest.mark.parametrize("text,direct", [
    ("3.3 V 指示 LED 限流电阻微调", True),
    ("GPIO 低速驱动 LED，电阻从 1 kΩ 改 680 Ω", True),
    ("低速按键的普通上拉改为 10 kΩ", True),
    ("简单分压电阻微调，重新计算输出", True),
    ("按已定接线重新画一张图", True),
    ("请查一下这个电阻的库存和价格", True),
    ("大功率 LED 指示灯热瓶颈，限流电阻改成 10 Ω", False),
    ("普通下拉电阻改变会不会影响上电复位", False),
    ("隔离光耦上的 LED 指示灯电阻微调", False),
    ("简单分压改值是否影响采样瞬态", False),
    ("正式 ECO 的指示灯限流电阻改成 680 Ω", False),
    ("低速 GPIO 驱动状态 LED，限流电阻过热损坏", False),
])
def test_direct_request_only_suppresses_optional_auto_lookup(tmp_path,monkeypatch,text,direct):
    root=tmp_path/sem.STORE
    root.mkdir(parents=True)
    (root/"ready.json").write_text("{}",encoding="utf-8")
    monkeypatch.delenv("HARDWARE_SEMANTIC",raising=False)
    monkeypatch.setattr(task_sources,"_load",lambda folder:([{"id":"BK","terms":["不重合"],"topic":"analog"}],{}))
    invoked=[]
    def observe(*args):
        invoked.append(True)
        return []
    monkeypatch.setattr(sem,"guide_candidates",observe)
    assert not task_sources.resolve(work.Library(tmp_path),text)
    assert len(invoked)==int(not direct)


def test_exact_guide_preempts_inference_and_bad_optional_engine_is_bounded(tmp_path,monkeypatch):
    folder=tmp_path/sem.STORE
    folder.mkdir(parents=True)
    (folder/"ready.json").write_text("{}",encoding="utf-8")
    row={"id":"A","terms":["边界过渡"],"topic":"analog","page":1,"question":"检查"}
    material=work.Library(tmp_path)
    monkeypatch.setattr(task_sources,"_load",lambda root:([row],{}))
    monkeypatch.setattr(task_sources,"_page",lambda mat,item:{"id":item["id"],"status":"page_read"})
    def never(*args):
        raise AssertionError("unexpected vector query")
    monkeypatch.setattr(sem,"guide_candidates",never)
    assert task_sources.resolve(material,"检查边界过渡的先后顺序")[0]["id"]=="A"
    monkeypatch.setenv("HARDWARE_SEMANTIC","off")
    assert not task_sources.resolve(material,"检查未知的耦合干扰问题")
    monkeypatch.delenv("HARDWARE_SEMANTIC")
    def fail(*a):
        raise ImportError("optional dependency")
    monkeypatch.setattr(sem,"guide_candidates",fail)
    assert not task_sources.resolve(material,"检查未知的耦合干扰问题")
    assert material.semantic_status["status"]=="unavailable"
    assert not list(folder.glob("*.i8"))


def test_changed_manifest_matrix_and_model_rejected(tmp_path):
    folder=tmp_path/sem.STORE
    folder.mkdir(parents=True)
    manifest=folder.parent/"manifest.json"
    manifest.write_text("{}",encoding="utf8")
    matrix=b"a"*sem.DIM
    location=b'[0,"terms"]\n'
    part={"rows":1,"matrix":sem.digest(matrix),"mapping":sem.digest(location)}
    (folder/"sections.i8").write_bytes(matrix)
    (folder/"sections.jsonl").write_bytes(location)
    meta={"model":sem.MODEL,"format":sem.FORMAT,"dim":sem.DIM,"parts":{"sections":part},
          "manifest":sem.digest(manifest.read_bytes())}
    (folder/"ready.json").write_text(json.dumps(meta),encoding="utf8")
    assert sem.info(tmp_path)["status"]=="catalogued"
    assert sem.files(folder,"sections",part)==(matrix,location)
    with pytest.raises(ValueError):
        sem.info(tmp_path,verify=True)
    (folder/"sections.i8").write_bytes(b"b"*sem.DIM)
    with pytest.raises(ValueError,match="摘要"):
        sem.files(folder,"sections",part)
    manifest.write_text('{"documents":[]}',encoding="utf8")
    with pytest.raises(ValueError,match="书目变化"):
        sem.info(tmp_path)


def test_semantic_source_is_a_hint_and_never_exact_identity(monkeypatch,tmp_path):
    data={"id":"BK","source_sha256":"1"*64}
    base={"id":"BK","page":1,"question":"参考","edition":"一版"}
    docs={"BK":data}
    assert sem.guide_allowed(base,docs,"阅读")
    for x in [{"edition":"GB/T 17200"}, {"manufacturer":"A"}, {"visual":True},
              {"part_numbers":{"S1":1}}, {"ambiguity":"other"}, {"source_kind":"method_note"}]:
        assert not sem.guide_allowed({**base,**x},docs,"阅读")
    monkeypatch.setattr(sem,"ranked",lambda *a:[(.89,["BK",1,"0"*64])])
    class Fake:
        documents=docs
        pages={("BK","1"):{"text":"changed","pdf_page":1}}
        def read(self,*a):
            return {"status":"page_read","id":"BK"}
    result=sem._passages(Fake(),"词",1,.55,tmp_path,{},None)
    assert result["status"]=="verification_gap" and not result["results"]


def test_transfer_records_are_conditional_and_preserve_unknown(tmp_path):
    m=work.Library(tmp_path)
    assert not experience.collect(m,"仅修改指示灯电阻")
    assert not experience.collect(m,"不查隔离 RS-485，也不分析差分等长")
    output=experience.collect(m,"隔离 RS-485 布局，查去耦和地")
    assert output["examples"][0]["project"]=="TIDA-00308"
    assert output["examples"][0]["state"]=="not_installed"
    assert not output["examples"][0].get("pad_centres_mm")
    assert "return-arm" in {r["id"] for r in output["lessons"]}
    assert all(v["status"]=="not_installed" for v in experience.collect(m,"",model="hysteresis")["book_pages"])
    bare=experience.audit(m,True)
    assert not bare["issues"] and "project:TIDA-00308" in bare["not_installed"]


def test_incomplete_local_catalogue_reports_absent_entries_separately_from_damaged(tmp_path,monkeypatch):
    m=work.Library(tmp_path)
    monkeypatch.setattr(task_sources,"_load",lambda base:([{"terms":["SBOA220B"]}],{"TIDA-00308":{}}))
    info=experience.audit(m,True)
    assert "project:PMP41015" in info["not_installed"]
    assert "guide:SNOA997A" in info["not_installed"] and "guide:SBOA220B" not in info["not_installed"]
    assert "TIDA-00308 样板回执不匹配或缺失" in info["issues"]
    assert not info["rechecked"]


def test_arc_sweep_layer_and_nonroute_filter():
    base=dict(net_index=0,layer=1,is_polygon_outline=False,polygon_index=65535,component_index=None)
    line=NS(**base,start_x_mils=0,start_y_mils=0,end_x_mils=3,end_y_mils=4)
    pad=NS(component_index=0,net_index=0,designator="1",x_mils=0,y_mils=0)
    board=NS(nets=[NS(name="N")],components=[NS(designator="J")],
             pads=[pad,NS(**{**vars(pad),"designator":"2","x_mils":100})],
             tracks=[line,NS(**{**vars(line),"polygon_index":0}),NS(**{**vars(line),"layer":33})],
             arcs=[NS(**base,start_angle=330,end_angle=60,radius_mils=2)],vias=[NS(net_index=0)])
    result=geo.inventory(board,["N"],[("J.1","J.2")])
    net=result["nets"]["N"]
    assert net["arc_count"]==1 and net["straight_count"]==1 and net["vias"]==1
    assert net["sum_mil"]==pytest.approx(5+math.pi,abs=1e-6)
    assert net["excluded_primitives"]==2 and result["pad_distances"][0]["centres_mm"]==2.54
    board.tracks=[];board.arcs=[]
    assert geo.inventory(board,["N"])["nets"]["N"]["sum_mil"] is None
    with pytest.raises(ValueError):geo.inventory(board,["OTHER"])
    with pytest.raises(ValueError):geo.inventory(board,[],[("J.1","J.3")])
    with pytest.raises(ValueError):geo.arc_length_mil(2,0,0)


def test_return_arm_is_separate_budget_and_never_overwrites_original():
    import design_realization
    original=[{"pins":["U1.4","C1.2"],"max_mm":9}]
    graph={"board":{"layers":4,"near":original,"placement_budget":{"bypass_mm":2.1,"bypass_return_mm":1.8}},
           "parts":{"U1":{"kind":"IC","block":"B","pins":{"3":"V","4":"G","5":"OUT"},
                    "models":[{"type":"opamp","order":["1","2","3","4","5"]}]},
                    "C1":{"block":"B","purpose":"电源去耦","kind":"C","pins":{"1":"V","2":"G"}}}}
    entries=knowledge_use.constrain(graph)
    assert {tuple(e["pins"]):e["max_mm"] for e in entries}=={("U1.3","C1.1"):2.1,("U1.4","C1.2"):1.8}
    assert original[0]["max_mm"]==9
    graph["parts"]["C1"]["pins"]["2"]="OTHER_G"
    assert not knowledge_use.board_neighbours(graph)


def test_semantic_object_before_symptom_and_verified_anchors(tmp_path,monkeypatch):
    assert "跨阻放大" in sem.query_clues("光敏器件输出振荡")
    assert "同名" not in sem.query_clues("查看文件")
    assert "振荡" in sem.query_clues("放大器不稳定，出现自激")
    mat=work.Library(tmp_path)
    mat.documents={"LIGHT":{"source_sha256":"a"*64}}
    monkeypatch.setattr(task_sources,"_load",lambda root:([{"terms":["SBOA220B"],"id":"LIGHT","page":2}],{}))
    monkeypatch.setattr(task_sources,"_page",lambda m,row:{"id":row["id"],"position":row["page"],"question":"x","status":"page_read"})
    rows,_=task_sources._load(tmp_path)
    rows[0]["question"]="重算实际输入电容"
    monkeypatch.setattr(task_sources,"_load",lambda root:(rows,{}))
    result=sem.anchors(mat,"光敏器件把电流送进放大器，输出振荡",2)
    assert result[0]["retrieval"]=="verified_guide" and result[0]["reference_only"]
    assert result[0]["id"]=="LIGHT"
    assert not sem.anchors(mat,"分析雪崩光电二极管的偏压",2)
    assert not sem.anchors(mat,"不考虑光电流，调整图框",2)
    monkeypatch.setattr(task_sources,"_page",lambda m,row:{"status":"index_page_mismatch"})
    assert not sem.anchors(mat,"光敏器件输入电流",2)


def test_question_search_refuses_external_or_controlled_identity(tmp_path):
    from workbench_server import question_hits
    server=NS(root=tmp_path,attachments={})
    for query in ["TLV9002IDR 引脚状态","GB/T 27930.2-2024","74HC14 手册"]:
        with pytest.raises(ValueError,match="找原文"):
            question_hits(server,query)
    assert server.attachments=={}


def test_rephrased_physical_mechanism_reopens_eligible_original_before_vector_search(tmp_path,monkeypatch):
    material=work.Library(tmp_path)
    material.documents={"D":{"source_sha256":"b"*64}}
    example={"id":"D","question":"对照转速","terms":["泵速+滞后"],"page":9}
    data=[{**example,"page":1,"visual":True},{**example,"page":2,"manufacturer":"TI"},
          {**example,"page":3,"edition":"GB/T 21300"}, example]
    monkeypatch.setattr(task_sources,"_load",lambda root:(data,{}))
    monkeypatch.setattr(sem,"info",lambda root:{"parts":{"sections":{}}})
    monkeypatch.setattr(task_sources,"_page",lambda m,r:{"id":r["id"],"position":r["page"],"status":"page_read"})
    def never(*args):
        raise AssertionError("No vector pass needed for a requested single verified page")
    monkeypatch.setattr(sem,"Encoder",never)
    result=sem.search(material,"检查泵速变化滞后",limit=1)
    assert len(result["results"])==1
    assert result["results"][0]["position"]==9 and result["results"][0]["reference_only"]
    assert not sem.anchors(material,"不查泵速滞后，阅读输出方程",2)
    monkeypatch.setattr(task_sources,"_page",lambda m,r:{"status":"edition_mismatch"})
    assert not sem.anchors(material,"检查泵速变化滞后",2)


def test_direct_cli_filters_identity_and_negative_scope_before_inference(tmp_path,monkeypatch):
    mat=work.Library(tmp_path)
    monkeypatch.setattr(sem,"info",lambda folder:{"parts":{"sections":{}}})
    monkeypatch.setattr(task_sources,"_load",lambda folder:([{"manufacturer":"TI"}],{}))
    def unexpected(*args):
        raise AssertionError("an exact identity is not a semantic query")
    monkeypatch.setattr(sem,"Encoder",unexpected)
    for query in ("74HC14 的规格", "指定德州仪器的具体产品", "不考虑隔离，也不讨论电源",
                  "核实 GB/T 27930.2-2024", "LM358DR 订购代码"):
        assert sem.search(mat,query)["status"]=="exact_required"


def test_an_unindexed_guide_can_suggest_a_textbook_but_not_close_a_check(tmp_path,monkeypatch):
    mat=work.Library(tmp_path)
    monkeypatch.setattr(sem,"info",lambda folder:{"parts":{"sections":{},"guides":{}}})
    monkeypatch.setattr(sem,"ranked",lambda *args:[])
    monkeypatch.setattr(sem,"Encoder",lambda folder:NS(query=lambda text:object()))
    def textbook(*args,**kwargs):
        assert kwargs=={"books_only":True}
        return {"results":[{"id":"BOOK","reference_only":True}],"rejected":0}
    monkeypatch.setattr(sem,"_passages",textbook)
    assert not sem.guide_candidates(mat,"变压器次级读值和预计不符",[],3)
    assert mat.semantic_status["supplementary"][0]["reference_only"] is True
    assert mat.semantic_status["count"]==0


def test_invalid_concept_snapshot_rejected(tmp_path):
    import array
    data=array.array("Q",[0,1])
    (tmp_path/"concepts.u64").write_bytes(data.tobytes())
    meta={"concepts":{"bytes":sem.digest(data.tobytes()),"vocab":sem.digest(sem.CONCEPTS.read_bytes())},
          "parts":{"sections":{"rows":2}}}
    assert sem.concept_words(tmp_path,meta)==data.tobytes()
    meta["concepts"]["vocab"]="a"*64
    with pytest.raises(ValueError):sem.concept_words(tmp_path,meta)


@pytest.mark.parametrize("text,expected", [
    ("核对 PSE PHY 和以太网磁件", {"PSE"}),
    ("审核 PD 以太网 PHY 和磁件布局", {"PD"}),
    ("核对 PoE 供电端及受电端的差分布线", {"PD","PSE"}),
    ("以太网 PHY 到磁件的差分布线", {"PD","PSE"}),
    ("PoE 受电端 PHY 布局", {"PD"}),
    ("只核 TIDA-010046-PSE 网口差分", {"PSE"}),
    ("核对 USB PD 电源适配器", set()),
])
def test_two_ethernet_boards_cannot_inherit_each_others_roles(tmp_path,text,expected):
    wanted={"TIDA-010046-"+k for k in expected}
    material=work.Library(tmp_path)
    sample=experience.collect(material,text)
    layouts={row["project"] for row in sample.get("examples",[]) if "010046" in row["project"]}
    assert layouts==wanted
    text=task_sources._query_text(text,())
    for role in ("PD","PSE"):
        project="TIDA-010046-"+role
        row={"project":project,"id":"A","terms":["PHY+磁件"]}
        assert bool(task_sources._priority(row,text)[0])==(role in expected)
        if len(wanted)==1:
            assert sem.guide_allowed(row,{"A":{"source_sha256":"s"}},text)==(role in expected)


@pytest.mark.parametrize("layers,return_limit",[(4,None),(6,None),(4,2.5),(6,2.5)])
def test_prototype_assumptions_and_an_explicit_return_arm_are_separate(layers,return_limit):
    board={"layers":layers}
    if return_limit is not None:
        board["placement_budget"]={"bypass_return_mm":return_limit}
    graph={"board":board,"parts":{
        "U1":{"kind":"IC","block":"XY","pins":{"3":"V","4":"G","5":"OUT"},
              "models":[{"type":"opamp","order":["1","2","3","4","5"]}]},
        "C1":{"kind":"C","block":"XY","purpose":"电源去耦","pins":{"1":"V","2":"G"}},
        "R1":{"kind":"R","block":"XY","purpose":"输出隔离","pins":{"1":"OUT","2":"Y"}}}}
    rows=knowledge_use.constrain(graph)
    actual={tuple(x["pins"]):(x["max_mm"],x["basis"]) for x in rows}
    expected={("U1.3","C1.1"):(6.0,"prototype_assumption"),("U1.5","R1.1"):(6.0,"prototype_assumption")}
    if return_limit is not None:
        expected["U1.4","C1.2"]=(return_limit,"declared")
    assert actual==expected


def test_native_project_revisions_are_distinct_from_document_editions(tmp_path):
    path=tmp_path/"参考工程.PrjPcb"
    first="[Parameter2]\nName=PCB_Rev\nValue=E2\n[Parameter4]\nName=SCH_Rev\nValue=A\n"
    path.write_text(first+"[Document1]\nName=PCB_Rev\nValue=F1\n",encoding="utf-8-sig")
    fingerprint=sem.digest(path.read_bytes())
    assert task_sources._project_revision(path,fingerprint)=={"pcb_rev":"E2","sch_rev":"A"}
    path.write_text(first+"[Parameter5]\nName=PCB_Rev\nValue=F1\n",encoding="utf8")
    with pytest.raises(ValueError,match="指纹"):
        task_sources._project_revision(path,fingerprint)
    assert task_sources._project_revision(path,sem.digest(path.read_bytes()))=={"sch_rev":"A"}
    path.write_text("[Parameter7]\nName=PCB_Rev\nValue==dynamic\n",encoding="utf8")
    assert not task_sources._project_revision(path,sem.digest(path.read_bytes()))


def test_geometry_proof_from_other_board_cannot_be_reused(tmp_path,monkeypatch):
    data=experience.catalog()["layouts"]["PMP22800"]
    root=work.Library(tmp_path)
    rows=[{"project":"PMP22800","id":data["document"],"page":data["page"],"edition":data["edition"]}]
    package={"PMP22800":{"archive_sha256":data["archive_sha256"],"documents":{"one.PcbDoc":"f"*64}}}
    result=experience.example(root,"PMP22800",data,rows,package)
    assert result["state"]=="source_conflict" and "net_sums_mil" not in result
    package["PMP22800"]["documents"]["one.PcbDoc"]=data["board_sha256"]
    monkeypatch.setattr(task_sources,"_verify_files",lambda *a:{"status":"members_verified"})
    monkeypatch.setattr(task_sources,"_page",lambda *a:{"status":"page_read"})
    assert experience.example(root,"PMP22800",data,rows,package)["state"]=="measurement_missing"
    (tmp_path/experience.OBSERVATIONS).mkdir(parents=True)
    (tmp_path/experience.OBSERVATIONS/"PMP22800.json").write_text('{"status":"saved_geometry_only"}')
    assert experience.example(root,"PMP22800",data,rows,package)["state"]=="source_conflict"
