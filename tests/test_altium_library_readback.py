"""Exercise offline Altium library readback without shipping native library files."""

import json
from hashlib import sha256
from pathlib import Path
import runpy
import subprocess
import sys

import pytest


CHECKER = (Path(__file__).resolve().parents[1] / "skills" / "altium-library"
           / "scripts" / "check_pin_pad_links.py")
UPDATE_CHECKER = CHECKER.with_name("check_library_update.py")
CANDIDATE_CHECKER = CHECKER.with_name("verify_candidate.py")


def run(*args):
    return subprocess.run(
        [sys.executable, "-X", "utf8", "-B", str(CHECKER), *map(str, args)],
        capture_output=True, encoding="utf-8", timeout=20, check=False,
    )


def test_help_runs_without_loading_altium_backend():
    result = run("--help")
    assert result.returncode == 0, result.stderr
    assert "--require-step" in result.stdout and "--step-dir" in result.stdout


def test_saved_pairs_distinguish_association_pin_and_step_evidence(tmp_path):
    altium = pytest.importorskip("altium_monkey", reason="optional Altium saved-library backend")
    sch_path = tmp_path / "fixture.SchLib"
    pcb_path = tmp_path / "fixture.PcbLib"
    step_path = tmp_path / "fixture.step"
    # Minimal exchange framing for a byte-level test. It contains no geometry.
    payload = b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n"
    sch = altium.AltiumSchLib()
    symbol = sch.add_symbol("CONN")
    symbol.add_pin(altium.AltiumSchPin(designator="1", name="1"))
    symbol.add_pin(altium.AltiumSchPin(designator="2", name="2", y=100))
    symbol.add_footprint("CONN", library_name=pcb_path.name)
    sch.save(sch_path)
    pcb = altium.AltiumPcbLib()
    footprint = pcb.add_footprint("CONN")
    for index, number in enumerate(("1", "3")):
        footprint.add_pad(designator=number, position_mils=(index * 100, 0),
                          width_mils=65, height_mils=65)
    pcb.save(pcb_path)
    failed = run(sch_path, pcb_path)
    assert failed.returncode == 1 and "pin/pad mismatch" in failed.stdout

    footprint.pads[1].designator = "2"
    pcb.save(pcb_path)
    matched = run(sch_path, pcb_path, "--symbol", "conn")
    assert matched.returncode == 0 and "2 pins verified" in matched.stdout
    other_library = tmp_path / "other.PcbLib"
    other_library.write_bytes(pcb_path.read_bytes())
    wrong_library = run(sch_path, other_library)
    assert wrong_library.returncode == 1 and "linked library differs" in wrong_library.stdout
    missing_step = run(sch_path, pcb_path, "--require-step")
    assert missing_step.returncode == 1 and "no embedded STEP" in missing_step.stdout

    model = pcb.add_embedded_model(name=step_path.name, model_data=payload)
    footprint.add_component_body(outline_points_mils=[(-20, -20), (120, -20), (120, 20), (-20, 20)],
                                 overall_height_mils=20, model=model)
    pcb.save(pcb_path)
    step_path.write_bytes(payload)
    with_step = run(sch_path, pcb_path, "--step-dir", tmp_path)
    assert with_step.returncode == 0 and "2 pins verified" in with_step.stdout, with_step.stderr + with_step.stdout
    uncolored = run(sch_path, pcb_path, "--min-step-rgb-colors", 2)
    assert uncolored.returncode == 1 and "found 0" in uncolored.stdout
    step_path.write_bytes(payload.replace(b"DATA;", b"DATA; /* changed */"))
    altered = run(sch_path, pcb_path, "--step-dir", tmp_path)
    assert altered.returncode == 1 and "embedded bytes differ" in altered.stdout

    missing_symbol = run(sch_path, pcb_path, "--symbol", "absent")
    assert missing_symbol.returncode == 1 and "symbol not found" in missing_symbol.stdout
    missing_input = run(tmp_path / "absent.SchLib", pcb_path)
    assert missing_input.returncode == 2 and "cannot read library evidence" in missing_input.stderr


