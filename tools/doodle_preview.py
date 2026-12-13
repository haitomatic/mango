"""Regenerate the welcome mesh from a fresh, verified build of the bundled demo."""

import asyncio
import gzip
import tempfile
from pathlib import Path

from mango import studio, workflow


async def main():
    with tempfile.TemporaryDirectory() as tmp:
        project = workflow.demo(Path(tmp) / "doodle")
        result = await workflow.resume(project)
        model = studio.artifact(result.run, "model", result.candidate)
        (studio.ASSETS / "doodle.json.gz").write_bytes(gzip.compress(model, mtime=0))


if __name__ == "__main__":
    asyncio.run(main())
