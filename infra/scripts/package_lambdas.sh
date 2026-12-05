#!/usr/bin/env bash
# Package backend/ for AWS Lambda deployment (preserving the `backend/` package prefix).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BUILD_DIR="${REPO_ROOT}/infra/build"
STAGING_DIR="${BUILD_DIR}/staging"
OUTPUT_ZIP="${BUILD_DIR}/execution_lambdas.zip"

rm -rf "${STAGING_DIR}" "${OUTPUT_ZIP}"
mkdir -p "${STAGING_DIR}/backend"

cp -R "${REPO_ROOT}/backend/"* "${STAGING_DIR}/backend/"
rm -rf \
  "${STAGING_DIR}/backend/.local" \
  "${STAGING_DIR}/backend/tests" \
  "${STAGING_DIR}/backend/__pycache__" \
  "${STAGING_DIR}/backend/aws/__pycache__"
find "${STAGING_DIR}" -name '*.pyc' -delete

python3 - <<PY
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

staging = Path("${STAGING_DIR}")
output = Path("${OUTPUT_ZIP}")
with ZipFile(output, "w", ZIP_DEFLATED) as archive:
    for path in sorted(staging.rglob("*")):
        if path.is_file():
            archive.write(path, path.relative_to(staging))
print(f"Packaged {output}")
PY
