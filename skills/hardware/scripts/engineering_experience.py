"""Small project-independent transfer records. A precedent cannot authorize or qualify anything."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

import circuit_methods
import knowledge
import task_sources

DATA = Path(__file__).resolve().parents[1] / "assets/engineering-experience.json"
OBSERVATIONS = knowledge.DATA / "reference-projects/geometry"


def catalog():
    data = json.loads(DATA.read_text(encoding="utf-8"))
    if data["schema"] != "hardware-experience-v1":
        raise ValueError("经验库版本不符")
    return data


def fingerprint(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def matched(text, clauses):
    # Match engineering objects AND the phenomenon. An isolated token cannot
    # trigger a multi-condition lesson, e.g. an ordinary resistor is not a PCB ECO.
    return any(all(task_sources._contains(text, word) for word in group.split("+")) for group in clauses)


def example(material, project, spec, rows, packages):
    result = {"project":project, "focus":spec["focus"], "source":spec["authority"],
              "page":spec["page"], "edition":spec["edition"],
              "test":spec["action"], "boundary":spec["exclude"], "state":"not_installed"}
    if not packages or project not in packages:
        return result
    try:
        origin = [r for r in rows if r.get("project")==project and r.get("id")==spec["document"]
                  and r.get("page")==spec["page"] and r.get("edition")==spec["edition"]]
        if len(origin)!=1 or not re.fullmatch("[A-Za-z0-9-]+",project):
            raise ValueError("定位不唯一")
        packet = packages[project]
        if packet["archive_sha256"]!=spec["archive_sha256"]:
            raise ValueError("压缩包版本变化")
        boards = [sha for f,sha in packet["documents"].items() if f.lower().endswith(".pcbdoc")]
        if boards != [spec["board_sha256"]]:
            raise ValueError("目标 PCB 变化")
        page = task_sources._page(material, origin[0])
        native = task_sources._verify_files(material, packet)
        if page["status"]!="page_read" or native["status"]!="members_verified":
            raise ValueError("原页或成员不一致")
        observation = knowledge.library_path(material.root, OBSERVATIONS / (project+".json"))
        if not observation.is_file() or observation.stat().st_size>1024*1024:
            return {**result,"state":"measurement_missing"}
        raw = observation.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=spec["measure_sha256"]:
            raise ValueError("几何回执变化")
        measured=json.loads(raw)
        if (measured.get("schema")!="hardware-ad-reference-geometry-v1"
                or measured.get("board_sha256")!=spec["board_sha256"]
                or measured["status"]!="saved_geometry_only"):
            raise ValueError("几何回执错误")
        total={name:measured["nets"][name] for name in spec["nets"]}
        return {**result, "state":"saved_observation_rechecked",
                "file":packet["file"],"document":page["id"],"page_sha256":page["page_sha256"],
                "project_sha256":native["manifest_sha256"],"geometry_sha256":spec["measure_sha256"],
                "cad_revision":native.get("cad_revision", {}),
                "net_sums_mil":{n:[v["sum_mil"],v["arc_count"],v["vias"]] for n,v in total.items()},
                "pad_centres_mm":[measured["pad_distances"][n] for n in spec["pairs"]],
                "scope":"原厂样本，非本板限值。每网列总长 mil、圆弧数、过孔数，未含孔桶或铜面。"}
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError):
        return {**result, "state":"source_conflict"}


def collect(material, intent, *, model=None, flags=(), detail=False):
    nodes=catalog()
    text=task_sources._query_text(intent, ())
    facts=set(flags)
    excluded = circuit_methods.exclusions(text)
    lessons=[]
    pages=[]
    for spec in nodes["lessons"]:
        if any(study in excluded for study in spec["studies"]):
            continue
        selected=model in spec["studies"] or matched(text,spec["when"])
        if spec["id"]=="return-arm" and "board_ic" in facts:
            selected=True
        if spec["id"]=="arc-omission" and "differential" in facts:
            selected=True
        if selected:
            if detail or len(lessons)<2:
                pages.extend(task_sources._page(material,p) for p in spec.get("readings",[]))
            lessons.append({k:v for k,v in spec.items() if k not in {"studies","when","readings"}})
    layouts = []
    for key, spec in nodes["layouts"].items():
        included = task_sources.paired_board(key, text)
        if included is False:
            continue
        if (included or task_sources._contains(text, key) or matched(text, spec["when"]) or
                ("board_ic" in facts and key == "TIDA-00308" and "隔离" in text)):
            layouts.append(key)
    if not layouts and not lessons:
        return {}
    max_items=10 if detail else 2
    examples=[]
    if layouts:
        rows,packages=task_sources._load(material.root)
        for key in layouts[:max_items]:
            examples.append(example(material,key,nodes["layouts"][key],rows,packages))
    return {"lessons":lessons[:max_items],"examples":examples,"book_pages":pages,
            "other_ids":[v["id"] for v in lessons[max_items:]]+layouts[max_items:],
            "scope":"用于提出反例、限定适用性与指定复验。不能继承样本约束、签核、授权或实测结果。"}


def recheck(material, previous):
    nodes=catalog()
    issues=[]
    loaded=previous.get("examples",[])
    if not loaded:
        return issues
    rows,packages=task_sources._load(material.root)
    for item in loaded:
        if item.get("state")!="saved_observation_rechecked":
            continue
        key=item["project"]
        if key not in nodes["layouts"]:
            issues.append("样板入口已变化 "+key)
            continue
        latest=example(material,key,nodes["layouts"][key],rows,packages)
        if "cad_revision" not in item:
            # Older records already bind the complete project hash, without labels.
            latest.pop("cad_revision", None)
        if latest!=item:
            issues.append("参考工程、原页或几何证据变化 "+key)
    return issues


def _verified_trial(record, directory, library):
    """Recreate the deck and reparse its log. Never execute a previous package."""
    import circuit_study
    import engineering_iteration as iteration
    import engineering_work
    from reference_index import digest
    from engineering_decision import read_json
    with circuit_study.import_paths():
        import method_experiments
        import run_spice
    root=Path(directory).resolve(strict=True)
    def fixed(name):
        file=knowledge.library_path(root,name)
        if not file.is_file() or file.stat().st_size > 4*1024*1024:
            raise ValueError("实验室回执缺失或超界")
        return file
    def require(ok):
        if not ok:
            raise ValueError("工作单、实验输入或原生日志不一致，不能提炼经验")
    calc=iteration.validated_work(record)
    require(calc["input_kind"]=="provided")
    report=read_json(fixed("comparison.json"))
    require(report["model"]==calc["model"] and report["snapshot"]==calc["snapshot"]
            and report["model_agreement"] is True and read_json(fixed("calculation.json"))==calc)
    candidates=[row for row in calc["candidates"] if row["choice"]==report["choice"]]
    require(len(candidates)==1)
    selected=candidates[0]
    deck,spec,prediction=method_experiments.deck(calc,selected)
    require(fixed("experiment.cir").read_text(encoding="ascii")==deck
            and read_json(fixed("input.json"))==spec and read_json(fixed("expected.json"))==prediction)
    proof_path=fixed("native/evidence.json")
    evidence=read_json(proof_path)
    require(digest(proof_path)==report["native_evidence_sha256"] and evidence["backend"]=="ngspice"
            and evidence["execution_status"]=="completed" and evidence["verification_status"]=="pass"
            and evidence["native"]["solver_status"]=="completed" and evidence["native"]["returncode"]==0)
    for name,src in (("experiment","input.json"),("netlist","experiment.cir")):
        require(evidence["inputs"][name]["sha256"]==digest(fixed(src)))
    log=fixed("native/native.log")
    require(digest(log)==evidence["outputs"]["native"]["sha256"])
    raw=log.read_text(encoding="utf8",errors="replace")
    actual=run_spice.read_measures(raw,spec["measurements"])
    require(not run_spice.SOLVER_FAILURE.search(raw) and actual==evidence["native"]["measurements"]
            and all(row["status"]=="pass" for row in actual.values())
            and {k:float(r["value"]) for k,r in actual.items()}==report["measurements"])
    # Source identity and statistical conditions must still be readable.
    screen=record["knowledge_screen"]
    pages=screen.get("task_sources",[])
    expected=engineering_work.REFERENCE_ORDER[calc["model"]][0]
    reference=next(r for r in engineering_work.playbook()["references"] if r["id"]==expected)
    require(any(r.get("sha256")==reference["sha256"] and r.get("position")==reference["page"]
                and r.get("status")=="page_read" and r.get("page_sha256") for r in pages))
    missing,changes=task_sources.recheck(engineering_work.Library(library),pages+screen.get("experience",{}).get("book_pages",[]))
    require(not missing and not changes)
    return calc,selected,{"snapshot":calc["snapshot"],"evidence":digest(proof_path),"log":digest(log)}


def propose(before, after, first, last, library=None):
    """Generate a redacted, project-local candidate. Human review remains a separate step."""
    import engineering_iteration as iteration
    old,failed,a=_verified_trial(before,first,library)
    new,passed,b=_verified_trial(after,last,library)
    change=iteration.delta(old,new)
    fields=list(change["changed_inputs"])
    controls={"tia-stage":{"gbw_khz","stray_pf","ctol","rtol"},
              "hysteresis":{"rtol","r2_k","pull_k"},
              "sk-lowpass":{"source_k","r_k","rtol","ctol","gbw_mhz","sr_vus"}}
    if (before.get("baseline")!=after.get("baseline") or after.get("change")!=change
            or before.get("goal")!=after.get("goal") or old["status"]!="revisit_model_or_design"
            or new["status"]!="within_model" or failed["screen"]!="outside" or passed["screen"]!="inside"
            or len(fields)!=1 or fields[0] not in controls[old["model"]]):
        raise ValueError("只提炼目标不变、单一输入变化且已形成前后对照的设计实验。")
    # The solver may also have selected different components. Never claim a causal bench result.
    return {"schema":"hardware-lesson-proposal-v1","model":old["model"],"changed_input":fields[0],
            "failed_tests":failed["violations"],"candidate_changed":failed["choice"]!=passed["choice"],
            "evidence":[a,b],"next":new["invalidate_if_outside"],"boundary":new["boundary"],
            "review":"待复核实际适用性和独立反例，不自动进入技能。",
            "level":"model_replay_only","physical_validation":False,"automatic_promotion":False}


def audit(material, full=False):
    import design_studies
    nodes=catalog()
    ids=set()
    problems=[]
    for spec in nodes["lessons"]:
        if (spec["id"] in ids or not all(spec.get(field) for field in
                ("id","when","level","source","failure","action","test","reopen"))
                or not set(spec["studies"]).issubset(design_studies.STUDIES)):
            problems.append("经验卡缺项、重复或联算对象不匹配")
        ids.add(spec["id"])
        if full:
            for ref in spec.get("readings",[]):
                if ref["id"] in material.documents and task_sources._page(material,ref)["status"]!="page_read":
                    problems.append("经验相关原页变化 "+spec["id"])
    rows, packages = task_sources._load(material.root)
    verified = []
    missing = []
    for item in nodes.get("passages", []):
        if item.get("also") and item["also"] not in ids:
            problems.append("专题提问缺少对应经验 " + item["also"])
        if full and not any(item["guide"] in r["terms"] for r in rows):
            missing.append("guide:" + item["guide"])
    if full:
        for lesson in nodes["lessons"]:
            for ref in lesson.get("readings", []):
                if ref["id"] not in material.documents:
                    missing.append("book:" + ref["id"])
        for key, spec in nodes["layouts"].items():
            if key not in packages:
                missing.append("project:" + key)
                continue
            data = example(material, key, spec, rows, packages)
            if data["state"] == "saved_observation_rechecked":
                verified.append(key)
            else:
                problems.append(key + " 样板回执不匹配或缺失")
    return {"lessons": len(ids), "layout_references": len(nodes["layouts"]),
            "rechecked": verified, "not_installed": sorted(set(missing)), "issues": problems}
