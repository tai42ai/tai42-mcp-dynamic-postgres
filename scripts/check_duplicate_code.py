#!/usr/bin/env python3
"""Fail when a block of code stands in two places.

jscpd finds the blocks. An entry names a file and the digest of the text jscpd reports it shares with another copy: the
longest run of equal code in the two places, which can reach past the copied block into equal code beside it. The text
is read from the file as it stands, import lines included, each run of whitespace as one space. An edit that changes
what the two places share, inside the text or beside it, can change or add an entry in both. A one-line import at the
start of a line is skipped by jscpd, so editing it changes its own file's entry alone; an indented import, or one over
several lines, is read as code. A copy added or removed can change those of every file jscpd pairs anew.
``--update-baseline`` relists what stands.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from baseline import BASELINES, numbered, settle

ROOT = Path(__file__).resolve().parent.parent
BASELINE = BASELINES / "duplicate_code.txt"


def scan(root: Path) -> list[dict[str, Any]]:
    """Return the clones jscpd reports under ``root``; a scan that fails or reads no file raises."""
    with tempfile.TemporaryDirectory() as reports:
        command = ["jscpd", "--config", ".jscpd.json", "--fail-on-empty", "--reporters", "json", "--output", reports]
        # On stdout jscpd says only where the report went and how long it took; its errors go to stderr.
        subprocess.run(command, cwd=root, check=True, stdout=subprocess.DEVNULL)
        return json.loads(Path(reports, "jscpd-report.json").read_text())["duplicates"]


def clone_text(root: Path, side: dict[str, Any]) -> str:
    """Return the text one ``side`` of a clone holds in its file, whitespace joined."""
    text = (root / side["name"]).read_bytes()[side["startLoc"]["position"] : side["endLoc"]["position"]]
    return " ".join(text.decode().split())


def clones(root: Path) -> dict[str, str]:
    """Return every place a clone under ``root`` stands in as its baseline entry, with its lines."""
    places = {
        (hashlib.sha256(clone_text(root, side).encode()).hexdigest()[:12], side["name"], side["start"], side["end"])
        for clone in scan(root)
        for side in (clone["firstFile"], clone["secondFile"])
    }
    return numbered((f"clone {digest}: {file}", f"lines {start}-{end}") for digest, file, start, end in sorted(places))


def main() -> int:
    """Report each place of a clone the baseline does not list and each entry that no longer stands."""
    return settle(clones(ROOT), BASELINE, "Fail when a block of code stands in two places.")


if __name__ == "__main__":
    sys.exit(main())
