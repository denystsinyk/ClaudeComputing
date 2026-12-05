from dataclasses import replace
from pathlib import Path

import pytest

from backend.package_validation import PackageValidator, ValidationError
from backend.problem_packages import ProblemPackage, load_problem
from services.runner.runner import process_archive


class TrustedFixtureRunner:
    def run(self, job_id: str, archive: bytes, mode: str) -> dict:
        return process_archive(archive)


@pytest.fixture
def task_store() -> ProblemPackage:
    examples = Path(__file__).resolve().parents[2] / "examples"
    return load_problem(examples, "task-store")


def test_validates_starter_and_reference_with_unchanged_helper(task_store: ProblemPackage) -> None:
    PackageValidator(TrustedFixtureRunner()).validate(task_store)


def test_rejects_already_solved_starter(task_store: ProblemPackage) -> None:
    reference = {**task_store.starter_files, **task_store.reference_files}
    solved = replace(task_store, starter_files=reference)
    with pytest.raises(ValidationError, match="starter must fail"):
        PackageValidator(TrustedFixtureRunner()).validate(solved)


def test_rejects_reference_that_fails_hidden_tests(task_store: ProblemPackage) -> None:
    hidden_tests = {"tests/hidden_cases.py": b"def test_reference_requirement():\n    assert False\n"}
    with pytest.raises(ValidationError, match="reference must pass"):
        PackageValidator(TrustedFixtureRunner()).validate(replace(task_store, hidden_tests=hidden_tests))
