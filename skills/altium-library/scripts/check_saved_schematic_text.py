"""Check the Unicode and legacy text for selected saved SchDoc instances."""

import argparse
import json
from pathlib import Path
import struct

import olefile

from check_library_update import compatibility_problems, get_text


def text_records(data):
    offset = 0
    index = -1
    while offset < len(data):
        header, = struct.unpack_from("<I", data, offset)
        end = offset + 4 + (header & 0xFFFFFF)
        if end > len(data):
            raise ValueError("truncated schematic record")
        if header >> 24 == 0 and data[offset + 4:end].startswith(b"|"):
            record = {}
            duplicate_keys = set()
            for token in data[offset + 4:end].rstrip(b"\0").split(b"|"):
                name, eq, value = token.partition(b"=")
                if eq:
                    key = name.decode("ascii").upper()
                    if key in record:
                        duplicate_keys.add(key)
                    record[key] = value
            yield index, record, duplicate_keys
        offset = end
        index += 1


def pin_inventory(records):
    owners = {str(index).encode("ascii"): uid for index, record, _ in records
              if record.get("RECORD") == b"1" and (uid := get_text(record, "UNIQUEID"))}
    pins = {}
    for _, record, duplicates in records:
        uid = owners.get(record.get("OWNERINDEX"))
        number = get_text(record, "DESIGNATOR") if record.get("RECORD") == b"2" else None
        if uid is None or number is None:
            continue
        key = (uid, number, record.get("OWNERPARTID", b"1"), record.get("OWNERPARTDISPLAYMODE", b"0"))
        if key in pins:
            raise ValueError(f"ambiguous pin identity: {key}")
        pins[key] = record, duplicates
    return set(owners.values()), pins


def preserve_pin_text(before, after, plan):
    prior_owners, prior = pin_inventory(before)
    new_owners, new = pin_inventory(after)
    problems = []
    persistent = prior_owners & new_owners
    for key in sorted(prior.keys() | new.keys()):
        uid, number, _, _ = key
        if uid not in persistent:
            continue
        expected = plan["parts"].get(uid, {}).get("pins", {}).get(number, {})
        if key not in prior or key not in new:
            if not expected:
                problems.append(f"{uid} pin {number}: undeclared pin addition or removal")
            continue
        for name in ("NAME", "DESCRIPTION"):
            if name in expected:
                continue
            old_record, old_duplicates = prior[key]
            new_record, new_duplicates = new[key]
            for field in (name, "%UTF8%" + name):
                if old_record.get(field) != new_record.get(field) or field in new_duplicates - old_duplicates:
                    problems.append(f"{uid} pin {number} {field}: undeclared text change")
    return problems


def verify(path, plan, baseline=None, *, records=None):
    encoding = plan["legacy_encoding"]
    if records is None:
        with olefile.OleFileIO(path) as document:
            records = list(text_records(document.openstream("FileHeader").read()))
    components = {}
    params = {}
    model_lists = {}
    models = {}
    for index, record, duplicates in records:
        kind = record.get("RECORD")
        owner = record.get("OWNERINDEX")
        if kind == b"1":
            uid = get_text(record, "UNIQUEID")
            if uid in plan["parts"]:
                if uid in components:
                    raise ValueError(f"multiple component records for {uid}")
                components[uid] = (str(index).encode("ascii"), record, duplicates)
        elif kind == b"41":
            params.setdefault(owner, []).append((record, duplicates))
        elif kind == b"44":
            model_lists[str(index).encode("ascii")] = owner
        elif kind == b"45":
            models.setdefault(owner, []).append((record, duplicates))
    problems = []
    _, pins = pin_inventory(records) if baseline or any(p.get("pins") for p in plan["parts"].values()) else (set(), {})
    schema_fields = plan.get("document_fields", {})
    if schema_fields:
        properties = [(r, d) for _, r, d in records if r.get("RECORD") == b"31"]
        if len(properties) != 1:
            problems.append("expected exactly one document properties record")
        else:
            for key, value in schema_fields.items():
                for reason in record_problems(*properties[0], key, value, encoding):
                    problems.append(f"document {key}: {reason}")
    for uid, wanted in plan["parts"].items():
        if uid not in components:
            problems.append(f"{uid}: component missing")
            continue
        index, part, duplicates = components[uid]
        for field, value in wanted.get("component_fields", {}).items():
            for reason in record_problems(part, duplicates, field, value, encoding):
                problems.append(f"{uid} {field}: {reason}")

        for name, value in wanted.get("parameters", {}).items():
            found = [(r,d) for r,d in params.get(index, []) if get_text(r, "NAME") == name]
            if len(found) != 1:
                problems.append(f"{uid} {name}: expected one parameter")
                continue
            for reason in record_problems(*found[0], "TEXT", value, encoding):
                problems.append(f"{uid} {name}: {reason}")

        for number, expected_fields in wanted.get("pins", {}).items():
            found = [value for key, value in pins.items() if key[:2] == (uid, number)]
            if len(found) != 1:
                problems.append(f"{uid} pin {number}: expected one pin record")
                continue
            for field, value in expected_fields.items():
                for reason in record_problems(*found[0], field, value, encoding):
                    problems.append(f"{uid} pin {number} {field}: {reason}")

        bindings = [r for key, owner in model_lists.items() if owner == index for r in models.get(key, [])]
        for model, expected_fields in wanted.get("model_fields", {}).items():
            found = [(r,d) for r,d in bindings if get_text(r, "MODELNAME") == model]
            if len(found) != 1:
                problems.append(f"{uid} {model}: expected one model")
                continue
            for field, value in expected_fields.items():
                for reason in record_problems(*found[0], field, value, encoding):
                    problems.append(f"{uid} {model} {field}: {reason}")
    if baseline:
        with olefile.OleFileIO(baseline) as document:
            before = list(text_records(document.openstream("FileHeader").read()))
        problems.extend(preserve_pin_text(before, records, plan))
    return problems


def record_problems(record, duplicates, field, value, encoding):
    problems = compatibility_problems(record, field, value, encoding)
    if field in duplicates or "%UTF8%" + field in duplicates:
        problems.append("duplicate text storage fields")
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("schematic", type=Path)
    parser.add_argument("plan", type=Path)
    parser.add_argument("--preserve-pin-text-from", type=Path)
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text(encoding="utf-8-sig"))
    problems = verify(args.schematic, plan, args.preserve_pin_text_from)
    print(json.dumps({"checked_parts": len(plan["parts"]), "problems": problems}, ensure_ascii=False))
    return int(bool(problems))


if __name__ == "__main__":
    raise SystemExit(main())
