"""Check an Altium library candidate against its baseline and declared edit plan."""

import argparse
from hashlib import file_digest
import json
from pathlib import Path
import re
import struct


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def fields(data):
    size = struct.unpack_from("<I", data)[0]
    record = data[4:4 + size]
    if len(record) != size or not record.startswith(b"|") or not record.endswith(b"\x00"):
        raise ValueError("expected a length-prefixed Altium parameter record")
    result = {}
    for entry in record.rstrip(b"\x00").split(b"|"):
        if b"=" in entry:
            key, value = entry.split(b"=", 1)
            key = key.decode("ascii").upper()
            if key in result:
                raise ValueError(f"ambiguous Altium parameter: {key}")
            result[key] = value
    return result


def get_text(record, key):
    if "%UTF8%" + key in record:
        return record["%UTF8%" + key].decode("utf-8")
    if "UNICODE__" + key in record:
        units = record["UNICODE__" + key].decode("ascii").split(",")
        return b"".join(struct.pack("<H", int(unit)) for unit in units).decode("utf-16-le")
    if key in record:
        return record[key].decode("cp1252")
    return None


def symbol_text_records(data, expected, read_designator=False):
    result = {}
    offset = 0
    while offset < len(data):
        header = struct.unpack_from("<I", data, offset)[0]
        end = offset + 4 + (header & 0xFFFFFF)
        if end > len(data):
            raise ValueError("truncated SchLib symbol record")
        if header >> 24 == 0:
            payload = data[offset + 4:end]
            if payload.startswith(b"|RECORD=41|"):
                record = fields(data[offset:end])
                name = get_text(record, "NAME")
                if name in expected:
                    if name in result:
                        raise ValueError(f"ambiguous SchLib parameter: {name}")
                    result[name] = record
            elif read_designator and payload.startswith(b"|RECORD=34|"):
                if None in result:
                    raise ValueError("ambiguous SchLib designator")
                result[None] = fields(data[offset:end])
        offset = end
    return result


def compatibility_problems(record, key, value, encoding, unicode_prefix="%UTF8%"):
    problems = []
    if not value.isascii() and unicode_prefix + key not in record:
        problems.append("Unicode field missing")
    if get_text(record, key) != value:
        problems.append("Unicode value differs")
    try:
        if record.get(key) != value.encode(encoding):
            problems.append(f"{encoding} compatibility value differs")
    except UnicodeEncodeError:
        problems.append(f"text cannot be represented as {encoding}")
    return problems


def pcb_toc_description(data, name, encoding):
    result = []
    offset = 0
    prefix = b"Name=" + name.encode(encoding) + b"|"
    while offset < len(data):
        size = struct.unpack_from("<I", data, offset)[0]
        offset += 4
        end = offset + size
        if end > len(data):
            raise ValueError("truncated PCB footprint index record")
        for line in data[offset:end].rstrip(b"\0").splitlines():
            if line.startswith(prefix) and b"|Description=" in line:
                result.append(line.split(b"|Description=", 1)[1])
        offset = end
    return result


def inventory(path, ole):
    if path.suffix.casefold() == ".pcblib":
        from altium_monkey import AltiumPcbLib
        names = [footprint.name for footprint in AltiumPcbLib.from_file(path).footprints]
        result = {name.casefold(): (name,) for name in names}
        if len(result) != len(names):
            raise ValueError("duplicate PCB footprint names")
        return result
    header = fields(ole.openstream("FileHeader").read())
    count = int(header["COMPCOUNT"])
    index = {int(key[6:]) for key in header if re.fullmatch(r"LIBREF\d+", key)}
    if index != set(range(count)):
        raise ValueError("SchLib FileHeader LibRef index differs from CompCount")
    result = {}
    for i in range(count):
        name = get_text(header, f"LIBREF{i}")
        if not name or name.casefold() in result:
            raise ValueError("missing or duplicate SchLib LibRef")
        result[name.casefold()] = (
            name, get_text(header, f"COMPDESCR{i}"), get_text(header, f"PARTCOUNT{i}"),
        )
    return result


