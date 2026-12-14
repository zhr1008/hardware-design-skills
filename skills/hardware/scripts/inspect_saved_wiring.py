"""Read wire endpoints, junctions and wire fields from a saved binary Altium WirDoc."""
import argparse
import codecs
import hashlib
import io
import json
import struct
import sys
from collections import Counter, defaultdict
from pathlib import Path

from check_wiring_labels import read_json


WIRE_FIELDS = ("Comment", "Gauge", "Number", "Include Cut", "Skip Smart Numbering")
FOLLOW_FIELDS = {"Number": "Wire Preset Designator Follow", "Gauge": "Wire Preset Gauge Follow"}


def value(record, key, encoding):
    if "%UTF8%" + key in record:
        return record["%UTF8%" + key].decode("utf-8")
    if "UNICODE__" + key in record:
        units = record["UNICODE__" + key].decode("ascii").split(",")
        return b"".join(struct.pack("<H", int(unit)) for unit in units).decode("utf-16-le")
    return record[key].decode(encoding) if key in record else None


def list_ids(record, count_key, item_prefix):
    keys = {k for k in record if k.startswith(item_prefix) and k[len(item_prefix):].isdigit()}
    n = int(record.get(count_key, b"0"))
    if n < 0 or n != len(keys):
        raise ValueError(f"incomplete {count_key} list")
    if any(item_prefix + str(i) not in keys for i in range(1, n + 1)):
        raise ValueError(f"non-contiguous {count_key} list")
    return [record[item_prefix + str(i)].decode("ascii") for i in range(1, n + 1)]


def drawing_geometry(wire, fields):
    # WirDoc integer positions are in 10 mil units. The fractional part is
    # already in 1/10000 mil. Keep them as integers, including negative values.
    def position(record, name):
        return int(record.get(name, b"0")) * 100000 + int(record.get(name + "_FRAC", b"0"))

    count = int(wire.get("LOCATIONCOUNT", b"0"))
    if count < 2 or count > len(wire):
        raise ValueError("missing or invalid WirDoc location count")
    result = {"Vertices": [{"X": position(wire, f"X{i}"), "Y": position(wire, f"Y{i}")}
                            for i in range(1, count + 1)]}
    for name, key in (("Number", "Designator"), ("Gauge", "Gauge")):
        record = fields.get(key)
        if record is None:
            continue
        hidden = record.get("ISHIDDEN", b"F")
        if hidden not in (b"T", b"F"):
            raise ValueError(f"unknown WirDoc visibility for {key}")
        result[name] = {"X": position(record, "LOCATION.X"), "Y": position(record, "LOCATION.Y"),
                        "Orientation": int(record.get("ORIENTATION", b"0")), "Hidden": hidden == b"T"}
    return result


