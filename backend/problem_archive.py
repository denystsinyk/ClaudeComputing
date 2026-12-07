"""Serialize one validated problem package as a private catalog ZIP."""

import io
import json
import stat
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from backend.problem_packages import (
    MAX_FILE_GROUP_SIZE,
    MAX_SOURCE_BYTES,
    PackageError,
    ProblemPackage,
    decode_package_text,
    parse_problem,
)

MAX_PACKAGE_FILES = 4 * MAX_FILE_GROUP_SIZE + 2
MAX_PACKAGE_ZIP_BYTES = (MAX_PACKAGE_FILES + 1) * MAX_SOURCE_BYTES


def build_problem_zip(package: ProblemPackage) -> bytes:
    starter = {f"starter/{name}": source for name, source in package.starter_files.items()}
    reference = {f"reference/{name}": source for name, source in package.reference_files.items()}
    manifest = {
        "schema_version": 1,
        "id": package.id,
        "title": package.title,
        "difficulty": package.difficulty,
        "language": "python",
        "estimated_minutes": package.estimated_minutes,
        "instructions": "instructions.md",
        "starter_files": sorted(starter),
        "visible_tests": sorted(package.visible_tests),
        "hidden_tests": sorted(package.hidden_tests),
        "reference_files": {
            f"starter/{name}": f"reference/{name}" for name in package.reference_files
        },
    }
    files = {
        "manifest.json": json.dumps(manifest, sort_keys=True, ensure_ascii=False),
        "instructions.md": package.instructions,
        **starter,
        **reference,
        **package.visible_tests,
        **package.hidden_tests,
    }
    buffer = io.BytesIO()
    with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as archive:
        for name, contents in sorted(files.items()):
            archive.writestr(name, contents)
    return buffer.getvalue()


def read_problem_zip(problem_id: str, data: bytes) -> ProblemPackage:
    if len(data) > MAX_PACKAGE_ZIP_BYTES:
        raise PackageError("problem archive too large")
    try:
        with ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_PACKAGE_FILES:
                raise PackageError("too many problem archive files")
            names = set(archive.namelist())
            if len(entries) != len(names) or any(
                entry.filename != entry.orig_filename
                or entry.is_dir()
                or stat.S_ISLNK(entry.external_attr >> 16)
                for entry in entries
            ):
                raise PackageError("invalid problem archive entry")
            used: set[str] = set()

            def read_text(name: str, limit: int) -> str:
                if name not in names:
                    raise PackageError("missing problem archive file")
                used.add(name)
                with archive.open(name) as source:
                    return decode_package_text(source.read(limit + 1), limit)

            package = parse_problem(problem_id, read_text)
            if used != names:
                raise PackageError("unexpected problem archive files")
            return package
    except (BadZipFile, RuntimeError, ValueError, OSError) as exc:
        raise PackageError("invalid problem archive") from exc