def verify(baseline, candidate, plan):
    import olefile

    suffix = baseline.suffix.casefold()
    if (suffix not in {".schlib", ".pcblib"} or suffix != candidate.suffix.casefold()
            or baseline.samefile(candidate)):
        raise ValueError("supply distinct baseline and candidate files of the same library type")
    targets = plan["targets"]
    allowed = plan.get("allowed_stream_changes", [])
    legacy_encoding = plan.get("legacy_encoding")
    if legacy_encoding is not None and (not isinstance(legacy_encoding, str) or not legacy_encoding):
        raise ValueError("legacy_encoding must be a codec name")
    if (not isinstance(targets, list) or not targets or not isinstance(allowed, list)
            or any(not isinstance(path, str) or not path or any(not item for item in path.split("/"))
                   for path in allowed)):
        raise ValueError("expected targets and exact allowed_stream_changes paths")
    allowed = {tuple(part.casefold() for part in path.split("/")) for path in allowed}
    before_hash, after_hash = digest(baseline), digest(candidate)
    problems = []
    names, storages = set(), set()
    with olefile.OleFileIO(baseline) as old, olefile.OleFileIO(candidate) as new:
        old_items, new_items = inventory(baseline, old), inventory(candidate, new)
        old_streams = {tuple(part.casefold() for part in path): path for path in old.listdir()}
        new_streams = {tuple(part.casefold() for part in path): path for path in new.listdir()}
        preserved = 0
        for key in sorted(old_streams.keys() | new_streams.keys()):
            if key in old_streams and key not in new_streams:
                problems.append("baseline stream removed: " + "/".join(key))
                continue
            if key in old_streams and key in new_streams:
                same = old.openstream(old_streams[key]).read() == new.openstream(new_streams[key]).read()
                preserved += int(same)
                if same:
                    continue
            if key not in allowed:
                problems.append("undeclared stream change: " + "/".join(key))
        for target in targets:
            name, storage, expected = (target[key] for key in ("name", "storage", "description"))
            if not all(isinstance(value, str) and value.strip() for value in (name, storage, expected)):
                raise ValueError("targets require nonempty name, storage and description")
            key, storage_key = name.casefold(), storage.casefold()
            if key in names or storage_key in storages:
                raise ValueError("duplicate target name or storage")
            names.add(key)
            storages.add(storage_key)
            if (len(storage.encode("utf-16-le")) // 2 > 31
                    or any(char in '\\/!:\x00*?' or ord(char) < 32 for char in storage)):
                problems.append(f"{name}: invalid internal storage key: {storage}")
                continue
            entry = new_items.get(key)
            if not entry or entry[0] != name:
                problems.append(f"{name}: exact name missing in saved index")
                continue
            sch = suffix == ".schlib"
            if sch and entry[1] != expected:
                problems.append(f"{name}: SchLib index description differs")
            if sch and legacy_encoding:
                header = fields(new.openstream("FileHeader").read())
                index, = [k[6:] for k in header if re.fullmatch(r"LIBREF\d+", k)
                          and get_text(header,k) == name]
                for reason in compatibility_problems(header,"COMPDESCR"+index,expected,legacy_encoding):
                    problems.append(f"{name}: index description {reason}")
            stream = new_streams.get((storage_key, "data" if sch else "parameters"))
            if not stream:
                problems.append(f"{name}: missing stream at declared storage: {storage}")
                continue
            data = new.openstream(stream).read()
            record = fields(data)
            if get_text(record, "LIBREFERENCE" if sch else "PATTERN") != name:
                problems.append(f"{name}: storage record identity differs")
            if get_text(record, "COMPONENTDESCRIPTION" if sch else "DESCRIPTION") != expected:
                problems.append(f"{name}: saved description differs")
            if legacy_encoding:
                key_name = "COMPONENTDESCRIPTION" if sch else "DESCRIPTION"
                prefix = "%UTF8%" if sch else "UNICODE__"
                for reason in compatibility_problems(record,key_name,expected,legacy_encoding,prefix):
                    problems.append(f"{name}: description {reason}")
                if not sch:
                    toc = "Library/ComponentParamsTOC/Data"
                    if (not new.exists(toc)
                            or pcb_toc_description(new.openstream(toc).read(),name,legacy_encoding)
                            != [expected.encode(legacy_encoding)]):
                        problems.append(f"{name}: footprint index description differs")
            if not sch and (storage_key, "data") not in new_streams:
                problems.append(f"{name}: missing footprint Data stream")
            if "parameters" in target or "manual_text" in target:
                expected_params = target.get("parameters", {})
                if (not sch or not isinstance(expected_params, dict)
                        or any(not key or not isinstance(value, str) for key, value in expected_params.items())):
                    raise ValueError("target parameters require a SchLib object with text values")
                manual = target.get("manual_text", {})
                if not isinstance(manual, dict) or manual.keys() - {"designator", "parameters"}:
                    raise ValueError("manual_text requires a designator flag or parameter names")
                designator = manual.get("designator", False)
                manual_params = manual.get("parameters", [])
                if (type(designator) is not bool or not isinstance(manual_params, list)
                        or any(not isinstance(parameter, str) or not parameter for parameter in manual_params)
                        or len(set(manual_params)) != len(manual_params)):
                    raise ValueError("manual_text requires a boolean designator and unique parameter names")
                saved_params = symbol_text_records(data, set(expected_params) | set(manual_params), designator)
                for parameter, value in expected_params.items():
                    saved = saved_params.get(parameter)
                    if saved is None or get_text(saved,"TEXT") != value:
                        problems.append(f"{name}: saved parameter differs: {parameter}")
                    if legacy_encoding and saved:
                        for reason in compatibility_problems(saved, "TEXT", value, legacy_encoding):
                            problems.append(f"{name}: parameter {parameter}: {reason}")
                if designator and saved_params.get(None, {}).get("OVERRIDENOTAUTOPOSITION") != b"T":
                    problems.append(f"{name}: designator OverrideNotAutoPosition is not T")
                for parameter in manual_params:
                    if saved_params.get(parameter, {}).get("NOTAUTOPOSITION") != b"T":
                        problems.append(f"{name}: parameter {parameter} NotAutoPosition is not T")
        if old_items.keys() - new_items.keys():
            problems.append("baseline entries removed: " + ", ".join(sorted(old_items.keys() - new_items.keys())))
        for key in sorted((old_items.keys() | new_items.keys()) - names):
            if old_items.get(key) != new_items.get(key):
                problems.append(f"undeclared indexed entry change: {key}")
    if digest(baseline) != before_hash or digest(candidate) != after_hash:
        problems.append("library changed during check")
    return {
        "status": "blocked" if problems else "offline_verified",
        "baseline_sha256": before_hash,
        "candidate_sha256": after_hash,
        "baseline_entries": len(old_items),
        "candidate_entries": len(new_items),
        "preserved_streams": preserved,
        "problems": problems,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--plan", required=True, type=Path)
    args = parser.parse_args()
    try:
        result = verify(args.baseline, args.candidate, json.loads(args.plan.read_text(encoding="utf-8-sig")))
    except (ImportError, KeyError, OSError, RuntimeError, TypeError, ValueError, struct.error) as error:
        parser.error(f"cannot verify saved library update: {error}")
    print(json.dumps(result, ensure_ascii=False))
    return int(bool(result["problems"]))


if __name__ == "__main__":
    raise SystemExit(main())