def inspect_records(rows, encoding="ascii", *, geometry=False):
    if not rows or rows[0][1].get("HEADER") != b"Altium Designer - Harness Wiring Diagram Binary File Version 1.0":
        raise ValueError("unsupported or missing Harness Wiring Diagram binary header")
    errors, gaps = [], []
    objects, indexed, params = {}, {}, defaultdict(dict)
    for index, obj, duplicates in rows:
        kind = obj.get("RECORD")
        indexed[str(index)] = obj
        if kind is None:
            continue
        uid = value(obj, "UNIQUEID", "ascii")
        if duplicates and kind in (b"34", b"41", b"106", b"107", b"108", b"113", b"130"):
            errors.append({"issue": "duplicate_record_fields", "index": index, "fields": sorted(duplicates)})
        if uid:
            if uid in objects:
                errors.append({"issue": "duplicate_uid", "uid": uid})
            objects[uid] = (index, obj)
        elif kind == b"107":
            errors.append({"issue": "wire_missing_uid", "index": index})
        elif kind in (b"108", b"113") and (obj.get("CONNECTEDOBJECTUNIQUEID") or any(
                k.startswith("CONNECTEDWIREUNIQUEID") for k in obj)):
            errors.append({"issue": "connected_point_missing_uid", "index": index})
        if kind in (b"34", b"41"):
            name = value(obj, "NAME", encoding)
            if name not in (*WIRE_FIELDS, "Designator") and not (geometry and name in FOLLOW_FIELDS.values()):
                continue
            owner = value(obj, "OWNERINDEX", "ascii")
            if name in params[owner]:
                errors.append({"issue": "ambiguous_parameter", "owner_index": owner, "name": name})
            params[owner][name] = obj

    def param(owner, name):
        return value(params.get(str(owner), {}).get(name, {}), "TEXT", encoding)

    visited = set()

    def point(ref, wire_uid, inline=False):
        if not ref:
            return {"kind": "unassigned", "uid": None}
        if ref not in objects:
            errors.append({"issue": "dangling_object_reference", "wire": wire_uid, "target": ref})
            return {"kind": "missing", "uid": ref}
        _, rec = objects[ref]
        kind = value(rec, "RECORD", "ascii")
        p = {"uid": ref, "record_type": kind}
        if kind in ("108", "113"):
            visited.add(ref)
            members = list_ids(rec, "CONNECTEDWIRESUNIQUEIDSCOUNT", "CONNECTEDWIREUNIQUEID")
            foreign = [i for i in members if i not in objects or objects[i][1].get("RECORD") != b"107"]
            if foreign or len(set(members)) != len(members):
                errors.append({"issue": "invalid_connected_wire_list", "point": ref, "unknown": foreign})
            for member in members:
                if member in foreign:
                    continue
                peer = objects[member][1]
                peer_ends = [value(peer, f"ENDVERTEX{i}CONNECTEDOBJECTUNIQUEID", "ascii") for i in (1, 2)]
                if ref not in peer_ends:
                    errors.append({"issue": "member_does_not_terminate_at_point", "wire": member, "point": ref})
            if not inline and wire_uid not in members:
                errors.append({"issue": "missing_reverse_wire_reference", "wire": wire_uid, "point": ref})
        if kind == "113" and not inline:
            owner = value(rec, "OWNERINDEX", "ascii")
            device = indexed.get(owner, {})
            p.update(kind="pin", device_uid=value(device, "UNIQUEID", "ascii"),
                     device=param(owner, "Designator"), part=value(device, "LIBREFERENCE", encoding),
                     pin=value(rec, "DESIGNATOR", encoding), name=value(rec, "NAME", encoding))
            if device.get("RECORD") != b"106" or not p["device_uid"] or not p["pin"]:
                errors.append({"issue": "pin_owner_or_number_missing", "point": ref})
            elif not p["device"]:
                gaps.append({"issue": "device_designator_unavailable", "point": ref})
        elif kind == "108":
            host = value(rec, "CONNECTEDOBJECTUNIQUEID", "ascii")
            p.update(kind="junction", host=host, branches=sorted(members), style=value(rec, "STYLE", "ascii"))
            if inline and host != wire_uid:
                errors.append({"issue": "inline_host_mismatch", "wire": wire_uid, "point": ref})
            if host:
                host_rec = objects.get(host, (None, {}))[1]
                if host_rec.get("RECORD") != b"107" or ref not in list_ids(
                    host_rec, "CONNECTEDINLINESPLICESUNIQUEIDSCOUNT", "CONNECTEDINLINESPLICEUNIQUEID"
                ):
                    errors.append({"issue": "junction_host_not_reciprocal", "point": ref, "host": host})
        elif kind == "130" and not inline:
            p.update(kind="wire_break", text=value(rec, "TEXT", encoding))
            gaps.append({"issue": "wire_break_other_sheet_not_checked", "point": ref})
        else:
            p["kind"] = "unsupported"
            gaps.append({"issue": "unverified_point_type", "point": ref, "type": kind})
        return p

    wires, legacy = {}, {}
    for uid, (index, wire) in objects.items():
        if wire.get("RECORD") != b"107":
            continue
        ends = [point(value(wire, f"ENDVERTEX{i}CONNECTEDOBJECTUNIQUEID", "ascii"), uid) for i in (1, 2)]
        junctions = list_ids(wire, "CONNECTEDINLINESPLICESUNIQUEIDSCOUNT", "CONNECTEDINLINESPLICEUNIQUEID")
        if len(junctions) != len(set(junctions)):
            errors.append({"issue": "duplicate_inline_junction", "wire": uid})
        wires[uid] = {"ends": ends, "inline": [point(i, uid, inline=True) for i in sorted(junctions)]}
        if geometry:
            wires[uid]["geometry"] = drawing_geometry(wire, params.get(str(index), {}))
            wires[uid]["follow"] = {k: param(index, key) for k, key in FOLLOW_FIELDS.items()}
        legacy[uid] = {}
        for field in WIRE_FIELDS:
            name = "Designator" if field == "Number" else field
            raw = params.get(str(index), {}).get(name, {})
            wires[uid][field] = param(index, name)
            if "%UTF8%TEXT" in raw or "UNICODE__TEXT" in raw:
                legacy[uid][field] = raw.get("TEXT")
    # A stale pin or splice can still claim a wire even if the wire now
    # terminates elsewhere. Free unused pins with no references are valid.
    for ref, (_, obj) in objects.items():
        if ref in visited or obj.get("RECORD") not in (b"108", b"113"):
            continue
        for wire in list_ids(obj, "CONNECTEDWIRESUNIQUEIDSCOUNT", "CONNECTEDWIREUNIQUEID"):
            errors.append({"issue": "member_does_not_terminate_at_point", "wire": wire, "point": ref})
        if obj.get("RECORD") == b"108" and obj.get("CONNECTEDOBJECTUNIQUEID"):
            errors.append({"issue": "junction_host_not_reciprocal", "point": ref,
                           "host": value(obj, "CONNECTEDOBJECTUNIQUEID", "ascii")})
    if not wires:
        gaps.append({"issue": "no_supported_wire_records"})
    return wires, legacy, errors, gaps


