from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

import version_only
from version_only import VERSION_LINES, is_version_only

REPOSITORY = Path(__file__).resolve().parent.parent
FILES = {
    ".release-please-manifest.json": '{\n  ".": "1.0.0"\n}\n',
    "pyproject.toml": '[project]\nname = "x"\nversion = "1.0.0"\ndependencies = ["y>=1"]\n',
    "uv.lock": '[[package]]\nname = "other"\nversion = "3.0.0"\n\n'
    '[[package]]\nname = "tai42-mcp-dynamic-postgres"\nversion = "1.0.0"\nsource = { editable = "." }\n',
    "tai-plugin.yml": "spec_version: 1\nversion: 1.0.0\n",
    "src/tai42_mcp_dynamic_postgres/tai-plugin.yml": "spec_version: 1\nversion: 1.0.0\n",
    ".github/action.yml": 'with:\n  version: "0.11.26"\n',
    "src/model.py": "class Model:\n    version: str\n",
    "src/empty.py": "",
    "query.sql": "-- keep\nSELECT 1;\n",
}

Commit = Callable[[], str]


def git(*arguments: str) -> str:
    return subprocess.run(["git", *arguments], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def commit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Commit:
    """Work in a repository of the test's own that holds ``FILES``; return what commits its files as they stand."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    git("init", "--quiet")
    for name, text in FILES.items():
        path = Path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def commit_all() -> str:
        git("add", "--all")
        git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "--quiet", "--message", "x")
        return git("rev-parse", "HEAD")

    return commit_all


def replace(name: str, old: str, new: str) -> None:
    text = Path(name).read_text()
    assert old in text
    Path(name).write_text(text.replace(old, new))


def raise_version() -> None:
    for name in VERSION_LINES:
        replace(name, "1.0.0", "1.1.0")


def test_a_release_is_version_only(commit: Commit) -> None:
    base = commit()
    raise_version()
    assert is_version_only(base, commit())


@pytest.mark.parametrize(
    "change",
    [
        lambda: replace(".github/action.yml", "0.11.26", "0.12.0"),
        lambda: replace("src/model.py", "version: str", "version: int | None = None"),
        lambda: replace("pyproject.toml", "y>=1", "y>=2"),
        lambda: replace("tai-plugin.yml", "spec_version: 1", "spec_version: 2"),
        lambda: replace("uv.lock", "3.0.0", "3.1.0"),
        lambda: replace("query.sql", "-- keep\n", ""),
        lambda: Path("src/empty.py").unlink(),
        lambda: Path("src/new.py").touch(),
        lambda: Path("pyproject.toml").chmod(0o755),
        lambda: Path("tai-plugin.yml").unlink(),
        lambda: Path("pyproject.toml").write_text(Path("pyproject.toml").read_text(), newline="\r\n"),
    ],
    ids=[
        "tool",
        "class",
        "dependency",
        "spec",
        "locked",
        "sql",
        "deleted",
        "added",
        "mode",
        "deleted-release-file",
        "line-ends",
    ],
)
def test_any_other_change_is_not(commit: Commit, change: Callable[[], object]) -> None:
    base = commit()
    raise_version()
    change()
    assert not is_version_only(base, commit())


def test_no_change_and_no_such_commit_are_not(commit: Commit) -> None:
    head = commit()
    assert not is_version_only(head, head)
    assert not is_version_only("0" * 40, head)
    assert not is_version_only("", head)


def test_the_command_prints_the_answer(
    commit: Commit, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    base = commit()
    raise_version()
    monkeypatch.setattr("sys.argv", ["version_only.py", base, commit()])
    assert version_only.main() == 0
    assert capsys.readouterr().out == "version_only=true\n"


def test_the_files_are_the_ones_the_release_configuration_names() -> None:
    release = json.loads((REPOSITORY / "release-please-config.json").read_text())["packages"]["."]
    extra = {file if isinstance(file, str) else file["path"] for file in release["extra-files"]}
    assert VERSION_LINES.keys() == extra | {".release-please-manifest.json", "pyproject.toml", "uv.lock"}
