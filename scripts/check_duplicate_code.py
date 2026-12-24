#!/usr/bin/env python3
"""Fail when a block of code stands in two places.

jscpd finds the blocks. A block is the longest run of equal code in the two places, which can reach past the copied
lines into equal code beside them. A one-line import at the start of a line is skipped; an indented import, or one over
several lines, is read as code.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent


def scan(root: Path) -> list[dict[str, Any]]:
    """Return the clones jscpd reports under ``root``; a scan that fails or reads no file raises."""
    with tempfile.TemporaryDirectory() as reports:
        command = ["jscpd", "--config", ".jscpd.json", "--fail-on-empty", "--reporters", "json", "--output", reports]
        # On stdout jscpd says only where the report went and how long it took; its errors go to stderr.
        subprocess.run(command, cwd=root, check=True, stdout=subprocess.DEVNULL)
        return json.loads(Path(reports, "jscpd-report.json").read_text())["duplicates"]


def place(side: dict[str, Any]) -> str:
    """Return the file and the lines of one ``side`` of a clone."""
    return f"{side['name']}:{side['start']}-{side['end']}"


def clones(root: Path) -> list[str]:
    """Return every clone under ``root`` as its two places."""
    return sorted(f"{place(clone['firstFile'])} = {place(clone['secondFile'])}" for clone in scan(root))


def main() -> int:
    """Print each clone; return a non-zero exit code if any exists."""
    found = clones(ROOT)
    for clone in found:
        print(clone)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
