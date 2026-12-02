import io
import json
from zipfile import ZipFile

import pytest

from backend.problem_packages import PackageError
from services.generator.contracts import GenerationRequest
from services.generator.package import GeneratedPackage
from services.generator.validation import PackageValidator, ValidationError


def package_data():
    return {
        "title": "Build a cache", "instructions": "Implement the cache.",
        "starter_files": {"cache.py": "def get():\n    return None\n"},
        "reference_files": {"cache.py": "\n".join(f"# line {i}" for i in range(99)) + "\ndef get(): return 1\n"},
        "visible_tests": {"test_public.py": "from cache import get\ndef test_get(): assert get() == 1\n"},
        "hidden_tests": {"test_private.py": "from cache import get\ndef test_hidden(): assert get() == 1\n"},
    }


def test_options_and_package_reject_untrusted_inputs():
    request = GenerationRequest.parse({"topic": "random", "style": "random", "difficulty": "medium", "duration": 30, "notes": "a cache"})
    assert request.resolved().topic != "random"
    with pytest.raises(ValueError):
        GenerationRequest.parse({"topic": "other", "style": "random", "difficulty": "medium", "duration": 30, "notes": ""})
    data = package_data()
    data["starter_files"] = {"../escape.py": "pass"}
    with pytest.raises(PackageError):
        GeneratedPackage.parse(data)


class FakeRunner:
    def __init__(self, starter, reference):
        self.responses = [starter, reference]
        self.calls = []

    def run(self, job_id, archive, mode):
        with ZipFile(io.BytesIO(archive)) as zipfile:
            self.calls.append((set(zipfile.namelist()), json.loads(zipfile.read("job.json")), zipfile.read("submission/cache.py")))
        result = self.responses.pop(0).copy()
        result.update(job_id=job_id, mode=mode)
        return result


def test_validation_checks_starter_and_reference_with_private_tests():
    runner = FakeRunner(
        {"status": "COMPLETED", "summary": {"failed": 1, "errors": 0}},
        {"status": "COMPLETED", "verdict": "PASS", "summary": {"passed": 2}},
    )
    PackageValidator(runner).validate(GeneratedPackage.parse(package_data()))
    assert len(runner.calls) == 2
    assert "tests/test_private.py" in runner.calls[0][0]
    assert runner.calls[0][2] != runner.calls[1][2]


def test_validation_rejects_collection_error_and_does_not_run_reference():
    runner = FakeRunner({"status": "FAILED", "error": {"code": "test_collection_error"}}, {})
    with pytest.raises(ValidationError, match="starter_invalid"):
        PackageValidator(runner).validate(GeneratedPackage.parse(package_data()))
    assert len(runner.calls) == 1
