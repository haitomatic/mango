"""Mango, a terminal workspace for robot design."""

import importlib.util
import sys
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent
REPO = PACKAGE.parents[1]
SKILL = PACKAGE / "skill"
DOODLE = PACKAGE / "doodle"
if not SKILL.is_dir():  # Editable checkout
    SKILL = REPO / ".agents/skills/mango"
    DOODLE = REPO / "examples/doodle"


def skill_module(name):
    """Load a helper module shipped with the skill once, so its state is shared in-process."""
    key = f"mango._skill_{name}"
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, SKILL / "scripts" / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]
