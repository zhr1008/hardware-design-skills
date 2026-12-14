"""Offline Altium acceptance and atomic publication of one verified candidate."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import struct
import subprocess
import sys
from tempfile import NamedTemporaryFile

import olefile

from check_saved_schematic_text import text_records, verify as check_text
from check_library_update import verify as check_library


def sha(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def strings(record, codec):
    result = {}
    for field, raw in record.items():
        if field in {"INDEXINSHEET", "OWNERINDEX"}:
            continue
        try:
            if field.startswith("%UTF8%"):
                value = raw.decode("utf-8-sig")
            else:
                value = raw.decode(codec)
        except UnicodeError:
            value = {"undecodable": raw.hex()}
        result[field] = value
    for field in list(result):
        if field.startswith("%UTF8%"):
            name = field[6:]
            value = result.pop(field)
            if name in result and result[name] != value:
                result["@compat:" + name] = result[name]
            result[name] = value
    return result


def schem_objects(records, codec):
    source = {index: (record, duplicates) for index, record, duplicates in records}
    identities = {}
    values = {}

    def normalize(index, parents=frozenset()):
        if index in identities:
            return identities[index]
        if index in parents:
            raise ValueError(f"circular OWNERINDEX at {index}")
        raw, duplicates = source[index]
        mapped = strings(raw, codec)
        if duplicates:
            mapped["@duplicate_fields"] = sorted(duplicates)
        owner = raw.get("OWNERINDEX")
        identity = None
        if owner is not None and owner != b"-1":
            referenced = int(owner)
            identity = (normalize(referenced, parents | {index}) if referenced in source else
                        f"unresolved:{referenced}")
            mapped["@owner"] = identity
        uid, kind = mapped.get("UNIQUEID"), mapped.get("RECORD", "header")
        if isinstance(uid, str) and uid:
            node = f"{identity + '/' if identity else ''}{kind}:{uid}"
        elif kind == "2" and identity and mapped.get("DESIGNATOR"):
            node = f"{identity}/pin:{mapped['DESIGNATOR']}:{mapped.get('OWNERPARTID', '1')}:{mapped.get('OWNERPARTDISPLAYMODE','0')}"
        elif kind in {"41", "45"} and identity and (label := mapped.get("NAME") or mapped.get("MODELNAME")):
            node = f"{identity}/{kind}:{label}"
        elif kind == "31":
            node = "document:properties"
        elif index == -1:
            node = "document:header"
        else:
            node = f"{identity + '/' if identity else ''}{kind}:anonymous:{fingerprint(mapped)}"
        identities[index] = node
        values[index] = mapped
        return node

    objects = {}
    for item in source:
        name = normalize(item)
        value = values[item]
        if name in objects:
            if ":anonymous:" not in name or objects[name] != value:
                raise ValueError(f"ambiguous stable object identity: {name}")
            name += "#duplicate"
            while name in objects:
                name += "#duplicate"
        objects[name] = value
    return objects


def schdoc(path, codec):
    with olefile.OleFileIO(path) as doc:
        data = doc.openstream("FileHeader").read()
        streams = {"/".join(item): hashlib.sha256(doc.openstream(item).read()).hexdigest()
                   for item in doc.listdir() if item != ["FileHeader"]}
    records = list(text_records(data))
    objects = schem_objects(records, codec)
    recognized = {index for index, _, _ in records}
    offset, index = 0, -1
    opaque = {}
    while offset < len(data):
        header, = struct.unpack_from("<I", data, offset)
        end = offset + 4 + (header & 0xFFFFFF)
        if index not in recognized:
            key = hashlib.sha256(data[offset:end]).hexdigest()
            opaque[key] = opaque.get(key, 0) + 1
        offset, index = end, index + 1
    return objects, records, {"streams": streams, "opaque_objects": opaque}


def compare(before, after, allowed):
    if not isinstance(allowed, list):
        raise ValueError("allowed_changes 须是列表")
    expected = {}
    for rule in allowed:
        if set(rule) != {"object", "field", "after"} or any(not isinstance(rule[k], str) or not rule[k]
                                                              for k in ("object", "field")):
            raise ValueError("允许项须给出 object、field、after")
        key = rule["object"], rule["field"]
        if key in expected:
            raise ValueError(f"duplicate allowance: {key}")
        expected[key] = rule["after"]
    delta = []
    for obj in sorted(before.keys() | after.keys()):
        previous, current = before.get(obj), after.get(obj)
        if previous is None or current is None:
            delta.append((obj, "@object", previous, current))
            continue
        delta.extend((obj, attr, previous.get(attr), current.get(attr))
                     for attr in sorted(previous.keys() | current.keys()) if previous.get(attr) != current.get(attr))
    problems, seen = [], set()
    for obj, attr, old, new in delta:
        key = obj, attr
        if key not in expected:
            problems.append({"object": obj, "field": attr, "issue": "undeclared_change"})
        elif expected[key] != new:
            problems.append({"object": obj, "field": attr, "issue": "target_mismatch"})
        seen.add(key)
    for obj, attr in sorted(expected.keys() - seen):
        problems.append({"object": obj, "field": attr, "issue": "expected_change_missing"})
    return problems, [{"object": obj, "field": attr, "before": old, "after": new} for obj, attr, old, new in delta]


def library_evidence(path):
    # Opaque formats retain exact evidence of unaudited storage and model changes.
    with olefile.OleFileIO(path) as doc:
        return {"/".join(item): {"sha256": hashlib.sha256(doc.openstream(item).read()).hexdigest()}
                for item in doc.listdir()}


def verify_grid(path, rule):
    from altium_monkey import AltiumSchDoc
    targets = rule["pin_uids"]
    grid = rule["mil"]
    if type(grid) is not int or grid < 1 or grid % 10 or not targets or len(set(targets)) != len(targets):
        raise ValueError("栅格需要项目指定的 10 mil 整数倍和非空、唯一引脚 UID")
    pins = {}
    problems = []
    for pin in AltiumSchDoc(path).get_all_pins():
        if pin.unique_id not in targets:
            continue
        if pin.unique_id in pins:
            problems.append(f"重复引脚 UID {pin.unique_id}")
        end = pin.pin.get_hot_spot()
        pins[pin.unique_id] = [end.x * 10, end.y * 10, end.x_frac, end.y_frac]
        if end.x * 10 % grid or end.y * 10 % grid or end.x_frac or end.y_frac:
            problems.append(f"连接端偏离 {grid} mil 栅格：{pin.unique_id} {pins[pin.unique_id]}")
    problems.extend(f"栅格引脚缺失：{uid}" for uid in targets if uid not in pins)
    return problems, pins


def verify_nets(rule, candidate):
    from altium_monkey import AltiumDesign
    project = Path(rule["project"])
    if sha(project) != rule["project_sha256"]:
        raise ValueError("网表工程项目清单已变化")
    # PrjPcb DocumentPath uses Windows separators even when the validator runs
    # on another platform.
    from pathlib import PureWindowsPath
    entries = [project.parent.joinpath(*PureWindowsPath(line.partition("=")[2]).parts).resolve()
               for line in project.read_text(encoding="utf-8-sig").splitlines()
               if line.startswith("DocumentPath=")]
    if entries.count(candidate.resolve()) != 1:
        raise ValueError("网表工程未唯一引用当前验收候选")
    netlist = AltiumDesign.from_prjpcb(project).to_netlist()
    values = sorted((net.name, sorted((pin.designator, pin.pin) for pin in net.terminals))
                    for net in netlist.nets)
    observed = fingerprint(values)
    return observed, [] if observed == rule["expected_sha256"] else ["网表语义指纹不符"]


def verify_links(rule, candidate):
    peer = Path(rule["peer"])
    if sha(peer) != rule["peer_sha256"]:
        raise ValueError("配对源库与冻结指纹不同")
    paths = {path.suffix.casefold(): path for path in (peer, candidate)}
    if set(paths) != {".pcblib", ".schlib"}:
        raise ValueError("引脚焊盘验收需要一份 SchLib 和一份 PcbLib")
    command = [sys.executable, "-B", "-X", "utf8", str(Path(__file__).with_name("check_pin_pad_links.py")),
               str(paths[".schlib"]), str(paths[".pcblib"])]
    for symbol in rule["symbols"]:
        command.extend(["--symbol", symbol])
    if "pin_map" in rule or "pin_map_sha256" in rule:
        if not rule.get("symbols") or not rule.get("pin_map") or not rule.get("pin_map_sha256"):
            raise ValueError("正式显式映射核验需要符号范围、针表及冻结的 SHA-256")
        command.extend(["--pin-map", str(rule["pin_map"]), "--pin-map-sha256", rule["pin_map_sha256"]])
    if "min_step_rgb_colors" in rule:
        command.extend(["--min-step-rgb-colors", str(rule["min_step_rgb_colors"])])
    if "min_step_colors" in rule:
        command.extend(["--min-step-colors", str(rule["min_step_colors"])])
    if rule.get("require_step"):
        command.append("--require-step")
    result = subprocess.run(command, capture_output=True, encoding="utf-8", timeout=100)
    return {"exit": result.returncode, "stdout": result.stdout, "stderr": result.stderr,
            "peer": str(peer), "peer_sha256": rule["peer_sha256"],
            **({"pin_map_sha256": rule["pin_map_sha256"]} if "pin_map" in rule else {})}


def verify(baseline, candidate, plan):
    suffix = baseline.suffix.casefold()
    if suffix != candidate.suffix.casefold() or baseline.samefile(candidate):
        raise ValueError("需要不同的基线和候选文件，且扩展名相同")
    baseline_hash, candidate_hash = sha(baseline), sha(candidate)
    if baseline_hash != plan["baseline_sha256"]:
        raise ValueError("基线已变化")
    allowed = plan.get("allowed_changes", [])
    supporting = {}
    aggregate = []
    if suffix == ".schdoc":
        codec = plan["legacy_encoding"]
        before, _, old_opaque = schdoc(baseline, codec)
        after, records, new_opaque = schdoc(candidate, codec)
        if old_opaque != new_opaque:
            aggregate.append("未识别流或二进制记录发生变化")
        if (expect := plan.get("schematic_text")) is not None:
            check = check_text(candidate, {"legacy_encoding": codec, **expect}, records=records)
            aggregate.extend(check)
            supporting["saved_text"] = check
        if (grid := plan.get("grid")) is not None:
            check, pins = verify_grid(candidate, grid)
            aggregate.extend(check)
            supporting["connection_ends"] = pins
        if (nets := plan.get("netlist")) is not None:
            observed, check = verify_nets(nets, candidate)
            aggregate.extend(check)
            supporting["netlist_sha256"] = observed
    elif suffix in {".schlib", ".pcblib", ".intlib"}:
        before = library_evidence(baseline)
        after = library_evidence(candidate)
        if suffix == ".intlib":
            from check_intlib_text_and_links import verify as check_intlib
            check = check_intlib(candidate, plan["intlib"])
        else:
            check = check_library(baseline, candidate, plan["library"])
            if (links := plan.get("links")) is not None:
                proof = verify_links(links, candidate)
                supporting["pin_pad_step"] = proof
                if proof["exit"]:
                    aggregate.append("引脚、焊盘或 STEP 检查未通过")
        aggregate.extend(check["problems"])
        supporting["saved_library"] = check
    else:
        raise ValueError(f"未支持的工件：{suffix}")
    problems, delta = compare(before, after, allowed)
    if sha(baseline) != baseline_hash or sha(candidate) != candidate_hash:
        aggregate.append("验收期间文件发生变化")
    return {
        "status": "blocked" if problems or aggregate else "offline_verified",
        "baseline": str(baseline), "baseline_sha256": baseline_hash,
        "candidate": str(candidate), "candidate_sha256": candidate_hash,
        "differences": delta, "problems": problems + aggregate, "supporting": supporting,
    }


@contextmanager
def publishing_lock(target):
    lock = target.with_name(target.name + ".candidate-publish.lock")
    with lock.open("x", encoding="ascii") as marker:
        marker.write(str(os.getpid()))
    try:
        yield
    finally:
        lock.unlink()


def publish(baseline, candidate, plan, target, backup):
    paths = (baseline, candidate, target, backup)
    if len({path.resolve() for path in paths}) != len(paths) or target.suffix.casefold() != candidate.suffix.casefold():
        raise ValueError("基线、候选、现行文件、备份须是不同路径；扩展名应匹配")
    if target.is_symlink() or not target.is_file():
        raise ValueError("受控替换需要现有的普通目标文件")
    if plan.get("publish_target") != str(target.resolve()):
        raise ValueError("实际发布路径不符合写入前冻结的目标")
    for folder in (target, *target.parents, backup.parent, *backup.parent.parents):
        info = folder.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError(f"发布路径经过链接或重解析点：{folder}")
    with publishing_lock(target):
        result = verify(baseline, candidate, plan)
        if result["status"] != "offline_verified":
            return result
        old_hash = result["baseline_sha256"]
        if sha(target) != old_hash:
            raise ValueError("正式文件与验收原件不一致")
        staged = None
        try:
            with NamedTemporaryFile(dir=target.parent, prefix=".candidate-", suffix=target.suffix, delete=False) as temporary:
                staged = Path(temporary.name)
                with candidate.open("rb") as stream:
                    shutil.copyfileobj(stream, temporary)
                temporary.flush()
                os.fsync(temporary.fileno())
            if sha(staged) != result["candidate_sha256"]:
                raise ValueError("验收后的候选发生变化")
            with target.open("rb") as current, backup.open("xb") as saved:
                shutil.copyfileobj(current, saved)
                saved.flush()
                os.fsync(saved.fileno())
            if sha(backup) != old_hash or sha(target) != old_hash:
                raise ValueError("备份或目标在发布期间发生变化")
            os.replace(staged, target)
            actual = sha(target)
            result.update(published=str(target), published_sha256=actual, backup=str(backup))
            result["status"] = "published_verified" if actual == result["candidate_sha256"] else "published_readback_mismatch"
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)
    return result


def ordinary_path(path):
    absolute = path.absolute()
    for part in (absolute, *absolute.parents):
        info = part.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError(f"工件路径经过链接或重解析点：{part}")
    return absolute


def workspace_paths(workspace, suffix):
    return (workspace / f"baseline{suffix}", workspace / f"candidate{suffix}", workspace / f"backup{suffix}")


def prepare_workspace(target, policy_path, workspace):
    target = ordinary_path(target)
    if not target.is_file() or target.suffix.casefold() not in {".schdoc", ".schlib", ".pcblib", ".intlib"}:
        raise ValueError("请指定已存在且受支持的独立 Altium 目标文件。")
    policy = json.loads(ordinary_path(policy_path).read_text(encoding="utf-8-sig"))
    if not isinstance(policy, dict) or "allowed_changes" not in policy:
        raise ValueError("编辑前须提供 policy 对象并声明 allowed_changes。")
    if not isinstance(policy["allowed_changes"], list):
        raise ValueError("allowed_changes 须是列表。")
    original_sha = sha(target)
    if policy.get("baseline_sha256", original_sha) != original_sha:
        raise ValueError("策略对应的原件已变化。")
    if policy.get("publish_target", str(target)) != str(target):
        raise ValueError("策略绑定了其他发布路径。")
    plan = {**policy, "baseline_sha256": original_sha, "publish_target": str(target)}
    folder = ordinary_path(workspace.parent) / workspace.name
    if target.is_relative_to(folder):
        raise ValueError("候选工作目录必须独立于发布目标。")
    folder.mkdir()
    baseline, candidate, _ = workspace_paths(folder, target.suffix)
    shutil.copyfile(target, baseline)
    shutil.copyfile(baseline, candidate)
    if any(sha(path) != original_sha for path in (target, baseline, candidate)):
        raise ValueError("原件在准备候选时发生变化。")
    frozen = folder / "plan.json"
    plan_bytes = (json.dumps(plan, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    with frozen.open("xb") as stream:
        stream.write(plan_bytes)
    return {"status": "candidate_ready", "workspace": str(folder), "target": str(target), "baseline": str(baseline),
            "baseline_sha256": original_sha, "candidate": str(candidate), "plan": str(frozen), "plan_sha256": sha(frozen)}


def run_workspace_command(argv):
    operation = argv[0]
    parser = argparse.ArgumentParser(description=__doc__, prog=f"verify_candidate.py {operation}")
    if operation == "prepare":
        parser.add_argument("target", type=Path)
        parser.add_argument("--policy", required=True, type=Path)
        parser.add_argument("--workspace", required=True, type=Path)
    else:
        parser.add_argument("workspace", type=Path)
        parser.add_argument("--expect", required=True, help="准备候选时独立记下的计划 SHA-256")
    options = parser.parse_args(argv[1:])
    if operation == "prepare":
        return prepare_workspace(options.target, options.policy, options.workspace)
    folder = ordinary_path(options.workspace)
    frozen = ordinary_path(folder / "plan.json")
    raw = frozen.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != options.expect.lower():
        raise ValueError("正式放行需要写入前记录的计划指纹。")
    plan = json.loads(raw.decode("utf-8-sig"))
    target = ordinary_path(Path(plan["publish_target"]))
    baseline, candidate, backup = workspace_paths(folder, target.suffix)
    result = publish(ordinary_path(baseline), ordinary_path(candidate), plan, target, backup)
    return {**result, "plan_sha256": digest, "workspace": str(folder)}


def main():
    if len(sys.argv) > 1 and sys.argv[1] in {"prepare", "release"}:
        try:
            result = run_workspace_command(sys.argv[1:])
            print(json.dumps(result, ensure_ascii=True, indent=2))
            return 0 if result["status"] in {"candidate_ready", "published_verified"} else 1
        except (OSError, KeyError, ValueError, TypeError, struct.error, subprocess.TimeoutExpired) as exc:
            print(json.dumps({"status": "evidence_unavailable", "reason": str(exc)}, ensure_ascii=True))
            return 2
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--plan-sha256", required=True, help="从写入前固定的验收计划记录取值")
    parser.add_argument("--publish-to", type=Path)
    parser.add_argument("--backup", type=Path)
    args = parser.parse_args()
    try:
        raw = args.plan.read_bytes()
        if hashlib.sha256(raw).hexdigest() != args.plan_sha256.lower():
            raise ValueError("验收计划与编辑前固定指纹不一致")
        plan = json.loads(raw.decode("utf-8-sig"))
        if bool(args.publish_to) != bool(args.backup):
            raise ValueError("--publish-to 与 --backup 必须同时提供")
        for path in (args.plan, args.baseline, args.candidate, args.publish_to, args.backup):
            if path and path.is_symlink():
                raise ValueError(f"验收入参经过链接：{path}")
        if args.publish_to:
            result = publish(args.baseline, args.candidate, plan, args.publish_to, args.backup)
        else:
            result = verify(args.baseline, args.candidate, plan)
        result["plan_sha256"] = args.plan_sha256.lower()
        print(json.dumps(result, ensure_ascii=True, indent=2))
        return 0 if result["status"] in {"offline_verified", "published_verified"} else 1
    except (OSError, KeyError, ValueError, TypeError, struct.error, subprocess.TimeoutExpired) as exc:
        print(json.dumps({"status": "evidence_unavailable", "reason": str(exc)}, ensure_ascii=True))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
