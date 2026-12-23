"""Compare what a whole-repo check finds with the baseline of what already stands.

A baseline file opens with its ``#`` header and holds one entry per line. A finding with no entry is new; an entry with
no finding is stale. Both fail the check, so the file always lists exactly what stands.
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Iterable
from pathlib import Path

BASELINES = Path(__file__).resolve().parent / "baselines"


def numbered(found: Iterable[tuple[str, str]]) -> dict[str, str]:
    """Return each finding's text as a one-line entry with its place; a repeated text is numbered, so none is lost."""
    entries: dict[str, str] = {}
    repeats: Counter[str] = Counter()
    for text, place in found:
        entry = " ".join(text.split())
        repeats[entry] += 1
        entries[f"{entry} #{repeats[entry]}" if repeats[entry] > 1 else entry] = place
    return entries


def read_baseline(path: Path) -> set[str]:
    """Return the entries of the baseline file at ``path``."""
    return {line for line in path.read_text().splitlines() if line.strip() and not line.startswith("#")}


def write_baseline(found: dict[str, str], path: Path) -> None:
    """Make the entries of ``found`` the baseline at ``path``, under the header the file already has."""
    header = [line for line in path.read_text().splitlines() if line.startswith("#")]
    path.write_text("\n".join([*header, *sorted(found)]) + "\n")


def compare(found: dict[str, str], path: Path) -> list[str]:
    """Return one line per new and per stale entry of ``found`` (entry to its place) against ``path``."""
    known = read_baseline(path)
    new = [f"NEW {entry}  ({found[entry]})" for entry in sorted(found.keys() - known)]
    stale = [f"STALE {entry}: it is gone; delete its line from {path.name}" for entry in sorted(known - found.keys())]
    return new + stale


def differences(found: dict[str, str], path: Path, *, update: bool) -> list[str]:
    """Return what ``compare`` says of ``found`` against ``path``, which ``update`` rewrites first."""
    if update:
        write_baseline(found, path)
    return compare(found, path)


def settle(found: dict[str, str], path: Path, description: str) -> int:
    """Report ``found`` against ``path``, rewritten first on ``--update-baseline``; return the command's exit code."""
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--update-baseline", action="store_true", help="list what stands now as the baseline")
    problems = differences(found, path, update=parser.parse_args().update_baseline)
    print("\n".join(problems) or f"{len(found)} found, all listed in {path.name}.")
    return 1 if problems else 0
