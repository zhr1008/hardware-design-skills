"""Read back exact text and working footprint links from a saved IntLib."""

import argparse
from functools import cache
from pathlib import Path, PureWindowsPath
import json
import re
import struct
from tempfile import TemporaryDirectory

import olefile
from altium_monkey import AltiumIntLib, AltiumPcbLib, AltiumSchPin

from check_library_update import digest, fields
from check_saved_schematic_text import text_records


def read_text(record, key, codec):
    legacy = record.get(key)
    wide = record.get("%UTF8%" + key)
    if wide is None:
        return legacy.decode(codec) if legacy is not None else None
    value = wide.decode("utf-8-sig")
    if legacy != value.encode(codec):
        raise ValueError(f"{key}: Unicode and {codec} fields differ")
    return value


def read_symbol(path, storage, name, codec, footprint, pcb_path):
    with olefile.OleFileIO(path) as library:
        header = fields(library.openstream("FileHeader").read())
        data = library.openstream([storage, "Data"]).read()
    keys = [key[6:] for key in header if re.fullmatch(r"LIBREF[0-9]+", key)
            and read_text(header, key, codec) == name]
    if len(keys) != 1:
        raise ValueError(f"expected one exact SchLib index entry, found {len(keys)}")
    indexed = read_text(header, "COMPDESCR" + keys[0], codec)
    description = None
    parameters = {}
    active_footprints = []
    for _, record, duplicates in text_records(data):
        kind = record.get("RECORD")
        if kind not in (b"1", b"34", b"41", b"45"):
            continue
        if duplicates:
            raise ValueError(f"duplicate text fields: {sorted(duplicates)}")
        if kind == b"1":
            if read_text(record, "LIBREFERENCE", codec) != name:
                raise ValueError("symbol storage identity differs")
            description = read_text(record, "COMPONENTDESCRIPTION", codec)
            for key in ("LIBRARYPATH", "SOURCELIBRARYNAME", "DESIGNITEMID"):
                read_text(record, key, codec)
        elif kind in (b"34", b"41"):
            key = read_text(record, "NAME", codec) if kind == b"41" else "Designator"
            if key is None or key in parameters:
                raise ValueError(f"missing or duplicate parameter name: {key}")
            parameters[key] = read_text(record, "TEXT", codec)
        elif record.get("MODELTYPE", b"").upper() == b"PCBLIB" and record.get("ISCURRENT") == b"T":
            model = read_text(record, "MODELNAME", codec)
            library = read_text(record, "MODELDATAFILEENTITY0", codec)
            location = read_text(record, "MODELDATAFILE0", codec)
            # These files store either the chosen library name or just the model entity.
            # The IntLib catalog and embedded PCB stream must resolve either form.
            if library not in {model, pcb_path.name} or (location and Path(location).resolve() != pcb_path.resolve()):
                raise ValueError(f"symbol footprint library differs: {library!r} {location!r}")
            active_footprints.append(model)
    if description is None or indexed != description:
        raise ValueError("SchLib index and symbol descriptions differ")
    if active_footprints != [footprint]:
        raise ValueError(f"active symbol footprint differs: {active_footprints}")
    pin_names = []
    offset = 0
    while offset < len(data):
        header, = struct.unpack_from("<I", data, offset)
        end = offset + 4 + (header & 0xFFFFFF)
        if end > len(data):
            raise ValueError("truncated symbol data")
        value = data[offset + 4:end]
        if header >> 24 == 1 and value[0] == 2:
            pin = AltiumSchPin()
            pin.parse_from_record({"__BINARY_RECORD__": True, "__BINARY_DATA__": value})
            pin_names.append(pin.designator)
        offset = end
    return description, parameters, sorted(pin_names)


@cache
def pcb_footprints(path):
    objects = AltiumPcbLib.from_file(path).footprints
    result = {o.name: o for o in objects}
    if len(result) != len(objects):
        raise ValueError(f"duplicate saved footprints in {path}")
    return result


def pad_signature(path, name):
    fp = pcb_footprints(path).get(name)
    if fp is None:
        raise ValueError(f"footprint {name!r} absent in {path.name}")
    with olefile.OleFileIO(path) as library:
        if not library.exists([name, "Data"]):
            raise ValueError(f"footprint Data stream absent in {path.name}: {name}")
    return sorted((pad.designator, tuple(pad.pad_center_mils()), pad.hole_size) for pad in fp.pads)


