"""Check a saved PcbLib's normalized STEP with flat, one-to-one SMT contacts."""

import argparse
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from altium_monkey import AltiumPcbLib
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer

MM_PER_UNIT = 0.0254 / 10000


def require(condition, message):
    if not condition:
        raise ValueError(message)


def bounds(shape):
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, False, False)
    return (*box.CornerMin().Coord(), *box.CornerMax().Coord())


def check_mount(footprint, payload, tolerance):
    body, = footprint.component_bodies
    require(body.model_is_embedded, "3D 记录未引用内嵌 STEP")
    placement = [body.model_2d_x, body.model_2d_y, body.model_2d_rotation,
                 body.model_3d_rotx, body.model_3d_roty, body.model_3d_rotz,
                 body.model_3d_dz, body.standoff_height]
    require(not any(placement) and body.body_projection.value == 0,
            f"需使用按封装原点对齐、零变换的顶层模型。保存值为 {placement}")
    with TemporaryDirectory() as tmp:
        step = Path(tmp) / "embedded.step"
        step.write_bytes(payload)
        reader = STEPControl_Reader()
        require(reader.ReadFile(str(step)) == IFSelect_RetDone, "保存态 STEP 无法读取")
        reader.SetSystemLengthUnit(1.0)
        require(reader.TransferRoots(), "保存态 STEP 无有效实体")
        shape = reader.OneShape()

    envelope = bounds(shape)
    require(abs(envelope[2]) <= tolerance, f"模型最低面不是 PCB 顶面 Z=0: {envelope[2]:.6f} mm")
    feet = []
    faces = TopExp_Explorer(shape, TopAbs_FACE)
    while faces.More():
        low_x, low_y, low_z, high_x, high_y, high_z = box = bounds(faces.Current())
        if (max(abs(low_z), abs(high_z)) <= tolerance
                and min(high_x - low_x, high_y - low_y) > tolerance):
            feet.append(box)
        faces.Next()
    pads = [pad for pad in footprint.pads if pad.designator]
    require(len(feet) == len(pads) and len({p.designator for p in pads}) == len(pads),
            f"板面接触面 {len(feet)} 个，编号焊盘 {len(pads)} 个，需一一对应")
    matched = set()
    contacts = {}
    for pad in pads:
        x, y, width, height = [v * MM_PER_UNIT for v in (pad.x, pad.y, pad.top_width, pad.top_height)]
        require(pad.top_shape == 2 and not pad.hole_size and pad.layer == 1
                and math.isclose(pad.rotation % 180, 0),
                f"Pad {pad.designator}: 此检查仅支持旋转为 0° 或 180° 的顶层矩形贴片焊盘")
        possible = []
        for index, (left, bottom, _, right, top, _) in enumerate(feet):
            margins = (left - (x - width / 2), (x + width / 2) - right,
                       bottom - (y - height / 2), (y + height / 2) - top)
            if min(margins) >= -tolerance:
                possible.append((index, margins))
        require(len(possible) == 1, f"Pad {pad.designator}: 需要唯一落在焊盘内的接触面")
        index, margins = possible[0]
        require(index not in matched, f"Pad {pad.designator}: 接触面重复")
        matched.add(index)
        contacts[pad.designator] = {"face_bounds_mm": feet[index], "xy_margins_mm": margins}
    return {"footprint": footprint.name, "envelope_mm": envelope, "pads": contacts}


def read_mount(path, name, tolerance=0.01):
    require(math.isfinite(tolerance) and tolerance > 0, "容差须为正")
    library = AltiumPcbLib.from_file(path)
    footprint = next(part for part in library.footprints if part.name == name)
    body, = footprint.component_bodies
    model = next(item for item in library.embedded_model_summaries() if item.id == body.model_id)
    return check_mount(footprint, library.get_embedded_model_payload(model.index), tolerance)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pcblib", type=Path)
    parser.add_argument("footprint")
    parser.add_argument("--tolerance-mm", type=float, default=0.01)
    args = parser.parse_args()
    try:
        print(json.dumps(read_mount(args.pcblib, args.footprint, args.tolerance_mm),
                         ensure_ascii=False, indent=2))
    except (OSError, RuntimeError, ValueError, StopIteration) as error:
        print(f"{args.pcblib} / {args.footprint}: {error or '找不到封装或内嵌 STEP'}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
