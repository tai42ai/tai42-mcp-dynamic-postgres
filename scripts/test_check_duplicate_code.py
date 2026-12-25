from __future__ import annotations

import runpy
import shutil
import subprocess
from pathlib import Path
from textwrap import indent

import pytest

import check_duplicate_code
from check_duplicate_code import ROOT, main

BLOCK = """
def {name}(rows, limit):
    total = 0
    largest = None
    for row in rows:
        if row.size > limit:
            total += row.size * row.count
            largest = max(largest or row.size, row.size)
        else:
            total -= row.count + limit
    if largest is None:
        raise ValueError("no row is larger than the limit")
    return total / len(rows)
"""
OTHER_BLOCK = BLOCK.replace("size", "width")
ONE_LINE_IMPORTS = "".join(f"from package.part_{part} import first_{part}, second_{part}\n" for part in range(8))
INDENTED_IMPORTS = f"def load():\n{indent(ONE_LINE_IMPORTS, '    ')}"
IMPORT_OVER_SEVERAL_LINES = f"from package import (\n{''.join(f'    name_{number},\n' for number in range(26))})\n"


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A tree with one block, in ``src/one.py``."""
    shutil.copy(ROOT / ".jscpd.json", tmp_path)
    for folder in ("src", "scripts", "tests"):
        (tmp_path / folder).mkdir()
    (tmp_path / "src/one.py").write_text(BLOCK.format(name="one"))
    monkeypatch.setattr(check_duplicate_code, "ROOT", tmp_path)
    return tmp_path


def test_a_tree_without_a_copy_passes(root: Path, capfd: pytest.CaptureFixture[str]) -> None:
    assert main() == 0
    assert capfd.readouterr().out == ""


@pytest.mark.parametrize("module", ["src/two.py", "scripts/two.py", "tests/two.py"])
def test_a_copy_fails_and_is_named_with_both_its_places(
    root: Path, capfd: pytest.CaptureFixture[str], module: str
) -> None:
    (root / module).write_text(f"FIRST = 1\n{BLOCK.format(name='two')}")
    assert main() == 1
    places = capfd.readouterr().out.removesuffix("\n").split(" = ")
    assert sorted(places) == sorted(["src/one.py:2-13", f"{module}:3-14"])


def test_each_further_copy_is_named_one_in_the_same_file_too(root: Path, capfd: pytest.CaptureFixture[str]) -> None:
    (root / "src/one.py").write_text("{0}\nFIRST = 1\n{0}".format(BLOCK.format(name="one")))
    (root / "tests/two.py").write_text(BLOCK.format(name="two"))
    assert main() == 1
    lines = capfd.readouterr().out.splitlines()
    assert len(lines) == 2
    places = {place for line in lines for place in line.split(" = ")}
    assert places == {"src/one.py:2-13", "src/one.py:17-28", "tests/two.py:2-13"}


def test_the_copies_are_printed_in_the_order_of_their_text(root: Path, capfd: pytest.CaptureFixture[str]) -> None:
    (root / "src/one.py").write_text(f"{BLOCK.format(name='one')}\nFIRST = 1\n{OTHER_BLOCK.format(name='other')}")
    (root / "tests/two.py").write_text(f"{BLOCK.format(name='two')}\n{OTHER_BLOCK.format(name='another')}")
    assert main() == 1
    lines = capfd.readouterr().out.splitlines()
    assert lines == ["src/one.py:17-28 = tests/two.py:16-27", "src/one.py:2-13 = tests/two.py:2-13"]


def test_one_line_imports_at_the_start_of_a_line_are_no_copy(root: Path) -> None:
    (root / "src/two.py").write_text(f"{ONE_LINE_IMPORTS}\nTWO = 2\n")
    (root / "src/three.py").write_text(f"{ONE_LINE_IMPORTS}\nTHREE = 3\n")
    assert main() == 0


@pytest.mark.parametrize("imports", [INDENTED_IMPORTS, IMPORT_OVER_SEVERAL_LINES], ids=["indented", "several-lines"])
def test_indented_imports_and_one_over_several_lines_are_a_copy(root: Path, imports: str) -> None:
    for module in ("src/two.py", "src/three.py"):
        (root / module).write_text(imports)
    assert main() == 1


def test_a_scan_that_reads_no_file_fails(root: Path) -> None:
    (root / "src/one.py").unlink()
    with pytest.raises(subprocess.CalledProcessError):
        main()


def test_the_command_ends_with_the_exit_code_of_its_check(root: Path) -> None:
    (root / "src/two.py").write_text(BLOCK.format(name="two"))
    script = shutil.copy(check_duplicate_code.__file__, root / "scripts")
    with pytest.raises(SystemExit) as ended:
        runpy.run_path(str(script), run_name="__main__")
    assert ended.value.code == 1
