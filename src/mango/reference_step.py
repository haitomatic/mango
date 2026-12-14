"""Read one in-memory STEP model in a short-lived process."""
import io
import json
import math
import sys


def dimensions(data):
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TColStd import TColStd_SequenceOfAsciiString as Strings

    reader = STEPControl_Reader()
    if reader.ReadStream("reference.step", io.BytesIO(data)) != IFSelect_RetDone:
        raise ValueError("Unreadable STEP")
    lengths = Strings()
    reader.FileUnits(lengths, Strings(), Strings())
    units = {lengths.Value(i).ToCString().lower() for i in range(1, lengths.Length() + 1)}
    if len(units) != 1 or not units <= {"millimetre", "centimetre", "metre", "inch"}:
        raise ValueError("Unsupported or mixed units")
    reader.SetSystemLengthUnit(1.0)
    roots = reader.NbRootsForTransfer()
    if not roots or reader.TransferRoots() != roots:
        raise ValueError("Incomplete assembly")
    bounds = Bnd_Box()
    BRepBndLib.AddOptimal_s(reader.OneShape(), bounds, False, False)
    if bounds.IsVoid() or bounds.IsOpen():
        raise ValueError("No bounded geometry")
    coords = bounds.Get()
    size = [coords[i + 3] - coords[i] for i in range(3)]
    if not all(math.isfinite(x) and x >= 0 for x in size) or not any(size):
        raise ValueError("Invalid dimensions")
    return {"declared_unit": units.pop(), "bounds_mm": size}


if __name__ == "__main__":
    print(json.dumps(dimensions(sys.stdin.buffer.read())))
