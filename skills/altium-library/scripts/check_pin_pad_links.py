"""Check one current footprint per symbol, including independently specified pin maps."""

import argparse
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
import re
import zlib


STEP_REAL = rb"([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:E[+-]?[0-9]+)?)"
STEP_RGB = re.compile(rb"\s*'[^']*'\s*,\s*" + rb"\s*,\s*".join([STEP_REAL] * 3) + rb"\s*")
STEP_ENTITY = re.compile(rb"(?:\A|(?<=;))\s*#(\d+)\s*=\s*([A-Z0-9_]+)\s*\(([^;]*)\)\s*;", re.I)
STEP_LITERAL = re.compile(rb"'(?:''|[^'])*'|/\*.*?\*/", re.S)
STEP_REF = re.compile(rb"#(\d+)")
STEP_ITEM = re.compile(rb"\s*'[^']*'\s*,\s*\(([^()]*)\)\s*,\s*#(\d+)\s*")
STEP_OVERRIDE = re.compile(rb"\s*'[^']*'\s*,\s*\(([^()]*)\)\s*,\s*#(\d+)\s*,\s*#(\d+)\s*")
FACE_TYPES = {b"ADVANCED_FACE", b"FACE_SURFACE", b"FACE"}
NAMED_RGB = {
    b"black": (0, 0, 0), b"white": (1, 1, 1), b"red": (1, 0, 0),
    b"green": (0, 1, 0), b"blue": (0, 0, 1), b"yellow": (1, 1, 0),
    b"magenta": (1, 0, 1), b"cyan": (0, 1, 1),
}

# Match the common AP214/AP242 B-rep surface-fill path. Edge colours, text,
# construction geometry and orphan presentation records cannot close this check.
SURFACE_PATH = (
    b"PRESENTATION_STYLE_ASSIGNMENT", b"SURFACE_STYLE_USAGE", b"SURFACE_SIDE_STYLE",
    b"SURFACE_STYLE_FILL_AREA", b"FILL_AREA_STYLE", b"FILL_AREA_STYLE_COLOUR",
)
SHAPES = {
    b"MANIFOLD_SOLID_BREP", b"FACETED_BREP", b"BREP_WITH_VOIDS", b"SHELL_BASED_SURFACE_MODEL",
    b"OPEN_SHELL", b"CLOSED_SHELL", b"ORIENTED_CLOSED_SHELL", b"ORIENTED_OPEN_SHELL",
    b"ADVANCED_FACE", b"FACE_SURFACE", b"FACE",
}
PRESENTATION = b"MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION"


def shape_rep(kind):
    return kind == b"SHAPE_REPRESENTATION" or kind.endswith(b"_SHAPE_REPRESENTATION")


def masked_literal(match):
    token = match[0]
    if token.startswith(b"/*"):
        return b" "
    # References or semicolons inside quoted product/geometry names are data.
    return token if token[1:-1].lower() in NAMED_RGB else b"''"


def step_color_count(payload, include_predefined=False):
    return len(step_surface_palette(payload, include_predefined))


def step_surface_palette(payload, include_predefined=True):
    """Return colours on reachable, styled faces, not a viewer or material verdict."""
    return step_surface_appearance(payload, include_predefined)[0]