def step_appearance_sample():
    """Presentation/topology records only. This fixture does not validate B-rep dimensions."""
    records = [
        "#1=SHAPE_DEFINITION_REPRESENTATION(#2,#3);",
        "#3=ADVANCED_BREP_SHAPE_REPRESENTATION('',(#4),#90);",
        "#4=MANIFOLD_SOLID_BREP('',#5);",
        "#5=CLOSED_SHELL('',(#6,#7,#8));",
        "#6=ADVANCED_FACE('',(#91),#92,.T.);",
        "#7=ADVANCED_FACE('',(#93),#94,.T.);",
        "#8=ADVANCED_FACE('',(#95),#96,.T.);",
        "#9=MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION('',(#10,#20,#30),#90);",
    ]
    for start, face, color in (
        (10, 6, "COLOUR_RGB('',.2,.2,.2)"),
        (20, 7, "COLOUR_RGB('',8.E-1,.8,.8)"),
        (30, 8, "DRAUGHTING_PRE_DEFINED_COLOUR('black')"),
    ):
        records.extend([
            f"#{start}=STYLED_ITEM('',(#{start+1}),#{face});",
            f"#{start+1}=PRESENTATION_STYLE_ASSIGNMENT((#{start+2}));",
            f"#{start+2}=SURFACE_STYLE_USAGE(.BOTH.,#{start+3});",
            f"#{start+3}=SURFACE_SIDE_STYLE('',(#{start+4}));",
            f"#{start+4}=SURFACE_STYLE_FILL_AREA(#{start+5});",
            f"#{start+5}=FILL_AREA_STYLE('',(#{start+6}));",
            f"#{start+6}=FILL_AREA_STYLE_COLOUR('',#{start+7});",
            f"#{start+7}={color};",
        ])
    return ("ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\n" + "\n".join(records)
            + "\nENDSEC;\nEND-ISO-10303-21;\n").encode("ascii")


def test_explicit_pin_map_requires_independent_full_scope_and_actual_saved_owner(tmp_path):
    altium = pytest.importorskip("altium_monkey")
    from altium_monkey.altium_record_sch__implementation import AltiumSchMapDefiner

    sch_path = tmp_path / "terminal.SchLib"
    pcb_path = tmp_path / "terminal.PcbLib"
    plan = tmp_path / "独立针表.json"
    pcb = altium.AltiumPcbLib()
    footprint = pcb.add_footprint("CONTACT")
    for index in (1, 2):
        footprint.add_pad(designator=str(index), position_mils=(index * 100, 0),
                          width_mils=65, height_mils=65)
    pcb.save(pcb_path)
    sch = altium.AltiumSchLib()
    part = sch.add_symbol("CONTACT")
    part.add_pin(altium.AltiumSchPin(designator="1", name="A"))
    part.add_footprint("CONTACT", library_name=pcb_path.name)
    mapping = AltiumSchMapDefiner()
    mapping.designator_interface = "1"
    mapping.implementation_designators = ["1", "2"]
    mapping.owner_index = 4
    part.add_object(mapping)
    sch.save(sch_path)
    # Some writer versions default a newly appended map to the implementation
    # itself (#3). Set only this fixture's fixed-length reference to list #4.
    import olefile
    def owner(index, record=47):
        with olefile.OleFileIO(sch_path, write_mode=True) as saved:
            stream = ["CONTACT", "Data"]
            raw = saved.openstream(stream).read()
            marker = f"RECORD={record}|".encode("ascii")
            owner_field = b"OwnerIndex="
            record_start = raw.index(marker)
            start = raw.index(owner_field, record_start, raw.index(b"\x00", record_start)) + len(owner_field)
            assert raw[start:start+1].isdigit() and raw[start+1:start+2] in (b"|", b"\x00")
            saved.write_stream(stream, raw[:start] + str(index).encode("ascii") + raw[start+1:])
    owner(4)
    plan.write_text(json.dumps({"CONTACT": {"footprint": "CONTACT", "pins": {"1": ["2", "1"]}}}),
                    encoding="utf-8")
    digest = sha256(plan.read_bytes()).hexdigest()
    assert run(sch_path, pcb_path).returncode == 1
    args = (sch_path, pcb_path, "--pin-map", plan)
    ok = run(*args, "--pin-map-sha256", digest)
    assert ok.returncode == 0 and "2 numbered pads" in ok.stdout, (ok.stdout, ok.stderr)
    router = CHECKER.parents[2] / "hardware/scripts/hardware_tool.py"
    live = subprocess.run([sys.executable, "-B", "-X", "utf8", str(router), "library-link-check",
                           str(sch_path), "--pcblib", str(pcb_path), "--pin-map", str(plan)],
                          capture_output=True, encoding="utf8")
    assert live.returncode == 0, live.stdout + live.stderr
    owner(3)
    assert "different or missing implementation" in run(*args).stdout
    owner(4)
    owner(9, record=45)
    assert "not owned by this symbol" in run(*args).stdout
    owner(2, record=45)
    plan.write_text('{"CONTACT":{"footprint":"CONTACT","pins":{"1":["1","1"]}}}', encoding="utf8")
    assert run(*args, "--pin-map-sha256", digest).returncode == 2
    assert run(*args).returncode == 1
    plan.write_text('{"CONTACT":{"footprint":"CONTACT","pins":{"1":["1"],"1":["2"]}}}', encoding="utf8")
    assert run(*args).returncode == 2


