"""Mango, a terminal workspace for robot design."""

from pathlib import Path

PACKAGE = Path(__file__).resolve().parent
REPO = PACKAGE.parents[1]
SKILL = PACKAGE / "skill"
DOODLE = PACKAGE / "doodle"
if not SKILL.is_dir():  # Editable checkout
    SKILL = REPO / ".agents/skills/mango"
    DOODLE = REPO / "examples/doodle"
