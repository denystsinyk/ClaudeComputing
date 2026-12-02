"""Run starter and reference checks in the isolated runner, never in the generator."""

import io
import json
from typing import Protocol
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from services.generator.package import GeneratedPackage


class ValidationError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class ValidationRunner(Protocol):
    def run(self, job_id: str, archive: bytes, mode: str = "validate") -> dict: ...


def _archive(job_id: str, files: dict[str, str], package: GeneratedPackage) -> bytes:
    buffer = io.BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        archive.writestr("job.json", json.dumps({
            "schema_version": 1, "job_id": job_id, "mode": "validate", "timeout_seconds": 20,
        }))
        for name, source in files.items():
            archive.writestr(f"submission/{name}", source)
        for name, source in {**package.visible_tests, **package.hidden_tests}.items():
            archive.writestr(f"tests/{name}", source)
    return buffer.getvalue()


class PackageValidator:
    def __init__(self, runner: ValidationRunner):
        self.runner = runner

    def validate(self, package: GeneratedPackage) -> None:
        for label, files in (("starter", package.starter_files), ("reference", package.reference_files)):
            job_id = uuid4().hex
            try:
                result = self.runner.run(job_id, _archive(job_id, files, package), "validate")
            except Exception as exc:
                raise ValidationError("validation_unavailable") from exc
            if result.get("job_id") != job_id or result.get("mode") != "validate":
                raise ValidationError("validation_unavailable")
            if result.get("status") != "COMPLETED":
                code = result.get("error", {}).get("code")
                if code in {"timeout", "docker_unavailable", "docker_failed"}:
                    raise ValidationError("validation_unavailable")
                raise ValidationError(f"{label}_invalid")
            summary = result.get("summary", {})
            if label == "starter" and (summary.get("failed", 0) < 1 or summary.get("errors") != 0):
                raise ValidationError("starter_already_solved_or_invalid")
            if label == "reference" and (result.get("verdict") != "PASS" or summary.get("passed", 0) < 1):
                raise ValidationError("reference_tests_failed")
