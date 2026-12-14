"""Measure the axis-aligned bounds of a STEP model in millimetres."""
import argparse
import json
from pathlib import Path
import sys

from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader


def measure(path):
    reader = STEPControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise ValueError("STEP 读取失败")
    reader.SetSystemLengthUnit(1.0)
    if not reader.TransferRoots():
        raise ValueError("STEP 中没有可转换的根实体")
    shape = reader.OneShape()
    if shape.IsNull():
        raise ValueError("STEP 形状为空")
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, False, False)
    if box.IsVoid() or box.IsOpen():
        raise ValueError("无法取得有限包围盒")
    minimum = box.CornerMin().Coord()
    maximum = box.CornerMax().Coord()
    return {"file": str(path), "min_mm": minimum, "max_mm": maximum,
            "size_mm": [high - low for low, high in zip(minimum, maximum)]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", type=Path, nargs="+")
    args = parser.parse_args()
    code = 0
    for path in args.paths:
        try:
            print(json.dumps(measure(path), ensure_ascii=False))
        except (OSError, ValueError, RuntimeError) as error:
            print(f"{path}: {error}", file=sys.stderr)
            code = 1
    return code


if __name__ == "__main__":
    sys.exit(main())