def test_board_appearance_requires_matching_saved_geometry_and_view_evidence(tmp_path):
    altium = pytest.importorskip("altium_monkey")
    router = CHECKER.parents[2] / "hardware/scripts/hardware_tool.py"
    source = tmp_path / "保存版.PcbDoc"
    part = tmp_path / "J1.step"
    part.write_bytes(step_appearance_sample())
    doc = altium.AltiumPcbDoc()
    doc.add_component(designator="J1", footprint="DEMO", position_mils=(100, 100))
    model = doc.add_embedded_model(name=part.name, model_data=part.read_bytes())
    body = doc.add_component_body(model=model, overall_height_mils=60,
                                  outline_points_mils=[(10, 10), (40, 10), (40, 40), (10, 40)])
    body.component_index = 0
    body.body_override_color = False
    doc.save(source)
    receipt = tmp_path / "验收.json"
    evidence = tmp_path / "原生验收夹具.txt"
    evidence.write_text("合成测试，验证回执绑定", encoding="utf-8")
    board_sha = sha256(source.read_bytes()).hexdigest()
    record = {"PCB SHA256": board_sha,
              "原生视口": {"状态": "未验"},
              "位号": {"J1": {"提取文件": part.name, "SHA256": sha256(part.read_bytes()).hexdigest(),
                               "模型引用": model.id, "关闭覆盖色": True, "提取自PCB SHA256": board_sha}}}

    def check(code, *options):
        receipt.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        result = subprocess.run([sys.executable, "-B", "-X", "utf8", str(router), "board-step-check",
                                 str(source), "--target", "J1=2", *map(str, options)],
                                capture_output=True, encoding="utf-8")
        assert result.returncode == code, result.stdout + result.stderr
        return json.loads(result.stdout or result.stderr)

    inventory = check(0, "--inventory")
    assert inventory["外观放行"] == "未验"
    assert inventory["位号"]["J1"]["表面着色"] == "分色"
    assert len(inventory["位号"]["J1"]["表面RGB"]) == 3
    assert inventory["位号"]["J1"]["未确认面色的面定义"] == 0
    def board_check(*options):
        return subprocess.run([sys.executable, "-B", "-X", "utf8", str(router), "board-step-check",
                               str(source), *options], capture_output=True, encoding="utf8")
    all_placed = board_check("--inventory", "--all-placed", "--summary")
    assert all_placed.returncode == 0, all_placed.stdout + all_placed.stderr
    assert json.loads(all_placed.stdout)["目标数"] == 1 and "位号" not in json.loads(all_placed.stdout)
    assert board_check("--receipt", str(receipt), "--all-placed").returncode == 2
    assert board_check("--inventory", "--all-placed", "--source-step", str(part)).returncode == 2
    assert check(0, "--inventory", "--source-step", part)["原件对照"]["载荷相同"] is True
    assert check(1, "--receipt", receipt)["原生视口"]["状态"] == "未验"
    record["原生视口"] = {"状态": "通过", "产物SHA256": board_sha, "证据": evidence.name,
                          "证据SHA256": sha256(evidence.read_bytes()).hexdigest()}
    assert check(0, "--receipt", receipt)["通过"]
    record["位号"]["J1"]["模型引用"] = "other"
    assert "实际模型引用" in check(2, "--receipt", receipt)["错误"]
    record["位号"]["J1"]["模型引用"] = model.id
    part.write_bytes(part.read_bytes().replace(b".2,.2,.2", b".7,.7,.7"))
    assert check(0, "--inventory", "--source-step", part)["原件对照"]["载荷相同"] is False
    record["位号"]["J1"]["SHA256"] = sha256(part.read_bytes()).hexdigest()
    assert "实际 PCB 嵌件" in check(2, "--receipt", receipt)["错误"]
    source.write_bytes(b"not a board")
    assert "PCB" in check(2, "--inventory")["错误"]


