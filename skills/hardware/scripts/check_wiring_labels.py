"""Check native wire-label exports; never open or edit an EDA project."""
import argparse
from hashlib import sha256
import json
import math
import re
import struct
from itertools import combinations, pairwise
from pathlib import Path


def read_json(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON key: {key}")
            result[key] = value
        return result

    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)


def coordinates(item, keys):
    return isinstance(item, dict) and all(
        type(item.get(key)) in (int, float) and math.isfinite(item[key]) for key in keys
    )


def enabled(value):
    return value is True or isinstance(value, str) and value.casefold() == "yes"


def snapshot(data):
    if not coordinates(data, ["Unit"]) or data["Unit"] <= 0:
        raise ValueError("missing or invalid native coordinate units per mil")
    wires = data.get("Wires")
    if not isinstance(wires, dict) or not wires:
        raise ValueError("no wire readback")
    for uid, wire in wires.items():
        if not uid.strip() or not isinstance(wire, dict):
            raise ValueError(f"{uid}: invalid wire record")
        for key in ("Name", "Number", "Gauge", "Follow", "Excluded", "Vertices"):
            if key not in wire:
                raise ValueError(f"{uid}: missing {key}")
        for key in ("Follow", "Excluded"):
            if wire[key] is not None and not (type(wire[key]) is bool or wire[key] in ("Yes", "No", "")):
                raise ValueError(f"{uid}: unknown {key} flag")
        for field in ("Number", "Gauge"):
            if field + "Managed" in wire and type(wire[field + "Managed"]) is not bool:
                raise ValueError(f"{uid}: unknown {field}Managed flag")
        vertices = wire["Vertices"]
        if not isinstance(vertices, list) or len(vertices) < 2 or not all(
            coordinates(point, ("X", "Y")) for point in vertices
        ):
            raise ValueError(f"{uid}: incomplete vertices")
        for field in ("Number", "Gauge"):
            label = wire[field]
            if label is None and enabled(wire["Excluded"]):
                continue
            if not coordinates(label, ("X", "Y", "Left", "Right", "Bottom", "Top", "Orientation")):
                raise ValueError(f"{uid}: incomplete {field} geometry")
            if (type(label.get("Hidden")) is not bool or not isinstance(label.get("Text"), str)
                    or label["Left"] > label["Right"] or label["Bottom"] > label["Top"]
                    or (not label["Hidden"] and
                        (label["Left"] == label["Right"] or label["Bottom"] == label["Top"]))):
                raise ValueError(f"{uid}: invalid {field} readback")
    return wires


def overlap(a, b):
    return (min(a["Right"], b["Right"]) > max(a["Left"], b["Left"])
            and min(a["Top"], b["Top"]) > max(a["Bottom"], b["Bottom"]))


def crosses_box(p, q, box):
    # Intersect each axis's open interval with the segment parameter 0..1.
    start, stop = 0.0, 1.0
    for axis, low, high in (("X", "Left", "Right"), ("Y", "Bottom", "Top")):
        delta = q[axis] - p[axis]
        if delta == 0:
            if not box[low] < p[axis] < box[high]:
                return False
            continue
        a, b = sorted(((box[low] - p[axis]) / delta, (box[high] - p[axis]) / delta))
        start, stop = max(start, a), min(stop, b)
    return start < stop


def follows(wire, field):
    return wire.get(field + "Managed", enabled(wire.get("Follow")))


def follow_issue(wire, unit):
    number, gauge = wire["Number"], wire["Gauge"]
    managed = [k for k in ("Number", "Gauge") if follows(wire, k)]
    if not managed:
        return None
    if len(managed) == 1:
        field = managed[0]
        label = wire[field]
        if label["Hidden"]:
            return "follow_label_hidden"
        if not label["Text"].strip():
            return "follow_label_blank"
        if label["Orientation"] not in (0, 1):
            return "follow_reading_direction"
        vertical = label["Orientation"] == 1
        cross, along = ("X", "Y") if vertical else ("Y", "X")
        axes = [p[cross] for p, q in pairwise(wire["Vertices"])
                if p[cross] == q[cross] and p[along] != q[along]
                and min(p[along], q[along]) <= label[along] <= max(p[along], q[along])]
        if not axes:
            return "no_own_axis_segment"
        axis = min(axes, key=lambda value: abs(label[cross] - value))
        if field == "Number" and (label[cross] - axis) * (-1 if vertical else 1) <= 0:
            return "number_on_wrong_side"
        return None
    orientation = number["Orientation"]
    if number["Hidden"] or gauge["Hidden"]:
        return "follow_label_hidden"
    if not number["Text"].strip() or not gauge["Text"].strip():
        return "follow_label_blank"
    if orientation not in (0, 1) or gauge["Orientation"] != orientation:
        return "follow_reading_direction"
    cross, along = ("X", "Y") if orientation == 1 else ("Y", "X")
    axes = [p[cross] for p, q in pairwise(wire["Vertices"])
            if p[cross] == q[cross] and p[along] != q[along]
            and min(p[along], q[along]) <= number[along] <= max(p[along], q[along])
            and min(p[along], q[along]) <= gauge[along] <= max(p[along], q[along])]
    if not axes:
        return "no_own_axis_segment"
    axis = min(axes, key=lambda value: abs(number[cross] - value))
    sign = -1 if orientation == 1 else 1
    if (number[cross] - axis) * sign <= 0:
        return "number_on_wrong_side"
    if gauge[cross] == number[cross]:
        gap = number["Bottom"] - gauge["Top"] if orientation == 1 else number["Left"] - gauge["Right"]
        if abs(gap / unit - 50) >= 1:
            return "paired_gap_not_50mil"
    elif (gauge[cross] - axis) * sign >= 0:
        return "gauge_not_on_opposite_side"
    return None


