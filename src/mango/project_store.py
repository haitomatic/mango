"""Project files and session format shared by the runner, workflow and Studio.

Reads never run project code or upgrade files in place. Callers hold the project
lock when changing an existing project. A single write replaces one file.
"""

import hashlib
import json
import os
import re
import shutil
import tempfile
from contextlib import suppress
from pathlib import Path

from . import PACKAGE, geometry, skill_module

schema = skill_module("plan")
locks = skill_module("lock")
STATE = ".mango.json"
SESSION_FORMAT = 1
ATTEMPTS = 3  # One design and two repairs per request, across restarts
COMPILER = PACKAGE / "geometry.py"
# Released compilers, so an unmodified copy is recognized after an upgrade rather than by bytes.
LEGACY_COMPILERS = {
    "acd8adb08efaf8ce0ec194b407a87136e87f05a99bc4508ddad72225c890ba6d": "0.1.0",
    "38f8f166d26ef5599bbe1a3431d65a0445404f58901fd02d478c6afc0c0f958b": "0.3.0",
}
DESIGN_PHASES = ("design", "publish", "build")
PENDING = frozenset((*DESIGN_PHASES, "demo"))
SAVED = ("intent.txt", "plan.json", "extras/geometry.json", "guide.md", "model.py")
TEMP = ".mango-tmp-"


def require_lock(project: Path) -> None:
    """Reject an unlocked caller before it can spend a reply or change any files."""
    if not locks.held(project):
        raise RuntimeError("The project lock must be held for this operation.")


def projects():
    root = Path.cwd() / "robots"
    if not root.is_dir():
        return []
    return sorted(
        (
            p
            for p in root.iterdir()
            if p.is_dir()
            and not p.is_symlink()
            and ((p / STATE).is_file() or (p / "intent.txt").is_file())
        ),
        key=lambda p: p.stat().st_mtime_ns,
        reverse=True,
    )


def reserve(prompt, destination=None):
    if destination:
        project = Path(destination).expanduser().absolute()
        project.mkdir(parents=True)
        return project
    root = Path.cwd() / "robots"
    root.mkdir(exist_ok=True)
    words = re.findall(r"[a-z0-9]+", prompt.lower())
    slug = "-".join(w for w in words if w not in {"build", "make", "design", "a", "the", "me", "i"})
    slug = slug[:42].strip("-") or "robot"
    n = 1
    while True:
        project = root / (slug if n == 1 else f"{slug}-{n}")
        try:
            project.mkdir()
            return project
        except FileExistsError:
            n += 1


# ---- Files ---------------------------------------------------------------------------------


def iter_files(path: Path):
    """Walk a project or a run without following links or counting system metadata."""
    if path.is_symlink():
        raise ValueError(f"Unexpected symlink at {path}")
    if path.is_dir():
        for child in path.iterdir():
            if child.name not in (".DS_Store", "__pycache__"):
                yield from iter_files(child)
    elif path.is_file():
        yield path
    else:
        raise ValueError(f"Expected a regular file at {path}")


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_object(path: Path) -> dict:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing or invalid {path.name}")
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict):
        raise TypeError(f"Invalid {path.name}")
    return data


def text_digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def file_digest(path: Path) -> str | None:
    """Hash a project input, treating absent files and symlinks as unavailable."""
    if path.is_symlink() or not path.is_file():
        return None
    return digest(path)


def compiler_digest(path):
    """Identify a compiler by content: a CRLF copy of the source is the same compiler."""
    if path.is_symlink() or not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def json_text(value):
    return json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n"