def test_color_declarations_and_dangling_styles_do_not_close_appearance():
    count = runpy.run_path(str(CHECKER))["step_color_count"]
    # Previously passed the colour gate even though both style and geometry references were missing.
    dangling = b"""ISO-10303-21;
DATA;
#1=COLOUR_RGB('',.2,.2,.2);
#2=COLOUR_RGB('',.8,.8,.8);
#4=STYLED_ITEM('',(#10),#11);
#5=DRAUGHTING_PRE_DEFINED_COLOUR('black');
ENDSEC;
END-ISO-10303-21;
"""
    assert count(dangling, True) == 0
    valid = step_appearance_sample()
    assert count(valid, True) == 3
    for before, after in (
        (b"#10,#20,#30", b"#10,#20"),
        (b"(#6,#7,#8)", b"(#6,#7)"),
        (b"(#31),#8", b"(#9999),#8"),
        (b"FILL_AREA_STYLE_COLOUR('',#37)", b"FILL_AREA_STYLE_COLOUR('',#999)"),
        (b"STYLE_COLOUR('',#37)", b"STYLE_COLOUR('misleading #37',#999)"),
        (b"STYLE_COLOUR('',#37)", b"STYLE_COLOUR('',/* #37 */#999)"),
    ):
        assert before in valid
        assert count(valid.replace(before, after), True) == 2


def test_split_product_and_brep_require_forward_link_from_actual_product():
    count = runpy.run_path(str(CHECKER))["step_color_count"]
    sample = step_appearance_sample().replace(
        b"#1=SHAPE_DEFINITION_REPRESENTATION(#2,#3);",
        b"#1=SHAPE_DEFINITION_REPRESENTATION(#2,#50);"
        b"#50=SHAPE_REPRESENTATION('',(#51),#90);"
        b"#52 = SHAPE_REPRESENTATION_RELATIONSHIP ( 'SRR' , 'NONE' , #50, #3 ) ;")
    assert count(sample, True) == 3
    for wrong in (b"#99, #3", b"#3, #50", b"#50, #4", b"#50, #99", b"'#50', #3"):
        assert count(sample.replace(b"#50, #3", wrong), True) == 0


def test_duplicate_library_model_id_requires_same_payload_in_both_orders():
    from types import SimpleNamespace
    api = runpy.run_path(str(CHECKER))
    rows = [SimpleNamespace(id=name, index=i, model_format="step", is_embedded=True,
                            payload_available=True, name="part.step") for i, name in enumerate(("ID", "id"))]
    payload = [step_appearance_sample(), b"ISO-10303-21;END-ISO-10303-21;"]
    doc = SimpleNamespace(embedded_model_summaries=lambda: rows,
                          get_embedded_model_payload=lambda n: payload[n])
    part = SimpleNamespace(component_bodies=[SimpleNamespace(model_id="ID", model_is_embedded=True,
                                                            body_override_color=False)])
    def problems():
        result = []
        api["check_step"](doc, part, api["model_groups"](doc), None, result, min_colors=2)
        return result
    for _ in range(2):
        assert "不同嵌件" in str(problems())
        rows.reverse()
    payload[1] = payload[0]
    assert problems() == []