def step_surface_appearance(payload, include_predefined=True):
    """Return visible colours and coverage of supported STEP face definitions."""
    entities = {}
    geometry_roots = []
    representations = {}
    presentation_items = set()
    masked = STEP_LITERAL.sub(masked_literal, payload)
    for record in STEP_ENTITY.finditer(masked):
        key, kind, args = record.groups()
        kind = kind.upper()
        if kind == b"SHAPE_DEFINITION_REPRESENTATION":
            refs = STEP_REF.findall(args)
            if len(refs) == 2:
                geometry_roots.append(refs[1])
        elif kind == b"SHAPE_REPRESENTATION_RELATIONSHIP":
            # Some exporters keep product axes and their solid B-rep in
            # separate representations. Only follow the explicit forward edge.
            relation = re.fullmatch(rb"\s*'[^']*'\s*,\s*(?:'[^']*'|\$)\s*,\s*#(\d+)\s*,\s*#(\d+)\s*", args)
            if relation:
                representations.setdefault(relation[1], set()).add(relation[2])
        elif kind == PRESENTATION:
            items = STEP_ITEM.fullmatch(args)
            if items:
                presentation_items.update(STEP_REF.findall(items[1]))
        elif (shape_rep(kind) or kind in SHAPES or kind in SURFACE_PATH or
              kind in {b"STYLED_ITEM", b"OVER_RIDING_STYLED_ITEM", b"COLOUR_RGB",
                       b"DRAUGHTING_PRE_DEFINED_COLOUR"}):
            if key in entities:
                raise ValueError("duplicate STEP entity identifier in appearance records")
            entities[key] = (kind, args)

    # Require a target reached through a product's shape representation.
    geometry = set()
    pending = [key for key in geometry_roots if shape_rep(entities.get(key, (b"",))[0])]
    while pending:
        key = pending.pop()
        if key in geometry:
            continue
        kind, args = entities.get(key, (b"", b""))
        if shape_rep(kind) or kind in SHAPES:
            geometry.add(key)
            if kind == b"SHAPE_REPRESENTATION":
                pending.extend(child for child in representations.get(key, ())
                               if entities.get(child, (b"",))[0] == b"ADVANCED_BREP_SHAPE_REPRESENTATION")
            pending.extend(STEP_REF.findall(args))

    # Resolve the supported whole-body -> face override case without counting
    # a base colour when all of its faces have been painted over.
    targets = {}
    overrides = {}
    descendants = {}

    def faces(root):
        if root not in descendants:
            found = set()
            seen = set()
            stack = [root]
            while stack:
                node = stack.pop()
                if node in seen or node not in geometry:
                    continue
                seen.add(node)
                kind, args = entities[node]
                if kind in FACE_TYPES:
                    found.add(node)
                elif kind in SHAPES:
                    stack.extend(STEP_REF.findall(args))
            descendants[root] = found
        return descendants[root]

    for key in presentation_items:
        kind, args = entities.get(key, (b"", b""))
        if kind == b"OVER_RIDING_STYLED_ITEM":
            item = STEP_OVERRIDE.fullmatch(args)
            if not item or item[3] not in presentation_items or item[2] not in geometry:
                raise ValueError("unresolved STEP override")
            parent_type, parent_args = entities.get(item[3], (b"", b""))
            parent = STEP_ITEM.fullmatch(parent_args) if parent_type == b"STYLED_ITEM" else None
            if not parent or item[2] not in faces(parent[2]):
                raise ValueError("STEP face override has no matching base shape")
            overrides.setdefault(item[3], set()).add(item[2])
        else:
            item = STEP_ITEM.fullmatch(args) if kind == b"STYLED_ITEM" else None
        if not item or item[2] not in geometry or entities[item[2]][0] not in SHAPES:
            continue
        targets[key] = item

    target_colors = {}
    direct_faces = set()
    for key, item in targets.items():
        if key in overrides and faces(item[2]) <= overrides[key]:
            continue
        refs = STEP_REF.findall(item[1])
        for expected in SURFACE_PATH:
            refs = [child for ref in refs if ref in entities and entities[ref][0] == expected
                    for child in STEP_REF.findall(entities[ref][1])]
        for ref in refs:
            color_kind, value = entities.get(ref, (b"", b""))
            if color_kind == b"COLOUR_RGB" and (rgb := STEP_RGB.fullmatch(value)):
                color = tuple(float(channel) for channel in rgb.groups())
                if all(0 <= channel <= 1 for channel in color):
                    target_colors.setdefault(item[2], set()).add(color)
            elif color_kind == b"DRAUGHTING_PRE_DEFINED_COLOUR":
                color = NAMED_RGB.get(value.strip()[1:-1].lower())
                if color is not None:
                    if entities[item[2]][0] in FACE_TYPES:
                        direct_faces.add(item[2])
                    if include_predefined:
                        target_colors.setdefault(item[2], set()).add(color)
    # Ordinary STYLED_ITEM face assignments can completely cover a body
    # default too. Never count that hidden default or an ambiguous target.
    direct_faces.update(t for t in target_colors if entities[t][0] in FACE_TYPES)
    palette = set()
    covered = set()
    inherited = {}
    for target, colors in target_colors.items():
        if len(colors) != 1:
            continue
        visible = {target} if target in direct_faces else faces(target) - direct_faces
        if visible:
            if target not in direct_faces:
                color = next(iter(colors))
                for face in visible:
                    if inherited.setdefault(face, color) != color:
                        raise ValueError("ambiguous STEP body and shell colours on the same face")
            palette.update(colors)
            covered.update(visible)
    total = sum(entities[key][0] in FACE_TYPES for key in geometry)
    return palette, (total, total - len(covered)) if total else None


