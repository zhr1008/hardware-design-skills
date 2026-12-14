"""Read saved AD geometry by net and pad without opening the desktop or executing jobs."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path


def finite(value):
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("坐标或角度非有限值")
    return value


def arc_length_mil(radius, start, end):
    radius, start, end = map(finite, (radius, start, end))
    if radius <= 0 or not 0 < abs(end - start) <= 360:
        raise ValueError("圆弧缺半径、方向或扫角不唯一")
    return radius * math.radians((end - start) % 360 or 360)


def inventory(pcb, nets, pairs=()):
    names = [n.name for n in pcb.nets]
    refs = [c.designator for c in pcb.components]
    selected = set(nets)
    if not selected and not pairs:
        raise ValueError("指定网名或两个焊盘")
    for net in selected:
        if names.count(net) != 1:
            raise ValueError("网名缺失或重名 " + net)
    pads = defaultdict(list)
    network = defaultdict(list)
    for p in pcb.pads:
        if p.component_index is None or not 0 <= p.component_index < len(refs):
            continue
        label = refs[p.component_index] + "." + str(p.designator)
        name = names[p.net_index] if p.net_index is not None and 0 <= p.net_index < len(names) else None
        xy = finite(p.x_mils), finite(p.y_mils)
        pads[label].append((name, xy))
        if name in selected:
            network[name].append(label)
    distances = []
    for a, b in pairs:
        if a == b or len(pads[a]) != 1 or len(pads[b]) != 1:
            raise ValueError(f"焊盘同名、重复或缺失 {a} {b}")
        (n1, xy1), (n2, xy2) = pads[a][0], pads[b][0]
        distances.append({"pads": [a, b], "nets": [n1, n2],
                          "centres_mm": round(math.dist(xy1, xy2) * .0254, 5)})
    lengths = {name: [[], []] for name in selected}
    layers, omitted = defaultdict(set), Counter()
    for kind, elements in enumerate((pcb.tracks, pcb.arcs)):
        for el in elements:
            if el.net_index is None or not 0 <= el.net_index < len(names):
                continue
            name = names[el.net_index]
            if name not in selected:
                continue
            layer = int(el.layer)
            if (not 1 <= layer <= 32 or el.is_polygon_outline or el.polygon_index not in (None, 65535)
                    or el.component_index is not None):
                omitted[name] += 1
                continue
            if kind:
                value = arc_length_mil(el.radius_mils, el.start_angle, el.end_angle)
            else:
                value = math.hypot(finite(el.start_x_mils)-finite(el.end_x_mils),
                                   finite(el.start_y_mils)-finite(el.end_y_mils))
            lengths[name][kind].append(value)
            layers[name].add(layer)
    vias = Counter(names[v.net_index] for v in pcb.vias
                   if v.net_index is not None and 0 <= v.net_index < len(names))
    measurements = {}
    for name in sorted(selected):
        lines, curves = lengths[name]
        total = math.fsum(lines) + math.fsum(curves)
        measurements[name] = {
            "pads": sorted(network[name]), "straight_mil": round(math.fsum(lines), 6),
            "arc_mil": round(math.fsum(curves), 6), "straight_count": len(lines), "arc_count": len(curves),
            "sum_mil": round(total, 6) if lines or curves else None,
            "sum_mm": round(total * .0254, 6) if lines or curves else None,
            "vias": vias[name], "layers": sorted(layers[name]), "excluded_primitives": omitted[name],
            "branched_or_multipad": len(network[name]) != 2,
        }
    return {"nets": measurements, "pad_distances": distances, "board": {
        "components": len(refs), "nets": len(names), "pads": len(pcb.pads),
        "tracks": len(pcb.tracks), "arcs": len(pcb.arcs), "vias": len(pcb.vias)}}


def measure(path, nets, pairs=()):
    import altium_monkey as ad
    path = Path(path)
    if path.suffix.casefold() != ".pcbdoc" or not path.is_file():
        raise ValueError("需要已保存的 PcbDoc 文件")
    raw = path.read_bytes()
    fingerprint = hashlib.sha256(raw).hexdigest()
    board = ad.AltiumPcbDoc.from_bytes(raw)
    report = inventory(board, nets, pairs)
    if hashlib.sha256(path.read_bytes()).hexdigest() != fingerprint:
        raise ValueError("测量期间 PCB 已改变")
    return {"schema": "hardware-ad-reference-geometry-v1", "status": "saved_geometry_only",
            "board_sha256": fingerprint, **report, "native_drc": "not_run", "clearance_verified": False,
            "scope": "同网所有独立直线和圆弧长度之和。含支路，不含过孔桶、焊盘内部和多边形，非端到端时延或电气等长。中心距不是铜间隙、爬电距离或实际回路面积。"}


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("pcb", type=Path)
    p.add_argument("--net", action="append", default=[])
    p.add_argument("--between", nargs=2, action="append", default=[], metavar=("U1.1", "C1.1"))
    args = p.parse_args()
    try:
        result = measure(args.pcb, args.net, args.between)
    except (ImportError, OSError, ValueError, KeyError, AttributeError, IndexError, TypeError) as exc:
        print(json.dumps({"status":"not_verified","reason":str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