def test_solid_and_shell_on_same_faces_cannot_prove_two_colours():
    scan = runpy.run_path(str(CHECKER))["step_surface_appearance"]
    sample = step_appearance_sample().replace(b"(#11),#6", b"(#11),#4")
    sample = sample.replace(b"(#21),#7", b"(#21),#5").replace(b"#10,#20,#30", b"#10,#20")
    with pytest.raises(ValueError, match="ambiguous STEP"):
        scan(sample)


def test_missing_surface_assignment_survives_two_colour_threshold():
    scan = runpy.run_path(str(CHECKER))["step_surface_appearance"]
    original = step_appearance_sample()
    assert scan(original)[1] == (3, 0)
    colors, coverage = scan(original.replace(b"(#10,#20,#30)", b"(#10,#20)"))
    assert len(colors) == 2 and coverage == (3, 1)
    assert scan(b"ISO-10303-21;DATA;ENDSEC;END-ISO-10303-21;") == (set(), None)


def test_ordinary_face_styles_hide_base_only_when_every_face_is_styled():
    palette = runpy.run_path(str(CHECKER))["step_surface_palette"]
    sample = step_appearance_sample().replace(b"(#11),#6", b"(#11),#4")
    assert len(palette(sample)) == 3
    covered = sample.replace(b"(#6,#7,#8)", b"(#7,#8)")
    assert palette(covered) == {(0.8, 0.8, 0.8), (0, 0, 0)}
    assert palette(covered, False) == {(0.8, 0.8, 0.8)}
    white = covered.replace(b"8.E-1,.8,.8", b"1.,1.,1.").replace(b"'black'", b"'white'")
    assert palette(white) == {(1, 1, 1)}
    assert palette(white.replace(b"(#10,#20,#30)", b"()")) == set()


def test_face_overrides_count_only_visible_parent_colour_and_real_children():
    count = runpy.run_path(str(CHECKER))["step_color_count"]
    sample = step_appearance_sample().replace(b"(#11),#6", b"(#11),#4")
    sample = sample.replace(b"STYLED_ITEM('',(#21),#7)", b"OVER_RIDING_STYLED_ITEM('',(#21),#7,#10)")
    sample = sample.replace(b"STYLED_ITEM('',(#31),#8)", b"OVER_RIDING_STYLED_ITEM('',(#31),#8,#10)")
    assert count(sample, True) == 3
    assert count(sample.replace(b"(#6,#7,#8)", b"(#7,#8)"), True) == 2
    with pytest.raises(ValueError, match="unresolved STEP override"):
        count(sample.replace(b"(#6,#7,#8)", b"(#6,#7)"), True)
    with pytest.raises(ValueError, match="no matching base shape"):
        count(sample.replace(b"(#11),#4", b"(#11),#6"), True)


def test_standalone_step_checks_source_and_derived_file_separately(tmp_path):
    source, derived = tmp_path / "原件.step", tmp_path / "调姿后.step"
    payload = step_appearance_sample()
    source.write_bytes(payload)
    derived.write_bytes(payload.replace(b"(#10,#20,#30)", b"(#10)"))
    result = run("--inspect-step", source, "--inspect-step", derived, "--min-step-colors", 2)
    assert result.returncode == 1
    assert f"PASS {source}: 3 assigned surface colors" in result.stdout
    assert f"FAIL {derived}: 1 assigned surface colors" in result.stdout
    for path in (source, derived):
        assert sha256(path.read_bytes()).hexdigest() in result.stdout
    assert run("--inspect-step", source).returncode == 2
    source.write_bytes(b"ISO-10303-21;DATA;ENDSEC;END-ISO-10303-21;")
    assert run("--inspect-step", source, "--min-step-colors", 1).returncode == 2
    source.write_bytes(payload.replace(b"STYLED_ITEM", b"OMITTED_STYLE"))
    assert run("--inspect-step", source, "--min-step-colors", 1).returncode == 1


