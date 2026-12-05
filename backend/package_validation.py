"""Check a problem package through the isolated runner before adding it to the catalog."""

import argparse
import io
import json
from pathlib import Path
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from backend.jobs import DockerRunError, LocalDockerExecutor
from backend.ports import Executor
from backend.problem_packages import PackageError, ProblemPackage, load_problem


class ValidationError(Exception):
    """The runner could not confirm that the exercise is solvable."""


def _archive(job_id: str, files: dict[str, str], package: ProblemPackage) -> bytes:
    buffer = io.BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        archive.writestr("job.json", json.dumps({
            "schema_version": 1, "job_id": job_id, "mode": "validate", "timeout_seconds": 20,
        }))
        for name, source in files.items():
            archive.writestr(f"submission/{name}", source)
        for name, source in {**package.visible_tests, **package.hidden_tests}.items():
            archive.writestr(name, source)
    return buffer.getvalue()


class PackageValidator:
    def __init__(self, runner: Executor):
        self.runner = runner

    def validate(self, package: ProblemPackage) -> None:
        reference = {**package.starter_files, **package.reference_files}
        for label, files in (("starter", package.starter_files), ("reference", reference)):
            job_id = uuid4().hex
            try:
                result = self.runner.run(job_id, _archive(job_id, files, package), "validate")
            except DockerRunError as exc:
                raise ValidationError(f"{label}: {exc.code}") from exc
            if result.get("job_id") != job_id or result.get("mode") != "validate":
                raise ValidationError(f"{label}: invalid_runner_result")
            if result.get("status") != "COMPLETED":
                code = result.get("error", {}).get("code", "invalid_runner_result")
                raise ValidationError(f"{label}: {code}")
            summary = result.get("summary", {})
            if label == "starter" and (summary.get("failed", 0) < 1 or summary.get("errors") != 0):
                raise ValidationError("starter must fail at least one test without test errors")
            if label == "reference" and (result.get("verdict") != "PASS" or summary.get("passed", 0) < 1):
                raise ValidationError("reference must pass all visible and hidden tests")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("problem_id", help="problem directory name under examples/")
    args = parser.parse_args()
    examples = Path(__file__).resolve().parents[1] / "examples"
    try:
        package = load_problem(examples, args.problem_id)
        PackageValidator(LocalDockerExecutor()).validate(package)
    except (PackageError, ValidationError) as exc:
        parser.exit(1, f"{args.problem_id}: validation failed: {exc}\n")
    print(f"{package.id}: starter fails as expected and reference passes all tests")


if __name__ == "__main__":
    main()
