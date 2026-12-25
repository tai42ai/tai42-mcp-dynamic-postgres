from __future__ import annotations

from pathlib import Path

import pytest

import check_file_size
from check_file_size import (
    MAX_SOURCE_LINES,
    count_lines,
    is_test_file,
    oversized_modules,
    python_sources,
)


def _write(path: Path, line_count: int) -> None:
    path.write_text("".join(f"x = {i}\n" for i in range(line_count)))


def test_count_lines(tmp_path: Path) -> None:
    target = tmp_path / "mod.py"
    _write(target, 5)
    assert count_lines(target) == 5


def test_is_test_file_detects_test_paths_and_names() -> None:
    assert is_test_file(Path("src/pkg/tests/helper.py"))
    assert is_test_file(Path("scripts/test_thing.py"))
    assert is_test_file(Path("pkg/thing_test.py"))
    assert is_test_file(Path("tests/conftest.py"))
    assert not is_test_file(Path("src/pkg/module.py"))


def test_python_sources_skips_tests(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    _write(src / "module.py", 3)
    _write(src / "test_module.py", 3)
    (src / "tests").mkdir()
    _write(src / "tests" / "inner.py", 3)

    found = {p.name for p in python_sources([src])}
    assert found == {"module.py"}


def test_oversized_modules_flags_only_over_limit(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    _write(src / "small.py", 10)
    _write(src / "big.py", 15)

    offenders = oversized_modules([src], max_lines=12)
    assert [(p.name, n) for p, n in offenders] == [("big.py", 15)]


def test_oversized_modules_empty_when_all_within_limit(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    _write(src / "small.py", 10)

    assert oversized_modules([src], max_lines=MAX_SOURCE_LINES) == []


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The repository the command reads: one under a folder named ``tests``, with one small module."""
    repository = tmp_path / "tests" / "repository"
    for name in check_file_size.SOURCE_DIRS:
        (repository / name).mkdir(parents=True)
    _write(repository / "src" / "small.py", MAX_SOURCE_LINES)
    monkeypatch.setattr(check_file_size, "ROOT", repository)
    return repository


def test_the_command_passes_when_every_module_is_within_the_limit(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert check_file_size.main() == 0
    assert capsys.readouterr().out == f"All source modules are within {MAX_SOURCE_LINES} lines.\n"


@pytest.mark.parametrize("folder", check_file_size.SOURCE_DIRS)
def test_the_command_fails_on_a_module_over_the_limit(
    root: Path, capsys: pytest.CaptureFixture[str], folder: str
) -> None:
    _write(root / folder / "big.py", MAX_SOURCE_LINES + 1)
    assert check_file_size.main() == 1
    assert f"{folder}/big.py: {MAX_SOURCE_LINES + 1} lines exceeds" in capsys.readouterr().out


def test_the_command_fails_when_a_source_folder_is_missing(root: Path) -> None:
    (root / "src" / "small.py").unlink()
    (root / "src").rmdir()
    with pytest.raises(FileNotFoundError, match="src"):
        check_file_size.main()
