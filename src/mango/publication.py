"""Turn a validated response into recoverable, conflict-checked project writes."""

from . import circuit, geometry, measurements
from . import project_store as store


def digests(project):
    result = {name: store.file_digest(project / name) for name in store.SAVED}
    # Omit absent files to preserve the digest shape of existing projects.
    for name in circuit.FILES.values():
        path = project / name
        if path.is_symlink() or path.exists():
            result[name] = store.file_digest(path)
    if not (project / "extras").is_symlink():
        for path in project.glob(measurements.PREFIX + "*.json"):
            name = path.relative_to(project).as_posix()
            if measurements.PATH.fullmatch("source/" + name):
                digest = store.file_digest(path)
                if digest is None or name != measurements.PREFIX + digest + ".json":
                    raise ValueError("A saved measurement changed. Restore its original record.")
                result[name] = digest
    return result


def targets(intent, payload):
    """The exact text Mango writes for one validated design, in the current formats."""
    plan = {k: v for k, v in payload["plan"].items() if k != "format_version"}
    recipe = {k: v for k, v in payload["geometry"].items() if k != "format_version"}
    files = {
        "intent.txt": intent.rstrip() + "\n",
        "plan.json": store.json_text({"format_version": store.schema.PLAN_FORMAT, **plan}),
        "extras/geometry.json": store.json_text({"format_version": geometry.FORMAT, **recipe}),
        "guide.md": payload["guide"].rstrip() + "\n",
        "model.py": store.COMPILER.read_text(encoding="utf-8"),
    }
    if payload.get("circuit"):
        files.update({name: store.json_text(payload["circuit"][key]) for key, name in circuit.FILES.items()})
    return files


def _changes(state) -> dict[str, str | None]:
    """Expand a saved reply into replacements and explicit deletions of owned wiring."""
    before = state["before"]
    payload = state["response"]
    files = targets(state["intent"], payload)
    if state.get("measurements"):
        name, text = measurements.document(state["measurements"], len(state["turns"]))
        files[name] = text
    owned = state.get("circuit_files", {})
    if "circuit" in payload:
        if payload["circuit"] is not None:
            circuit.validate(payload["circuit"], payload["plan"])
        removing = payload["circuit"] is None
        if removing and not owned:
            raise ValueError("Only generated wiring can be removed")
        for name in circuit.FILES.values():
            if before.get(name) != owned.get(name):
                raise ValueError(f"Refusing to replace local {name}")
            if removing:
                files[name] = None
    return files


def _apply(project, before, files):
    """Skip already published bytes and recheck each outstanding write just before replacing it."""
    # A conflict in a later file must not leave the first files partially updated.
    pending = {}
    for name, text in files.items():
        path = project / name
        current = store.file_digest(path)
        if text is not None and current == store.text_digest(text):
            continue
        if text is None and not path.exists() and not path.is_symlink():
            continue
        if path.is_symlink() or current != before.get(name):
            raise ValueError(
                f"{name} changed while Mango was saving a design, so Mango kept your edit and stopped. "
                "Move the edit aside, then run mango resume to finish saving."
            )
        pending[name] = text
    for name, text in pending.items():
        path = project / name
        if path.is_symlink() or store.file_digest(path) != before.get(name):
            raise ValueError(f"{path.name} changed during publication. Your edit was preserved.")
        if text is None:
            path.unlink()
        else:
            store.write(path, text)


def publish(project, state):
    """Advance publish → build only after all files agree with the saved response."""
    store.retain(project)
    extras = project / "extras"
    if extras.is_symlink():
        raise ValueError("Use a local extras directory")
    extras.mkdir(exist_ok=True)
    files = _changes(state)
    _apply(project, state["before"], files)

    payload = state["response"]
    if payload.get("circuit"):
        state["circuit_files"] = {name: store.text_digest(files[name]) for name in circuit.FILES.values()}
    elif "circuit" in payload:
        state.pop("circuit_files", None)
    if "attempt" in state or "inputs" in state:
        state["inputs"] = digests(project)
    for key in ("response", "before", "seed", "measurements"):
        state.pop(key, None)
    state.update(
        phase="build",
        issue="",
        compiler={"format": geometry.FORMAT, "sha256": store.compiler_digest(project / "model.py")},
    )
    store.write_session(project, state)
