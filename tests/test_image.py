"""The Docker image, built from the repository as a release builds it.

Marked `integration`: it needs Docker and the `test-integration` extra, and fails without either.
"""

import json
import tomllib
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).resolve().parent.parent

INSPECT = """
import importlib.metadata, json, os, re
found = importlib.metadata.distributions()
versions = {re.sub("[-_.]+", "-", each.name).lower(): each.version for each in found}
print(json.dumps({"versions": versions, "user": os.getuid()}))
"""


@pytest.mark.integration
def test_the_image_holds_the_locked_versions_and_runs_unprivileged():
    from testcontainers.core.image import DockerImage

    locked = {
        package["name"]: package["version"]
        for package in tomllib.loads((REPOSITORY / "uv.lock").read_text(encoding="utf-8"))["package"]
    }
    with DockerImage(path=REPOSITORY) as image:
        docker = image.get_docker_client().client
        answer = json.loads(docker.containers.run(str(image), ["python", "-c", INSPECT], remove=True))
        usage = docker.containers.run(str(image), ["tai42-mcp-dynamic-postgres", "--help"], remove=True)
    assert {name: locked.get(name) for name in answer["versions"]} == answer["versions"]
    assert {"tai42-mcp-dynamic-postgres", "fastmcp", "mcp", "psycopg"} <= answer["versions"].keys()
    assert answer["user"] != 0
    assert b"--readonly" in usage
