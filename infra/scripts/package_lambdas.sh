#!/usr/bin/env bash
# Package backend/ and the examples/ catalog for AWS Lambda deployment
# (preserving the `backend/` package prefix). One zip serves the API, Dispatcher, and Finalizer.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BUILD_DIR="${REPO_ROOT}/infra/build"
STAGING_DIR="${BUILD_DIR}/staging"
OUTPUT_ZIP="${BUILD_DIR}/execution_lambdas.zip"

rm -rf "${STAGING_DIR}" "${OUTPUT_ZIP}"
mkdir -p "${STAGING_DIR}/backend"

cp -R "${REPO_ROOT}/backend/"* "${STAGING_DIR}/backend/"
cp -R "${REPO_ROOT}/examples" "${STAGING_DIR}/examples"
rm -rf \
  "${STAGING_DIR}/backend/.local" \
  "${STAGING_DIR}/backend/tests" \
  "${STAGING_DIR}/backend/__pycache__" \
  "${STAGING_DIR}/backend/aws/__pycache__"
# Drop local caches and editor/venv state (.pytest_cache, .venv, .ruff_cache, ...).
find "${STAGING_DIR}" -mindepth 1 -name '.*' -prune -exec rm -rf {} +
find "${STAGING_DIR}" -name '__pycache__' -type d -prune -exec rm -rf {} +
find "${STAGING_DIR}" -name '*.pyc' -delete

# Pick an interpreter that actually runs (the Windows Store python3 alias exists but doesn't).
PYTHON=""
for candidate in python3 python; do
  if command -v "${candidate}" >/dev/null 2>&1 && "${candidate}" -c "" >/dev/null 2>&1; then
    PYTHON="${candidate}"
    break
  fi
done
if [ -z "${PYTHON}" ]; then
  echo "package_lambdas.sh: no working python3 or python found" >&2
  exit 1
fi

# Paths go in as arguments so Git Bash on Windows translates them for a native Python.
"${PYTHON}" - "${STAGING_DIR}" "${OUTPUT_ZIP}" <<'PY'
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

staging = Path(sys.argv[1])
output = Path(sys.argv[2])
with ZipFile(output, "w", ZIP_DEFLATED) as archive:
    for path in sorted(staging.rglob("*")):
        if path.is_file():
            archive.write(path, path.relative_to(staging).as_posix())
print(f"Packaged {output}")
PY