def write(path, value):
    """Replace one file atomically. An interrupted write leaves the previous file and no residue."""
    if not isinstance(value, (str, bytes)):
        value = json_text(value)
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=TEMP)
    temp = Path(name)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(value if isinstance(value, bytes) else value.encode("utf-8"))
        temp.replace(path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def clean(project):
    """Remove temporary files left by a process that was killed mid-write. Hold the lock."""
    for folder in (project, project / "extras"):
        if folder.is_dir() and not folder.is_symlink():
            for stray in folder.glob(TEMP + "*"):
                stray.unlink(missing_ok=True)


def _legacy(path):
    if path.is_symlink() or not path.is_file():
        return False
    if path.name == "model.py":
        return compiler_digest(path) in LEGACY_COMPILERS
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and "format_version" not in data


def retain(project):
    """Before the first write in the current format, keep the legacy files exactly as found."""
    target = project / ".mango" / "legacy"
    versioned = (STATE, "plan.json", "extras/geometry.json", "model.py")
    if target.exists() or not any(_legacy(project / name) for name in versioned):
        return
    folder = target.parent
    if folder.is_symlink():
        raise ValueError("Use a local .mango folder")
    folder.mkdir(exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".retain-", dir=folder))
    for name in (STATE, *SAVED):
        path = project / name
        if path.is_file() and not path.is_symlink():
            (stage / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, stage / name)
    (stage / "README.txt").write_text(
        "These files are exactly as an earlier Mango left them. They were kept before the\n"
        "project was first saved in the current format. Mango never changes this folder.\n",
        encoding="utf-8",
    )
    stage.rename(target)


# ---- Session -------------------------------------------------------------------------------


def upgrade(legacy):
    """Read a 0.1.0 session in the current format. The file changes only on the next write."""
    state = dict(legacy)
    phase = state.get("phase")
    if phase in ("design", "build"):
        # 0.1.0 granted every resume a fresh allowance. Count the reply that was already used.
        used = 1 if phase == "build" or state.get("issue") else 0
        state.setdefault("attempts_left", ATTEMPTS - used)
        state.setdefault("criteria", None)
        state.setdefault("kind", "revision" if "\n\nRevision: " in state.get("intent", "") else "design")
    state["format_version"] = SESSION_FORMAT
    return state


def session(project):
    state = project / STATE
    if state.is_symlink():
        raise ValueError("Use a local project session file.")
    data = json.loads(state.read_text(encoding="utf-8")) if state.is_file() else {}
    if not isinstance(data, dict):
        raise TypeError("Invalid Mango session.")
    if data and not schema.format_version(data, STATE, SESSION_FORMAT):
        data = upgrade(data)
    return data


def write_session(project, state):
    retain(project)
    rest = {k: v for k, v in state.items() if k != "format_version"}
    write(project / STATE, {"format_version": SESSION_FORMAT, **rest})


def intent_file(project):
    path = project / "intent.txt"
    if path.is_symlink():
        raise ValueError("Use a local intent file.")
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def design(project):
    files = {"plan": "plan.json", "geometry": "extras/geometry.json", "guide": "guide.md"}
    result = {}
    for key, name in files.items():
        path = project / name
        if path.is_file():
            if path.is_symlink() or path.parent.is_symlink():
                raise ValueError(f"Use local project files for {name}")
            text = path.read_text(encoding="utf-8")
            result[key] = text if key == "guide" else json.loads(text)
    if "plan" in result:
        schema.format_version(result["plan"], "plan.json", schema.PLAN_FORMAT)
    recipe = result.get("geometry")
    if isinstance(recipe, dict) and "format_version" in recipe:
        # Providers see the flat recipe. Mango adds the format marker when it saves.
        result["geometry"] = geometry.parts(recipe)
    return result


def compilers(state):
    known = set(LEGACY_COMPILERS) | {compiler_digest(COMPILER)}
    recorded = (state or {}).get("compiler") or {}
    if isinstance(recorded, dict) and isinstance(recorded.get("sha256"), str):
        known.add(recorded["sha256"])
    return known


def editable(project, state=None):
    """Whether model.py is a Mango compiler Mango may replace, rather than hand-written code."""
    model = project / "model.py"
    if model.is_symlink():
        return False
    if not model.exists():
        return True
    return compiler_digest(model) in compilers(session(project) if state is None else state)


def pending(project: Path) -> str:
    """Describe the change a session is still working on. Read as data, never executed."""
    with suppress(OSError, ValueError, TypeError):
        state = read_object(project / STATE)
        if state.get("phase") in PENDING:
            request = state.get("request") or str(state.get("intent", "")).rsplit("Revision: ", 1)[-1]
            return " ".join(str(request).split())[:200] or "Design request"
    return ""