def verify(path, plan, scratch=None):
    codec = plan["legacy_encoding"]
    targets = {target["name"]: target for target in plan["targets"]}
    if not targets or len(targets) != len(plan["targets"]):
        raise ValueError("expected nonempty and unique target names")
    result = {"file": str(path.resolve()), "sha256": digest(path), "targets": len(targets),
              "catalog_count": 0, "verified": [], "problems": []}
    with TemporaryDirectory(prefix="intlib-readback-", dir=scratch) as tmp, AltiumIntLib(path) as integrated:
        indexed = {item.name: item for item in integrated.components}
        if len(indexed) != len(integrated.components):
            raise ValueError("duplicate IntLib catalog names")
        result["catalog_count"] = len(indexed)
        extracted = {}

        def unpack(virtual_path, file_kind):
            parts = PureWindowsPath(virtual_path.removeprefix(":\\")).parts
            if len(parts) != 2 or parts[0].casefold() != file_kind or Path(parts[1]).suffix.casefold() != "." + file_kind:
                raise ValueError(f"invalid embedded {file_kind} stream: {virtual_path}")
            stream = "/".join(parts)
            if stream not in extracted:
                dest = Path(tmp).joinpath(*parts)
                dest.parent.mkdir(exist_ok=True)
                dest.write_bytes(integrated.read_stream(stream, decompress=True))
                extracted[stream] = dest
            return extracted[stream]

        for name, target in targets.items():
            try:
                schematic = Path(target["schematic_library"])
                pcb = Path(target["footprint_library"])
                expected = target["footprint"]
                storage = target.get("storage", name)
                part = indexed[name]
                catalog_text = part.description.encode("latin1").decode(codec)
                if catalog_text != target["description"]:
                    raise ValueError("IntLib cross-reference description differs from trusted text")
                models = [m for m in part.models if m.model_type.upper() == "PCBLIB"]
                if len(models) != 1 or models[0].name != expected or not models[0].virtual_path:
                    raise ValueError(f"IntLib model reference differs from expected footprint {expected}")
                model = models[0]
                if PureWindowsPath(model.source_path.encode("latin1").decode(codec)).name != pcb.name:
                    raise ValueError("IntLib cross-reference PCB library name differs")
                embedded_schematic = unpack(part.virtual_path, "schlib")
                embedded_pcb = unpack(model.virtual_path, "pcblib")
                source_style = read_symbol(schematic, storage, name, codec, expected, pcb)
                embedded_style = read_symbol(embedded_schematic, storage, name, codec, expected, pcb)
                description, parameters, pins = embedded_style
                if description != target["description"]:
                    raise ValueError("embedded symbol description differs from trusted text")
                if source_style != embedded_style:
                    raise ValueError("embedded text, parameters or pin IDs differ from formal source")
                for key, value in target.get("parameters", {}).items():
                    if parameters.get(key) != value:
                        raise ValueError(f"{key}: differs from trusted parameter")
                pads = pad_signature(embedded_pcb, expected)
                if pads != pad_signature(pcb, expected):
                    raise ValueError("embedded pads differ from formal PCB footprint")
                if not pins or sorted({p[0] for p in pads}) != sorted(set(pins)):
                    raise ValueError("embedded pads do not match symbol pin IDs")
                result["verified"].append({"name": name, "parameters_checked": len(parameters),
                                           "footprint": expected, "pins": pins, "pads": [p[0] for p in pads],
                                           "embedded_model": model.virtual_path})
            except (KeyError, ValueError, OSError, TypeError, struct.error) as error:
                result["problems"].append({"name": name, "problem": str(error)})
        # Release per-file geometry before TemporaryDirectory removes the extracted libraries.
        pcb_footprints.cache_clear()
    if digest(path) != result["sha256"]:
        result["problems"].append({"problem": "IntLib changed during readback"})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("intlib", type=Path)
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--scratch", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text(encoding="utf-8-sig"))
    result = verify(args.intlib, plan, args.scratch)
    rendered = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(rendered, encoding="utf8")
        print(f"{len(result['verified'])}/{result['targets']} verified, {len(result['problems'])} rejected")
    else:
        print(rendered, end="")
    return int(bool(result["problems"]))


if __name__ == "__main__":
    raise SystemExit(main())