def check_groups(groups, active, wires, unit):
    """Check only explicitly grouped parallel labels, never infer groups by name."""
    issues = []
    used = set()
    for spec in groups:
        members = [item.strip() for item in spec.split(",")]
        if len(members) < 2 or len(set(members)) != len(members) or used.intersection(members):
            raise ValueError("alignment groups require two or more unique UIDs without overlap")
        if not set(members) <= active:
            raise ValueError("unknown or excluded alignment UID: " + ", ".join(sorted(set(members) - active)))
        used.update(members)
        rows = [wires[uid] for uid in members]
        orientations = {row[field]["Orientation"] for row in rows for field in ("Number", "Gauge")}
        if (len(orientations) != 1 or not orientations <= {0, 1}
                or any(row[field]["Hidden"] or not row[field]["Text"].strip()
                       for row in rows for field in ("Number", "Gauge"))):
            issues.append({"issue": "group_label_unreadable_or_inconsistent", "group": members})
            continue
        # Different length numbers need a common leading edge, not a common centre.
        edges = (("Number", "Bottom"), ("Gauge", "Top")) if 1 in orientations else (
            ("Number", "Left"), ("Gauge", "Right"))
        for field, edge in edges:
            values = [row[field][edge] for row in rows]
            span = (max(values) - min(values)) / unit
            if span >= 1:
                issues.append({"issue": "group_alignment", "field": field, "edge": edge,
                               "span_mil": span, "group": members})
    return issues


def crosscheck_saved(data, result, drawing, encoding):
    """Bind a label export to the actual saved wire set, not just its claimed hash."""
    from inspect_saved_wiring import compare, read_saved

    digest, records = read_saved(drawing, encoding, geometry=True)
    if digest != result["drawing_sha256"]:
        raise ValueError("WirDoc changed during verification")
    saved = compare(records)
    actual = saved["wires"]
    exported = data["Wires"]
    errors = result["issues"]
    errors.extend(saved["issues"])
    if saved["gaps"]:
        result.setdefault("gaps", []).extend(saved["gaps"])
    if actual.keys() != exported.keys():
        errors.append({"issue": "saved_wire_set", "missing": sorted(actual.keys() - exported.keys()),
                       "extra": sorted(exported.keys() - actual.keys())})
    compared = 0
    controls = 0
    geometry_count = 0
    unit = data["Unit"]

    def same_position(a, b):
        return all(abs(a[k] * unit - b[k] * 10000) <= unit / 2 for k in ("X", "Y"))

    for uid in sorted(actual.keys() & exported.keys()):
        wire = exported[uid]
        geometry = actual[uid]["geometry"]
        # The native export's Follow field refers only to the gauge preset.
        # Explicit Designator Follow can also force the number to follow.
        for field, flag in actual[uid]["follow"].items():
            if flag is None:
                continue
            if flag.casefold() not in ("yes", "no", ""):
                result.setdefault("gaps", []).append({"issue": "unknown_follow_flag", "wire": uid, "field": field})
                continue
            controls += 1
            actual_follow = enabled(flag)
            if field == "Gauge" and enabled(wire.get("Follow")) != actual_follow:
                errors.append({"issue": "saved_follow_mismatch", "wire": uid, "field": "Follow"})
            if not enabled(wire["Excluded"]) and actual_follow and not follows(wire, field):
                errors.append({"issue": "saved_follow_mismatch", "wire": uid, "field": field + "Managed"})
        points = geometry["Vertices"]
        if len(points) != len(wire["Vertices"]) or any(
                not same_position(a, b) for a, b in zip(points, wire["Vertices"])):
            errors.append({"issue": "saved_wire_vertices", "wire": uid})
        geometry_count += 1
        fields = {"Comment": wire["Name"], "Skip Smart Numbering": enabled(wire["Excluded"])}
        for field in ("Number", "Gauge"):
            label = wire[field]
            saved_label = geometry.get(field)
            if label is None and saved_label is None:
                continue
            if label is None or saved_label is None:
                errors.append({"issue": "saved_label_presence", "wire": uid, "field": field})
                continue
            fields[field] = label["Text"]
            if (not same_position(saved_label, label) or saved_label["Orientation"] != label["Orientation"]
                    or saved_label["Hidden"] != label["Hidden"]):
                errors.append({"issue": "saved_label_geometry", "wire": uid, "field": field})
            geometry_count += 1
        for field, value in fields.items():
            stored = actual[uid][field]
            if field == "Skip Smart Numbering":
                if stored not in (None, "", "Yes", "No"):
                    result.setdefault("gaps", []).append({"issue": "unknown_saved_flag", "wire": uid})
                    continue
                stored = enabled(stored)
            compared += 1
            if value != stored:
                errors.append({"issue": "saved_label_field", "wire": uid, "field": field,
                               "saved": stored, "exported": value})
    result["saved_readback"] = {"wire_count": len(actual), "compared_fields": compared,
                                "saved_follow_flags": controls,
                                "compared_geometry_records": geometry_count,
                                "endpoint_review": saved["endpoint_review"]}
    result["status"] = "fail" if errors else "needs_evidence" if result.get("gaps") else "pass"


