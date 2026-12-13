"""Serialize the processes that change one project. The OS releases the lock if one dies."""

import contextlib
import os
from pathlib import Path

# Set for a helper started by a process that already holds the project's lock.
INHERITED = "MANGO_LOCK_HELD"
_held = {}


class Busy(RuntimeError):
    """Another writer owns the project. Nothing was changed."""


def _acquire(stream):
    if os.name == "nt":
        import msvcrt

        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def held(project):
    """Whether this process holds the project's lock."""
    return str(Path(project).resolve()) in _held


def helper_fds(project):
    """Keep the POSIX flock alive if the parent dies while its helper is writing."""
    stream = _held.get(str(Path(project).resolve()))
    return (stream.fileno(),) if stream is not None and os.name == "posix" else ()


@contextlib.contextmanager
def hold(project):
    """Hold the project's writer lock, or fail at once with a clear conflict."""
    key = str(Path(project).resolve())
    if os.environ.get(INHERITED) == key:
        yield
        return
    if key in _held:
        raise Busy(f"Mango is already changing {Path(key).name} in this process.")
    folder = Path(key) / ".mango"
    if folder.is_symlink() or (folder / "lock").is_symlink():
        raise ValueError("Use a local .mango folder")
    folder.mkdir(exist_ok=True)
    with open(folder / "lock", "a+", encoding="utf-8") as stream:
        try:
            _acquire(stream)
        except OSError:
            owner = ""
            with contextlib.suppress(OSError):
                stream.seek(0)
                owner = stream.read(40).strip()
            detail = f" ({owner})" if owner else ""
            raise Busy(
                f"Another Mango process{detail} is changing {Path(key).name}. "
                "Let it finish or stop it, then retry."
            ) from None
        stream.seek(0)
        stream.truncate()
        stream.write(f"pid {os.getpid()}")
        stream.flush()
        _held[key] = stream
        try:
            yield
        finally:
            del _held[key]
            if os.name == "nt":
                import msvcrt

                with contextlib.suppress(OSError):
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