def inspect_steps(paths, minimum):
    failed = False
    for path in paths:
        try:
            payload = path.read_bytes()
            if not (payload.lstrip().startswith(b"ISO-10303-21;")
                    and payload.rstrip().endswith(b"END-ISO-10303-21;")):
                raise ValueError("invalid STEP framing")
            palette, coverage = step_surface_appearance(payload)
            if coverage is None:
                raise ValueError("no reachable STEP faces, inspect geometry in CAD")
            count = len(palette)
        except (ValueError, OSError) as error:
            print(f"UNVERIFIED {path}: {error}")
            return 2
        failed |= count < minimum
        result = "FAIL" if count < minimum else "PASS"
        print(f"{result} {path}: {count} assigned surface colors, SHA-256 {sha256(payload).hexdigest()}")
    return int(failed)


def check_numbers(pins, pads, problems):
    pin_numbers = Counter(pin.designator for pin in pins)
    pad_numbers = Counter(pad.designator for pad in pads if pad.designator)
    if not pin_numbers or "" in pin_numbers or None in pin_numbers:
        problems.append("missing pin designator or empty pin list")
    for label, numbers in (("pin", pin_numbers), ("pad", pad_numbers)):
        repeated = [name for name, count in numbers.items() if count > 1]
        if repeated:
            problems.append(f"repeated {label} designators: {repeated}")
    missing = sorted(pin_numbers.keys() - pad_numbers.keys(), key=str)
    extra = sorted(pad_numbers.keys() - pin_numbers.keys(), key=str)
    if missing or extra:
        problems.append(f"pin/pad mismatch: missing pads {missing}, extra pads {extra}")


def read_pin_map(path, digest=None):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if not key.strip() or key != key.strip() or key in result:
                raise ValueError(f"empty, padded or duplicate pin-map key {key!r}")
            result[key] = value
        return result

    payload = path.read_bytes()
    if digest and sha256(payload).hexdigest() != digest:
        raise ValueError("pin-map SHA-256 differs from frozen plan")
    plan = json.loads(payload.decode("utf-8-sig"), object_pairs_hook=unique)
    if not isinstance(plan, dict) or not plan:
        raise ValueError("pin-map must be a nonempty object keyed by exact symbol name")
    for name, rule in plan.items():
        if not isinstance(rule, dict) or set(rule) != {"footprint", "pins"}:
            raise ValueError(f"{name}: pin-map requires footprint and pins")
        if not isinstance(rule["footprint"], str) or not rule["footprint"].strip():
            raise ValueError(f"{name}: expected footprint name required")
        if not isinstance(rule["pins"], dict) or not rule["pins"]:
            raise ValueError(f"{name}: expected all electrical pins")
        for pin, pads in rule["pins"].items():
            if not isinstance(pads, list) or not pads or not all(
                    isinstance(p, str) and p.strip() and p.strip() == p for p in pads):
                raise ValueError(f"{name} pin {pin}: expected a nonempty list of pad numbers as text")
    return plan


def check_explicit_map(symbol, link, footprint, rule):
    """Check a full user-supplied expectation against the saved single footprint, never infer shorts."""
    pins = Counter(p.designator for p in symbol.pins)
    pads = Counter(p.designator for p in footprint.pads if p.designator)
    if rule["footprint"] != footprint.name or link.model_name != footprint.name:
        raise ValueError("pin-map footprint differs from saved footprint or link")
    if not pins or any(not n or count != 1 for n, count in pins.items()) or any(c != 1 for c in pads.values()):
        raise ValueError("ambiguous pin/pad numbers require a device-specific check")
    expected = rule["pins"]
    if pins.keys() != expected.keys() or Counter(n for group in expected.values() for n in group) != pads:
        raise ValueError("pin-map must cover every pin and every numbered pad exactly once")

    # OwnerIndex is relative to the symbol stream. Record 0 is the component.
    positions = {id(obj): index for index, obj in enumerate(symbol.objects, 1)}
    owner = positions.get(id(link))
    owners = [entry for entry in symbol.implementation_lists if positions.get(id(entry)) == link.owner_index]
    if len(owners) != 1 or owners[0].owner_index != 0:
        raise ValueError("saved implementation is not owned by this symbol's implementation list")
    groups = {positions[id(group)] for group in symbol.map_definer_lists if group.owner_index == owner}
    if owner is None or len(groups) != 1:
        raise ValueError("missing or ambiguous saved map owner")
    observed = {}
    for mapping in symbol.map_definers:
        if mapping.owner_index not in groups:
            raise ValueError("map entry belongs to a different or missing implementation")
        record = {k.upper(): v for k, v in mapping.serialize_to_record().items()}
        pin = record.get("DESINTF")
        count = int(record.get("DESIMPCOUNT", 0))
        keys = {k for k in record if re.fullmatch(r"DESIMP[0-9]+", k)}
        if pin not in pins or pin in observed or count < 1 or count != len(keys):
            raise ValueError(f"unknown, duplicate or incomplete saved map for pin {pin}")
        observed[pin] = [record.get(f"DESIMP{i}") for i in range(count)]
    if observed.keys() != expected.keys():
        raise ValueError("saved map must explicitly cover the complete expected pin set")
    for pin, group in expected.items():
        if Counter(observed[pin]) != Counter(group):
            raise ValueError(f"pin {pin}: expected pads {group}, saved {observed[pin]}")
    return len(pads)