def check(data, baseline=None, expected=None, project_follow_style=False, groups=()):
    wires = snapshot(data)
    errors = []
    labels = []
    active = {uid for uid, wire in wires.items() if not enabled(wire["Excluded"])}
    errors.extend(check_groups(groups, active, wires, data["Unit"]))
    if expected is not None:
        if not isinstance(expected, dict) or not expected or any(
            not isinstance(row, dict) or not set(row) <= {"Comment", "Gauge", "Number"}
            or not all(isinstance(row.get(f), str) and row[f].strip() for f in ("Comment", "Gauge", *row))
            for row in expected.values()
        ):
            raise ValueError("expected-wires requires UID-keyed Comment and Gauge strings")
        if set(expected) != active:
            errors.append({"issue": "expected_uid_set", "missing": sorted(set(expected) - active),
                           "extra": sorted(active - set(expected))})
    if baseline is not None:
        old = snapshot(baseline)
        if data["Unit"] != baseline["Unit"]:
            raise ValueError("baseline and readback coordinate units differ")
        if old.keys() != wires.keys():
            errors.append({"issue": "wire_uid_set_changed", "missing": sorted(old.keys() - wires.keys()),
                           "extra": sorted(wires.keys() - old.keys())})
        for uid in sorted(old.keys() & wires.keys()):
            before, now = old[uid], wires[uid]
            if enabled(before["Excluded"]) and now != before:
                errors.append({"issue": "excluded_wire_changed", "wire": uid})
            for key in ("Vertices", "Follow", "Excluded"):
                if now[key] != before[key]:
                    errors.append({"issue": "baseline_changed", "wire": uid, "field": key})
            if uid in active and not enabled(before["Excluded"]):
                for field in ("Number", "Gauge"):
                    if now[field]["Hidden"] != before[field]["Hidden"]:
                        errors.append({"issue": "visibility_changed", "wire": uid, "field": field})
                    managed = field + "Managed"
                    if before.get(managed) != now.get(managed):
                        errors.append({"issue": "baseline_changed", "wire": uid, "field": managed})
                    if before.get(managed) is False and any(before[field][k] != now[field][k]
                                                            for k in ("X", "Y", "Orientation")):
                        errors.append({"issue": "manual_label_moved", "wire": uid, "field": field})
                target = expected.get(uid, {}) if expected is not None else {}
                frozen = {"Comment": (now["Name"], before["Name"]),
                          "Gauge": (now["Gauge"]["Text"], before["Gauge"]["Text"]),
                          "Number": (now["Number"]["Text"], before["Number"]["Text"])}
                for key, (value, original) in frozen.items():
                    if key not in target and value != original:
                        errors.append({"issue": "baseline_changed", "wire": uid, "field": key})
    for uid, wire in wires.items():
        if uid in active:
            target = expected.get(uid, {}) if expected is not None else {}
            for key, value in (("Comment", wire["Name"]), ("Gauge", wire["Gauge"]["Text"]),
                               ("Number", wire["Number"]["Text"])):
                if key in target and value != target[key]:
                    errors.append({"issue": "wire_field_mismatch", "wire": uid, "field": key})
            gauge = wire["Gauge"]["Text"].strip()
            if re.fullmatch(r"\d+(?:[.,]\d+)?", gauge):
                errors.append({"issue": "gauge_missing_unit", "wire": uid})
            if project_follow_style:
                issue = follow_issue(wire, data["Unit"])
                if issue:
                    finding = {"issue": issue, "wire": uid}
                    managed = [k for k in ("Number", "Gauge") if follows(wire, k)]
                    if issue == "follow_label_blank":
                        finding["fields"] = [k for k in managed if not wire[k]["Text"].strip()]
                    elif len(managed) == 1:
                        finding["field"] = managed[0]
                    errors.append(finding)
        for field in ("Gauge", "Number"):
            label = wire[field]
            if label is not None and not label["Hidden"] and label["Text"].strip():
                labels.append((uid, field, label))
    if not labels and not errors:
        raise ValueError("no visible wire-label geometry to check")
    for (uid, field, box), (other, name, second) in combinations(labels, 2):
        if overlap(box, second):
            errors.append({"issue": "overlapping_labels", "labels": [[uid, field], [other, name]]})
    for uid, field, box in labels:
        for other, wire in wires.items():
            own = other == uid
            if own and not (project_follow_style and uid in active and follows(wire, field)):
                continue
            for segment, (p, q) in enumerate(pairwise(wire["Vertices"]), 1):
                if not crosses_box(p, q, box):
                    continue
                hit = {"issue": "label_crosses_own_wire" if own else "label_crosses_other_wire",
                       "label": [uid, field], "wire": other, "segment": segment}
                for axis, low, high in (("Y", "Bottom", "Top"), ("X", "Left", "Right")):
                    if p[axis] == q[axis]:
                        hit["axis"] = axis
                        hit["nearest_edge_mil"] = min(p[axis] - box[low], box[high] - p[axis]) / data["Unit"]
                        break
                errors.append(hit)
                break
    return {"status": "fail" if errors else "pass", "scope": "wire_label_export",
            "wires": len(wires), "excluded": len(wires) - len(active), "visible_labels": len(labels),
            "compared_baseline": baseline is not None, "compared_expected": expected is not None,
            "project_follow_style": project_follow_style, "issues": errors}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("readback", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--expected-wires", type=Path)
    parser.add_argument("--project-follow-style", action="store_true")
    parser.add_argument("--align-group", action="append", default=[],
                        help="同排平行标注 UID1,UID2,...，按批准分组重复指定")
    parser.add_argument("--drawing", type=Path, help="核对原生导出时记录的 DrawingSHA256 与本次保存图")
    parser.add_argument("--legacy-encoding", help="指定 WirDoc 旧字段的实际编码，缺省 ascii")
    args = parser.parse_args()
    if args.legacy_encoding and not args.drawing:
        parser.error("--legacy-encoding requires --drawing")
    try:
        data = read_json(args.readback)
        result = check(data, read_json(args.baseline) if args.baseline else None,
                       read_json(args.expected_wires) if args.expected_wires else None,
                       args.project_follow_style, args.align_group)
        result["alignment_groups_checked"] = len(args.align_group)
        if args.drawing:
            if args.drawing.suffix.casefold() != ".wirdoc" or not args.drawing.stat().st_size:
                raise ValueError("expected a saved nonempty WirDoc")
            expected_hash = sha256(args.drawing.read_bytes()).hexdigest()
            result["drawing_sha256"] = expected_hash
            recorded = data.get("DrawingSHA256")
            if not isinstance(recorded, str) or not re.fullmatch("[0-9A-Fa-f]{64}", recorded):
                result["gaps"] = [{"issue": "missing_export_drawing_hash"}]
                if not result["issues"]:
                    result["status"] = "needs_evidence"
            elif recorded.lower() != expected_hash:
                result["issues"].append({"issue": "stale_label_export"})
                result["status"] = "fail"
            else:
                try:
                    crosscheck_saved(data, result, args.drawing, args.legacy_encoding or "ascii")
                except (OSError, ValueError, LookupError, ImportError, OverflowError, struct.error) as exc:
                    result.setdefault("gaps", []).append({"issue": "saved_readback_unavailable", "reason": str(exc)})
                    result["status"] = "fail" if result["issues"] else "needs_evidence"
    except (OSError, ValueError, RecursionError, OverflowError) as exc:
        print(json.dumps({"status": "needs_evidence", "reason": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return {"pass": 0, "fail": 1, "needs_evidence": 2}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
