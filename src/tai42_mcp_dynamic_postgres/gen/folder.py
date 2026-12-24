"""The folder the tool files of one start are written in and read from."""

import json
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
from typing import Any
from uuid import uuid4

from tai42_mcp_dynamic_postgres.config.settings import postgres_settings


def tools_folder(**choices: Any) -> Path:
    """Return the folder under ``TOOLS_DIR`` for the files that ``choices`` give, made when it is not there.

    Its name is a digest of what decides a file's text, the schema aside: ``choices``,
    the version of this package, and the database and role. A start with another of
    these never reads or writes the same files.
    """
    settings = postgres_settings()
    decided_by = {
        "version": version("tai42-mcp-dynamic-postgres"),
        "database": [settings.host, settings.port, settings.db, settings.user],
        "choices": choices,
    }
    digest = sha256(json.dumps(decided_by, sort_keys=True).encode()).hexdigest()
    folder = Path(settings.tools_dir) / digest[:16]
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def write_whole(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` in one step: another process reads the old file or the new one, never a part."""
    beside = path.with_name(f".{path.name}.{uuid4().hex}")
    try:
        beside.write_text(text, encoding="utf-8")
        beside.replace(path)
    finally:
        beside.unlink(missing_ok=True)
