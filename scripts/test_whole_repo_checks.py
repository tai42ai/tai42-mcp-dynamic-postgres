from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize(
    ("failing", "code"), [("no-check", 0), ("tests/test_duplicate_names.py", 1), ("tests/test_every_door.py", 1)]
)
def test_every_check_runs_and_a_failed_one_fails_the_script(tmp_path: Path, failing: str, code: int) -> None:
    # The stand-in for uv fails the one command it is told to.
    uv = tmp_path / "uv"
    uv.write_text(f'#!/bin/sh\ncase " $* " in *" {failing} "*) exit 1 ;; esac\n')
    uv.chmod(0o755)
    environment = {"PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"}
    run = subprocess.run(
        ["/usr/bin/env", "bash", "scripts/whole_repo_checks.sh"],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    lines = run.stdout.splitlines()
    assert run.returncode == code
    assert len([line for line in lines if line.startswith("== ")]) == 2
    assert len([line for line in lines if line.startswith("FAILED ")]) == code