def read_saved(path, encoding, *, geometry=False):
    # The same indexed, length-framed FileHeader reader as saved SchDoc text checks.
    shared = str(Path(__file__).resolve().parents[2] / "altium-library" / "scripts")
    if shared not in sys.path:
        sys.path.insert(0, shared)
    import olefile
    from check_saved_schematic_text import text_records

    data = path.read_bytes()
    with olefile.OleFileIO(io.BytesIO(data)) as doc:
        rows = list(text_records(doc.openstream("FileHeader").read()))
    return hashlib.sha256(data).hexdigest(), inspect_records(rows, encoding, geometry=geometry)


def compare(saved, baseline=None, expected=None, encoding="ascii"):
    wires, legacy, errors, gaps = saved
    errors, gaps = list(errors), list(gaps)
    if baseline is not None:
        previous, _, old_errors, old_gaps = baseline
        if old_errors or old_gaps:
            gaps.append({"issue": "baseline_incomplete", "details": old_errors + old_gaps})
        if previous.keys() != wires.keys():
            errors.append({"issue": "wire_set_changed", "missing": sorted(previous.keys() - wires.keys()),
                           "added": sorted(wires.keys() - previous.keys())})
        for uid in sorted(previous.keys() & wires.keys()):
            for key in ("ends", "inline"):
                if previous[uid][key] != wires[uid][key]:
                    errors.append({"issue": "frozen_connectivity_changed", "wire": uid, "field": key})
    if expected is not None:
        if not isinstance(expected, dict) or not expected:
            raise ValueError("expected-wires must be a non-empty object keyed by wire UID")
        for uid, fields in expected.items():
            if not isinstance(fields, dict) or not fields or not set(fields) <= {*WIRE_FIELDS, "Ends", "Inline"}:
                raise ValueError(f"{uid}: unknown or empty wire field plan")
            if uid not in wires:
                errors.append({"issue": "expected_wire_missing", "wire": uid})
                continue
            for field, wanted in fields.items():
                actual = wires[uid]
                if field in ("Ends", "Inline"):
                    if (not isinstance(wanted, list) or (field == "Ends" and len(wanted) != 2)
                            or not all(isinstance(v, str) or (v is None and field == "Ends") for v in wanted)):
                        raise ValueError(f"{uid}: {field} must list endpoint or junction UIDs")
                    got = [p["uid"] for p in actual[field.lower()]]
                    if field == "Inline":
                        wanted = sorted(wanted)
                else:
                    if wanted is not None and not isinstance(wanted, str):
                        raise ValueError(f"{uid}: {field} requires string or null")
                    got = actual[field]
                if got != wanted:
                    errors.append({"issue": "expected_field_mismatch", "wire": uid, "field": field})
                if field == "Gauge" and isinstance(wanted, str) and field in legacy[uid]:
                    accepted = set()
                    ascii_form = wanted.replace("²", "2")
                    if ascii_form.isascii():
                        accepted.add(ascii_form.encode("ascii"))
                    try:
                        accepted.add(wanted.encode(encoding))
                    except UnicodeEncodeError:
                        pass
                    if accepted and legacy[uid][field] not in accepted:
                        errors.append({"issue": "legacy_gauge_mismatch", "wire": uid})
    open_ends = []
    for uid, wire in wires.items():
        expected_ends = expected.get(uid, {}).get("Ends") if expected else None
        for index, end in enumerate(wire["ends"]):
            if end["kind"] == "unassigned":
                declared = expected_ends is not None and expected_ends[index] is None
                open_ends.append({"wire_uid": uid, "end": index + 1, "comment": wire["Comment"],
                                  "disposition": "explicit_open" if declared else "needs_disposition"})
    endpoint_state = "no_unassigned_observed"
    if open_ends:
        endpoint_state = ("open_ends_need_disposition" if any(p["disposition"] == "needs_disposition"
                                                             for p in open_ends) else "all_open_ends_declared")
    status = "fail" if errors else "needs_evidence" if gaps else "pass"
    return {"status": status, "scope": "saved_wire_records", "wire_count": len(wires), "wires": wires,
            "end_types": dict(Counter(p["kind"] for w in wires.values() for p in w["ends"])),
            "inline_junctions": sum(len(w["inline"]) for w in wires.values()), "issues": errors, "gaps": gaps,
            "endpoint_review": {"open_end_status": endpoint_state, "open_ends": open_ends}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("drawing", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--expected-wires", type=Path)
    parser.add_argument("--legacy-encoding", default="ascii", help="Encoding of legacy-only text (e.g. gbk)")
    parser.add_argument("--summary", action="store_true", help="Omit per-wire inventory from stdout")
    parser.add_argument("--require-open-end-plan", action="store_true",
                        help="Require an explicit endpoint and cut decision for each open end")
    args = parser.parse_args()
    try:
        codecs.lookup(args.legacy_encoding)
        digest, saved = read_saved(args.drawing, args.legacy_encoding)
        before_digest, before = read_saved(args.baseline, args.legacy_encoding) if args.baseline else (None, None)
        plan = read_json(args.expected_wires) if args.expected_wires else None
        result = compare(saved, before, plan, args.legacy_encoding)
        if args.require_open_end_plan:
            for point in result["endpoint_review"]["open_ends"]:
                uid = point["wire_uid"]
                cut = (plan or {}).get(uid, {}).get("Include Cut")
                if point["disposition"] != "explicit_open" or cut not in ("Yes", "No"):
                    result["gaps"].append({"issue": "open_end_plan_missing",
                                           "wire": uid, "end": point["end"]})
            if result["gaps"] and not result["issues"]:
                result["status"] = "needs_evidence"
        result.update(sha256=digest, baseline_sha256=before_digest,
                      compared_expected_fields=sum(map(len, plan.values())) if plan else 0)
        if args.summary:
            result.pop("wires")
    except (OSError, ValueError, LookupError, ImportError, struct.error, OverflowError) as exc:
        result = {"status": "needs_evidence", "reason": str(exc)}
    print(json.dumps(result, ensure_ascii=False))
    return {"pass": 0, "fail": 1, "needs_evidence": 2}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
