#!/usr/bin/env python3
"""Say whether a change does nothing but raise the version of a release.

Prints ``version_only=true`` when every changed file is one a release writes and equals its old text but for its version
line, and ``version_only=false`` otherwise, a base that is not there included.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys

_TOML_VERSION = r'^version = "[^"\n]*"$'
_PLUGIN_VERSION = r"^version: \S+$"
# The files a release writes, each with its version line.
VERSION_LINES = {
    ".release-please-manifest.json": r'^  "\.": "[^"\n]*"$',
    "pyproject.toml": _TOML_VERSION,
    "uv.lock": r'(?<=^name = "tai42-mcp-dynamic-postgres"\n)version = "[^"\n]*"$',
    "tai-plugin.yml": _PLUGIN_VERSION,
    "src/tai42_mcp_dynamic_postgres/tai-plugin.yml": _PLUGIN_VERSION,
}


def _git(*arguments: str) -> str:
    return subprocess.run(["git", *arguments], check=True, capture_output=True).stdout.decode()  # noqa: S603, S607 git is taken from PATH, as CI has it; the arguments are fixed but for the two commits


def _is_commit(name: str) -> bool:
    found = subprocess.run(["git", "cat-file", "-e", f"{name}^{{commit}}"], check=False, capture_output=True)  # noqa: S603, S607 git is taken from PATH, as CI has it; the argument is a commit
    return found.returncode == 0


def is_version_only(base: str, head: str) -> bool:
    """Return whether the files of ``head`` differ from those of ``base`` in the version lines of a release alone."""
    if not _is_commit(base):
        return False
    changed = _git("diff", "--name-only", base, head).splitlines()
    # A summary names each file that is added, is gone or has another mode.
    if not changed or _git("diff", "--summary", base, head):
        return False

    def without_version(commit: str, path: str) -> str:
        return re.sub(VERSION_LINES[path], "", _git("show", f"{commit}:{path}"), flags=re.MULTILINE)

    return all(path in VERSION_LINES and without_version(base, path) == without_version(head, path) for path in changed)


def main() -> int:
    """Print the answer for the two commits of the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", help="the commit before the change")
    parser.add_argument("head", help="the commit after it")
    commits = parser.parse_args()
    print(f"version_only={str(is_version_only(commits.base, commits.head)).lower()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
