#!/usr/bin/env bash
# The checks that read the Python files together: duplicate code, duplicate names, import layers, guarded doors, dead code.
# Every check runs to its end; exits 1 when any failed. Each fails on anything it finds, and what to do about it is printed.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
failed=0
# check <name> <what to do when it fails> <command> [<argument>...]
check() {
  local name="$1" remedy="$2"
  shift 2
  echo "== $name"
  if ! uv run --no-sync "$@"; then
    echo "FAILED $name - $remedy"
    failed=1
  fi
}
check duplicate-code \
  "call the code that is already there" \
  python scripts/check_duplicate_code.py
check duplicate-names \
  "import one definition from the other's module, or rename one" \
  pytest -q tests/test_duplicate_names.py
check import-layers \
  "drop the import, or give a new module its layer; the layers are [tool.importlinter] in pyproject.toml" \
  lint-imports
check guarded-doors \
  "give each door the assertion lists the guard its test names; a handler that is right to go on is stated there with its reason, in GOES_ON_BY_DESIGN" \
  pytest -q tests/test_every_door.py
check dead-code \
  "delete the unused code, or name what a framework reads in [tool.vulture] of pyproject.toml" \
  vulture
exit "$failed"
