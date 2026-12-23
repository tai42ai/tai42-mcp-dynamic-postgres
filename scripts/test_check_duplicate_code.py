from __future__ import annotations

import runpy
import shutil
import subprocess
import sys
from pathlib import Path
from textwrap import indent

import pytest

import baseline
import check_duplicate_code
from check_duplicate_code import ROOT, clones, main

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


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A tree with one block in ``src/one.py``, ``src/two.py`` and ``tests/three.py``, listed in its baseline."""
    shutil.copy(ROOT / ".jscpd.json", tmp_path)
    for folder in ("src", "scripts", "tests"):
        (tmp_path / folder).mkdir()
    for module in ("src/one.py", "src/two.py", "tests/three.py"):
        (tmp_path / module).write_text(BLOCK.format(name=Path(module).stem))
    (tmp_path / "clones.txt").write_text("# What stands.\n")
    monkeypatch.setattr(check_duplicate_code, "ROOT", tmp_path)
    monkeypatch.setattr(check_duplicate_code, "BASELINE", tmp_path / "clones.txt")
    monkeypatch.setattr(sys, "argv", ["check_duplicate_code.py", "--update-baseline"])
    assert main() == 0
    monkeypatch.setattr(sys, "argv", ["check_duplicate_code.py"])
    return tmp_path


def test_a_listed_clone_passes_wherever_its_lines_move(root: Path) -> None:
    text = next(iter(clones(root))).split(": ")[0]
    assert text.startswith("clone ")
    assert list(clones(root)) == [f"{text}: src/one.py", f"{text}: src/two.py", f"{text}: tests/three.py"]
    module = root / "src/one.py"
    module.write_text(f"FIRST = 1\nSECOND = 2\n{module.read_text()}")
    assert main() == 0


@pytest.mark.parametrize("name", ["renamed", "größe"])
@pytest.mark.parametrize("module", ["src/one.py", "src/two.py"])
def test_an_edit_beside_the_text_of_a_clone_changes_no_entry(root: Path, module: str, name: str) -> None:
    (root / module).write_text(BLOCK.format(name=name).rstrip() + "  # the mean\n")
    assert main() == 0


def test_a_new_copy_is_one_new_entry_and_is_named(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    text = next(iter(clones(root))).split(": ")[0]
    (root / "tests/four.py").write_text(BLOCK.format(name="four"))
    capsys.readouterr()
    assert main() == 1
    assert capsys.readouterr().out == f"NEW {text}: tests/four.py  (lines 2-13)\n"


def test_a_copy_that_is_gone_fails_alone_until_its_entry_is(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    first, second, third = clones(root)
    module = root / "src/one.py"
    copy = module.read_text()
    module.write_text("")
    capsys.readouterr()
    assert main() == 1
    assert capsys.readouterr().out == f"STALE {first}: it is gone; delete its line from clones.txt\n"

    (root / "clones.txt").write_text(f"# What stands.\n{second}\n{third}\n")
    assert main() == 0
    module.write_text(copy)
    capsys.readouterr()
    assert main() == 1
    assert capsys.readouterr().out == f"NEW {first}  (lines 2-13)\n"


def test_an_edit_inside_a_clone_is_a_new_one_and_leaves_the_old_stale(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for module in ("src/one.py", "src/two.py", "tests/three.py"):
        (root / module).write_text((root / module).read_text().replace("total -=", "total +="))
    capsys.readouterr()
    assert main() == 1
    report = capsys.readouterr().out.splitlines()
    assert [line.split()[0] for line in report] == ["NEW"] * 3 + ["STALE"] * 3


def test_each_copy_of_a_text_in_one_file_is_an_entry(root: Path) -> None:
    for module in ("src/one.py", "tests/three.py"):
        (root / module).unlink()
    (root / "src/two.py").write_text("{0}\nFIRST = 1\n{0}\nsecond()\n{0}".format(BLOCK.format(name="two")))
    first, *others = clones(root)
    assert first.endswith(": src/two.py")
    assert others == [f"{first} #2", f"{first} #3"]


def test_a_reindented_copy_keeps_its_entry_and_the_entries_are_sorted(root: Path) -> None:
    listed = set(clones(root))
    (root / "src/two.py").write_text("class Two:" + indent(BLOCK.format(name="two"), "    "))
    for name in ("four", "five"):
        (root / f"scripts/{name}.py").write_text(BLOCK.format(name=name).replace("size", "width"))
    found = list(clones(root))
    assert len(found) == 5
    assert listed < set(found)
    assert found == sorted(found)


def test_each_file_is_listed_by_the_text_it_holds_itself(root: Path) -> None:
    first, second, third = clones(root)
    module = root / "src/two.py"
    module.write_text(module.read_text().replace("    total = 0\n", "    total = 0\nimport math\n"))
    found = clones(root)
    assert len(found) == 3
    assert {first, third} < set(found)
    assert second not in found


def test_a_scan_that_reads_no_file_fails(root: Path) -> None:
    for module in root.glob("*/*.py"):
        module.unlink()
    with pytest.raises(subprocess.CalledProcessError):
        main()


def test_the_command_ends_with_the_exit_code_of_its_check(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script = shutil.copy(check_duplicate_code.__file__, root / "scripts")
    (root / "duplicate_code.txt").write_text("# What stands.\n")
    monkeypatch.setattr(baseline, "BASELINES", root)
    with pytest.raises(SystemExit) as ended:
        runpy.run_path(str(script), run_name="__main__")
    assert ended.value.code == 1