def model_groups(document):
    grouped = {}
    for model in document.embedded_model_summaries():
        if model.id:
            grouped.setdefault(model.id.casefold(), []).append(model)
    return grouped


def unique_payload(document, models):
    first = models[0]
    payload = document.get_embedded_model_payload(first.index)
    for other in models[1:]:
        if (not other.payload_available or other.is_embedded != first.is_embedded
                or other.model_format != first.model_format
                or document.get_embedded_model_payload(other.index) != payload):
            raise ValueError(f"同一模型标识存在不同嵌件或嵌入标记：{first.id}")
    return payload


def check_step(pcb_lib, footprint, models, step_dir, problems, min_rgb_colors=None, min_colors=None):
    step_count = 0
    for body in footprint.component_bodies:
        if not body.model_is_embedded or not body.model_id:
            continue
        matches = models.get(body.model_id.casefold(), [])
        model = matches[0] if matches else None
        if not model or not model.is_embedded or not model.payload_available:
            problems.append(f"missing embedded model payload: {body.model_id}")
            continue
        try:
            payload = unique_payload(pcb_lib, matches)
            if model.model_format != "step":
                continue
            step_count += 1
            if not (payload.lstrip().startswith(b"ISO-10303-21;")
                    and payload.rstrip().endswith(b"END-ISO-10303-21;")):
                problems.append(f"invalid STEP framing: {model.name}")
            if min_rgb_colors is not None:
                count = step_color_count(payload)
                if count < min_rgb_colors:
                    problems.append(f"STEP appearance: expected at least {min_rgb_colors} RGB colors "
                                    f"assigned to supported geometry, found {count}: {model.name}")
            if min_colors is not None:
                count = step_color_count(payload, include_predefined=True)
                if count < min_colors:
                    problems.append(f"STEP appearance: expected at least {min_colors} colors "
                                    f"assigned to supported geometry, found {count}: {model.name}")
                if body.body_override_color:
                    problems.append(f"STEP appearance: Altium 3D Body Override Color enabled: {model.name}")
            if step_dir is not None:
                path = step_dir / Path(model.name).name
                if not path.is_file():
                    problems.append(f"missing standalone STEP: {path.name}")
                elif payload != path.read_bytes():
                    problems.append(f"embedded bytes differ from standalone STEP: {path.name}")
        except (ValueError, OSError, RuntimeError, zlib.error) as error:
            problems.append(f"unreadable STEP {model.name}: {error}")
    if not step_count:
        problems.append("no embedded STEP on linked footprint")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("schlib", type=Path, nargs="?")
    parser.add_argument("pcblib", type=Path, nargs="?")
    parser.add_argument("--inspect-step", type=Path, metavar="FILE", action="append",
                        help="Read one standalone STEP per argument and report its hash and assigned surface colors.")
    parser.add_argument("--symbol", action="append", help="Check only this symbol (repeatable).")
    parser.add_argument("--pin-map", type=Path, help="独立针表 JSON，按确切符号名核显式引脚到焊盘映射")
    parser.add_argument("--pin-map-sha256", help="核对正式验收计划冻结的针表摘要")
    parser.add_argument("--require-step", action="store_true", help="Require an embedded STEP for each linked footprint.")
    parser.add_argument("--step-dir", type=Path, help="Require STEP and compare with standalone files in this directory.")
    parser.add_argument("--min-step-rgb-colors", type=int, metavar="N",
                        help="Require N explicit RGB surface colors on geometry in every selected embedded STEP.")
    parser.add_argument("--min-step-colors", type=int, metavar="N",
                        help="Require N RGB or predefined surface colors assigned to geometry, with Override Color disabled.")
    args = parser.parse_args()
    if args.min_step_rgb_colors is not None and args.min_step_rgb_colors < 1:
        parser.error("--min-step-rgb-colors must be positive")
    if args.min_step_colors is not None and args.min_step_colors < 1:
        parser.error("--min-step-colors must be positive")
    if args.inspect_step:
        if any((args.schlib, args.pcblib, args.symbol, args.require_step, args.step_dir, args.min_step_rgb_colors,
                args.pin_map, args.pin_map_sha256)):
            parser.error("--inspect-step uses standalone files and --min-step-colors only")
        if args.min_step_colors is None:
            parser.error("--inspect-step requires an explicit --min-step-colors threshold")
        return inspect_steps(args.inspect_step, args.min_step_colors)
    if args.schlib is None or args.pcblib is None:
        parser.error("provide both schlib and pcblib for a saved-library check")
    if args.pin_map_sha256 is not None and (not args.pin_map or not re.fullmatch("[0-9a-f]{64}", args.pin_map_sha256)):
        parser.error("--pin-map-sha256 requires --pin-map and a lowercase SHA-256")

    try:
        from altium_monkey import AltiumPcbLib, AltiumSchLib
        from altium_monkey.altium_record_sch__implementation import AltiumSchMapDefiner
    except ImportError as error:
        parser.error(f"compatible altium-monkey environment required: {error}")

    if args.step_dir is not None and not args.step_dir.is_dir():
        parser.error("--step-dir must name an existing directory")
    try:
        plan = read_pin_map(args.pin_map, args.pin_map_sha256) if args.pin_map else {}
        sch = AltiumSchLib(args.schlib)
        pcb = AltiumPcbLib.from_file(args.pcblib)
        verify_step = args.require_step or any(value is not None for value in
                                               (args.step_dir, args.min_step_rgb_colors, args.min_step_colors))
        models = model_groups(pcb) if verify_step else {}
    except (ValueError, OSError, RuntimeError, zlib.error) as error:
        parser.error(f"cannot read library evidence: {error}")
    symbols = {symbol.name.casefold(): symbol for symbol in sch.symbols}
    footprints = {footprint.name.casefold(): footprint for footprint in pcb.footprints}
    if len(symbols) != len(sch.symbols) or len(footprints) != len(pcb.footprints):
        parser.error("ambiguous symbol or footprint name")
    selected = dict.fromkeys(name.casefold() for name in args.symbol) if args.symbol else symbols
    if not selected:
        parser.error("no symbols found")
    extra = set(plan) - {symbols[name].name for name in selected if name in symbols}
    if extra:
        parser.error(f"pin-map references unselected or unknown symbols: {sorted(extra)}")

    counts = Counter()
    for name in selected:
        symbol = symbols.get(name)
        if symbol is None:
            print(f"FAIL {name}: symbol not found")
            counts["failed"] += 1
            continue
        problems = []
        links = [link for link in symbol.implementations if link.model_type.upper() == "PCBLIB"]
        if len(links) != 1 or not links[0].is_current:
            problems.append("expected exactly one PCB footprint link, marked current")
        else:
            link = links[0]
            record = {key.upper(): value for key, value in link.serialize_to_record().items()}
            reference = record.get("%UTF8%MODELDATAFILE0") or record.get("MODELDATAFILE0")
            if reference in (None, "", "*") and Path(link.datafile_entity).suffix.casefold() == ".pcblib":
                reference = link.datafile_entity
            if link.datafile_count > 1:
                problems.append("multiple footprint library references require a device-specific check")
            if reference and reference != "*" and (args.schlib.parent / reference).resolve() != args.pcblib.resolve():
                problems.append(f"linked library differs: {reference}")
            footprint = footprints.get(link.model_name.casefold())
            if footprint is None:
                problems.append(f"linked footprint not found: {link.model_name}")
            else:
                if symbol.name in plan:
                    try:
                        pad_count = check_explicit_map(symbol, link, footprint, plan[symbol.name])
                        counts["mapped_pads"] += pad_count
                    except (ValueError, TypeError, KeyError, AttributeError) as error:
                        problems.append(f"explicit pin mapping: {error}")
                elif any(isinstance(item, AltiumSchMapDefiner) for item in symbol.objects):
                    problems.append("explicit pin mapping requires independent --pin-map evidence")
                else:
                    check_numbers(symbol.pins, footprint.pads, problems)
                if verify_step:
                    check_step(pcb, footprint, models, args.step_dir, problems,
                               min_rgb_colors=args.min_step_rgb_colors, min_colors=args.min_step_colors)
                if not problems:
                    counts["pins"] += len(symbol.pins)
        if problems:
            print(f"FAIL {symbol.name}: {'; '.join(problems)}")
            counts["failed"] += 1
    if plan and not counts["failed"]:
        print(f"Explicit maps verified: {len(plan)} symbols, {counts['mapped_pads']} numbered pads.")
    print(f"{len(selected) - counts['failed']}/{len(selected)} symbols passed, {counts['pins']} pins verified.")
    return int(bool(counts["failed"]))


if __name__ == "__main__":
    raise SystemExit(main())