def test_embedded_step_color_gate_counts_distinct_rgb(tmp_path):
    altium = pytest.importorskip("altium_monkey")
    sch_path, pcb_path = tmp_path / "fixture.SchLib", tmp_path / "fixture.PcbLib"
    sch = altium.AltiumSchLib()
    symbol = sch.add_symbol("TEST")
    symbol.add_pin(altium.AltiumSchPin(designator="1", name="1"))
    symbol.add_footprint("TEST", library_name=pcb_path.name)
    sch.save(sch_path)
    pcb = altium.AltiumPcbLib()
    footprint = pcb.add_footprint("TEST")
    footprint.add_pad(designator="1", position_mils=(0, 0), width_mils=65, height_mils=65)
    payload = step_appearance_sample()
    model = pcb.add_embedded_model(name="fixture.step", model_data=payload)
    body = footprint.add_component_body(
        outline_points_mils=[(-10, -10), (10, -10), (10, 10), (-10, 10)],
        overall_height_mils=20, model=model,
    )
    pcb.save(pcb_path)
    passed = run(sch_path, pcb_path, "--min-step-rgb-colors", 2)
    assert passed.returncode == 0, passed.stdout + passed.stderr
    failed = run(sch_path, pcb_path, "--min-step-rgb-colors", 3)
    assert failed.returncode == 1 and "found 2" in failed.stdout
    named = run(sch_path, pcb_path, "--min-step-colors", 3)
    assert named.returncode == 0, named.stdout + named.stderr
    body.body_override_color = True
    pcb.save(pcb_path)
    overridden = run(sch_path, pcb_path, "--min-step-colors", 3)
    assert overridden.returncode == 1 and "Override Color enabled" in overridden.stdout


def update_check(baseline, candidate, targets, allowed, report_dir):
    plan = report_dir / "plan.json"
    plan.write_text(json.dumps({"targets": targets, "allowed_stream_changes": allowed}), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "-B", str(UPDATE_CHECKER),
         str(baseline), str(candidate), "--plan", str(plan)],
        capture_output=True, encoding="utf-8", timeout=20, check=False,
    )
    assert result.returncode in (0, 1), result.stderr
    return result.returncode, json.loads(result.stdout)


def test_schlib_update_flags_unsafe_key_unrelated_edits_and_saved_fields(tmp_path):
    altium = pytest.importorskip("altium_monkey")
    baseline = tmp_path / "原库.SchLib"
    candidate = tmp_path / "候选.SchLib"
    sch = altium.AltiumSchLib()
    sch.add_symbol("KEEP")
    sch.save(baseline)
    symbol = sch.add_symbol("TEST-2*5")
    symbol.description = "线对板针座/2x5P"
    symbol.add_parameter("Mating Terminal Qty", "9")
    sch.save(candidate)

    target = {"name": "TEST-2*5", "storage": "TEST-2*5", "description": symbol.description}
    code, result = update_check(baseline, candidate, [target], ["FileHeader", "TEST-2*5/Data"], tmp_path)
    assert code == 1 and any("invalid internal storage key" in item for item in result["problems"])

    target = {"name": "TEST-2X5", "storage": "TEST-2X5", "description": symbol.description,
              "parameters": {"Mating Terminal Qty": "9"}}
    sch = altium.AltiumSchLib()
    sch.add_symbol("KEEP")
    symbol = sch.add_symbol(target["name"])
    symbol.description = target["description"]
    symbol.add_parameter("Mating Terminal Qty", "9")
    sch.save(candidate)
    allowed = ["FileHeader", "TEST-2X5/Data"]
    code, result = update_check(baseline, candidate, [target], allowed, tmp_path)
    assert code == 0, result["problems"]
    before = result["baseline_sha256"]
    target["parameters"]["Mating Terminal Qty"] = "10"
    code, result = update_check(baseline, candidate, [target], allowed, tmp_path)
    assert code == 1 and any("saved parameter differs" in item for item in result["problems"])

    sch.symbols[0].description = "changed"
    sch.save(candidate)
    code, result = update_check(baseline, candidate, [target], allowed, tmp_path)
    assert code == 1 and any("undeclared indexed entry change: keep" in item for item in result["problems"])
    assert result["baseline_sha256"] == before


