from __future__ import annotations

from pathlib import Path

import pytest

from baseline import compare, differences, numbered, write_baseline


@pytest.fixture
def path(tmp_path: Path) -> Path:
    target = tmp_path / "names.txt"
    target.write_text("# What stands.\nname a: x\n\nname b: x\n")
    return target


def test_nothing_to_say_when_the_findings_are_the_baseline(path: Path) -> None:
    assert compare({"name a: x": "", "name b: x": ""}, path) == []


def test_a_new_finding_and_a_stale_entry_are_named(path: Path) -> None:
    assert compare({"name a: x": "", "name c: z": "line 3"}, path) == [
        "NEW name c: z  (line 3)",
        "STALE name b: x: it is gone; delete its line from names.txt",
    ]


def test_an_updated_baseline_keeps_its_header_and_lists_the_findings(path: Path) -> None:
    write_baseline({"name c: z": "line 3", "name a: x": ""}, path)
    assert path.read_text() == "# What stands.\nname a: x\nname c: z\n"


def test_an_updated_baseline_leaves_no_difference(path: Path) -> None:
    found = {"name a: x": ""}
    assert differences(found, path, update=False) == ["STALE name b: x: it is gone; delete its line from names.txt"]
    assert differences(found, path, update=True) == []
    assert differences(found, path, update=False) == []


def test_a_repeated_finding_is_an_entry_of_its_own() -> None:
    found = [("raise\n  x", "line 1"), ("raise x", "line 5"), ("raise y", "line 7"), ("raise x", "line 9")]
    assert numbered(found) == {"raise x": "line 1", "raise x #2": "line 5", "raise y": "line 7", "raise x #3": "line 9"}
