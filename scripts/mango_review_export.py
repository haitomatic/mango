"""Haito fork: export a Mango assembly.step into one STL per part (run with the mango venv python).
usage: python mango_review_export.py assembly.step OUT_DIR"""
import json, re, sys
from pathlib import Path
from build123d import import_step, export_stl

step, out = Path(sys.argv[1]), Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
root = import_step(str(step))

def leaves(node, path=""):
    kids = list(getattr(node, "children", []) or [])
    if kids:
        for k in kids:
            yield from leaves(k, path)
    else:
        yield node

parts, seen = [], {}
for i, shape in enumerate(leaves(root)):
    label = (getattr(shape, "label", None) or f"part_{i}").strip() or f"part_{i}"
    seen[label] = seen.get(label, 0) + 1
    name = label if seen[label] == 1 else f"{label}__{seen[label]}"
    fname = re.sub(r"[^A-Za-z0-9_.-]", "_", name) + ".stl"
    try:
        export_stl(shape, str(out / fname), tolerance=0.02, angular_tolerance=0.1)
    except Exception as exc:  # keep going: one bad part must not hide the rest
        print("skip", name, exc, file=sys.stderr)
        continue
    parts.append({"name": name, "file": fname})
(out / "parts.json").write_text(json.dumps(parts, indent=1))
print(len(parts), "parts exported")