def test_pcblib_lost_description_is_detected_and_unicode_channel_decodes(tmp_path):
    altium = pytest.importorskip("altium_monkey")
    baseline = tmp_path / "baseline.PcbLib"
    candidate = tmp_path / "candidate.PcbLib"
    pcb = altium.AltiumPcbLib()
    footprint = pcb.add_footprint("CONNECTOR")
    footprint.add_pad(designator="1", position_mils=(0, 0), width_mils=65, height_mils=65)
    pcb.save(baseline)
    candidate.write_bytes(baseline.read_bytes())
    target = {"name": "CONNECTOR", "storage": "CONNECTOR", "description": "中文"}
    code, result = update_check(baseline, candidate, [target], [], tmp_path)
    assert code == 1 and any("saved description differs" in item for item in result["problems"])
    get_text = runpy.run_path(str(UPDATE_CHECKER))["get_text"]
    assert get_text({"DESCRIPTION": b"??", "UNICODE__DESCRIPTION": b"20013,25991"}, "DESCRIPTION") == "中文"


def test_schlib_candidate_checks_manual_text_and_keeps_formal_file_on_failure(tmp_path):
    altium = pytest.importorskip("altium_monkey")
    olefile = pytest.importorskip("olefile")
    target = tmp_path / "设备图库.SchLib"
    saved_expected = tmp_path / "可信预期.SchLib"
    workspace = tmp_path / "候选作业"
    policy = tmp_path / "policy.json"
    schematic = altium.AltiumSchLib()
    symbol = schematic.add_symbol("TEST")
    symbol.description = "Board connector"
    designator = symbol.add_designator("X?", 0, 20)
    device = symbol.add_parameter("DeviceName", "Board connector", x=0, y=10)
    comment = symbol.add_parameter("Comment", "TEST", x=0, y=0)
    schematic.save(target)
    original_bytes = target.read_bytes()
    with olefile.OleFileIO(target) as document:
        original_header = document.openstream("FileHeader").read()

    def save_same_library(path):
        schematic.save(path)
        # The synthetic writer creates a random library ID on each save.
        # Preserve the original header to model editing the same library.
        with olefile.OleFileIO(path, write_mode=True) as document:
            document.write_stream("FileHeader", original_header)

    designator.auto_position = device.auto_position = comment.auto_position = False
    save_same_library(saved_expected)
    with olefile.OleFileIO(saved_expected) as document:
        expected_stream = document.openstream("TEST/Data").read()
    policy.write_text(json.dumps({
        "allowed_changes": [{"object": "TEST/Data", "field": "sha256",
                             "after": sha256(expected_stream).hexdigest()}],
        "library": {
            "targets": [{
                "name": "TEST", "storage": "TEST", "description": "Board connector",
                "parameters": {"DeviceName": "Board connector", "Comment": "TEST"},
                "manual_text": {"designator": True, "parameters": ["DeviceName", "Comment"]},
            }],
            "allowed_stream_changes": ["TEST/Data"],
        },
    }), encoding="utf-8")

    def candidate_cli(*args):
        return subprocess.run(
            [sys.executable, "-X", "utf8", "-B", str(CANDIDATE_CHECKER), *map(str, args)],
            capture_output=True, encoding="utf-8", timeout=20, check=False,
        )

    prepared = candidate_cli("prepare", target, "--policy", policy, "--workspace", workspace)
    assert prepared.returncode == 0, prepared.stdout + prepared.stderr
    receipt = json.loads(prepared.stdout)
    candidate = Path(receipt["candidate"])
    comment.auto_position = True
    save_same_library(candidate)
    rejected = candidate_cli("release", workspace, "--expect", receipt["plan_sha256"])
    assert rejected.returncode == 1, rejected.stdout + rejected.stderr
    assert "parameter Comment NotAutoPosition is not T" in rejected.stdout
    assert target.read_bytes() == original_bytes
    backup = workspace / f"backup{target.suffix}"
    assert not backup.exists()
    candidate.write_bytes(saved_expected.read_bytes())
    published = candidate_cli("release", workspace, "--expect", receipt["plan_sha256"])
    assert published.returncode == 0, published.stdout + published.stderr
    assert json.loads(published.stdout)["status"] == "published_verified"
    assert target.read_bytes() == saved_expected.read_bytes()
    assert backup.read_bytes() == original_bytes
