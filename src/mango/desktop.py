"""Read-only Studio child. The desktop host owns both ends of a private pipe pair."""

import json
import sys
import threading
from pathlib import Path

from . import studio


def project_root(selection):
    if not isinstance(selection, str) or not selection or not Path(selection).is_absolute():
        raise ValueError("Choose a local project.")
    path = Path(selection)
    if path.is_file() and path.name in {"plan.json", ".mango.json"} and not path.is_symlink():
        path = path.parent
    if not path.is_dir():
        raise ValueError("Choose a project folder or its plan.json file.")
    return path.resolve(strict=True)


def main():
    # One bounded JSON line selects the project. No path or session URL in diagnostics.
    control = sys.stdin.buffer
    try:
        line = control.readline(65536)
        if not line.endswith(b"\n"):
            return 1
        project = project_root(json.loads(line))
        service, url = studio.server(project)
    except (ValueError, OSError, TypeError, RecursionError):
        print("unavailable", flush=True)
        return 1

    with service:
        worker = threading.Thread(target=service.serve_forever, kwargs={"poll_interval": 0.05})
        worker.start()
        try:
            print(url, flush=True)
            # Closing the pipe also stops the service if the host disappears unexpectedly.
            control.read(1)
        except BrokenPipeError:
            pass
        finally:
            service.shutdown()
            worker.join()
    return 0


if __name__ == "__main__":
    sys.exit(main())
