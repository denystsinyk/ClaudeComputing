import io
import json
import urllib.error
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from build_example_job import build_job
import runner
from runner import RunnerError, process_archive, read_input, write_result


def make_job(files: dict[str, str], *, mode: str = "run", timeout: int = 10) -> bytes:
    buffer = io.BytesIO()
    metadata = {"schema_version": 1, "job_id": "test-job", "mode": mode, "timeout_seconds": timeout}
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        archive.writestr("job.json", json.dumps(metadata))
        for name, contents in files.items():
            archive.writestr(name, contents)
    return buffer.getvalue()


def test_reference_passes_visible_tests() -> None:
    result = process_archive(build_job("run", "reference", "test-job"))

    assert result["status"] == "COMPLETED"
    assert result["verdict"] == "PASS"
    assert result["summary"]["passed"] == 4
    assert len(result["tests"]) == 4


def test_starter_fails_visible_tests() -> None:
    result = process_archive(build_job("run", "starter", "test-job"))

    assert result["status"] == "COMPLETED"
    assert result["verdict"] == "FAIL"
    assert result["summary"]["failed"] == 4
    assert all(test["message"] for test in result["tests"])


def test_submission_result_does_not_reveal_hidden_test_details() -> None:
    result = process_archive(build_job("submit", "reference", "test-job"))

    assert result["status"] == "COMPLETED"
    assert result["verdict"] == "PASS"
    assert result["summary"]["passed"] == 5
    assert "tests" not in result
    assert "hidden_cases" not in json.dumps(result)


def test_failed_submission_still_hides_hidden_test_details() -> None:
    result = process_archive(build_job("submit", "starter", "test-job"))

    assert result["status"] == "COMPLETED"
    assert result["verdict"] == "FAIL"
    assert result["summary"]["failed"] > 0
    assert "tests" not in result
    assert "hidden_cases" not in json.dumps(result)


def test_archive_path_traversal_is_rejected() -> None:
    archive = make_job(
        {
            "submission/task.py": "pass",
            "tests/cases.py": "def test_ok(): assert True",
            "submission/../escaped.py": "pass",
        }
    )

    with pytest.raises(RunnerError, match="invalid_archive_path"):
        process_archive(archive)


def test_missing_tests_are_rejected() -> None:
    with pytest.raises(RunnerError, match="missing_tests"):
        process_archive(make_job({"submission/task.py": "pass"}))


def test_invalid_job_metadata_is_rejected() -> None:
    archive = make_job(
        {
            "submission/task.py": "pass",
            "tests/cases.py": "def test_ok(): assert True",
        },
        timeout=0,
    )

    with pytest.raises(RunnerError, match="invalid_job_metadata"):
        process_archive(archive)


def test_timeout_is_a_failed_job() -> None:
    archive = make_job(
        {
            "submission/task.py": "pass",
            "tests/cases.py": "def test_hangs():\n    while True:\n        pass\n",
        },
        timeout=1,
    )

    result = process_archive(archive)

    assert result["status"] == "FAILED"
    assert result["error"] == {"code": "timeout"}


@pytest.mark.parametrize("source,expected", [
    ("def broken(:\n", "invalid_python_syntax"),
    ("raise RuntimeError('import failure')\n", "test_collection_error"),
])
def test_validation_rejects_syntax_and_collection_errors(source: str, expected: str) -> None:
    result = process_archive(make_job({
        "submission/task.py": source,
        "tests/test_cases.py": "import task\ndef test_case(): assert True\n",
    }, mode="validate"))
    assert result["status"] == "FAILED"
    assert result["error"]["code"] == expected


def test_validation_distinguishes_actual_failures_from_errors() -> None:
    result = process_archive(make_job({
        "submission/task.py": "def value(): return 0\n",
        "tests/test_cases.py": "from task import value\ndef test_case(): assert value() == 1\n",
    }, mode="validate"))
    assert result["status"] == "COMPLETED"
    assert result["summary"]["failed"] == 1
    assert result["summary"]["errors"] == 0


def test_user_code_does_not_inherit_host_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "not-for-submitted-code")
    archive = make_job(
        {
            "submission/task.py": "pass",
            "tests/cases.py": (
                "import os\n"
                "def test_environment():\n"
                "    assert 'AWS_SECRET_ACCESS_KEY' not in os.environ\n"
                "    assert 'RUNNER_INPUT' not in os.environ\n"
            ),
        }
    )

    assert process_archive(archive)["verdict"] == "PASS"


def test_https_transport_uses_get_and_json_put(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = []

    def fake_urlopen(request, timeout):
        requests.append((request, timeout))
        return io.BytesIO(b"job bytes")

    monkeypatch.setattr("runner.urllib.request.urlopen", fake_urlopen)

    assert read_input("https://example.invalid/input") == b"job bytes"
    write_result("https://example.invalid/output", {"status": "COMPLETED"})

    assert requests[0][0] == "https://example.invalid/input"
    assert requests[1][0].get_method() == "PUT"
    assert requests[1][0].get_header("Content-type") == "application/json"
    assert json.loads(requests[1][0].data) == {"status": "COMPLETED"}


def test_https_put_retries_transient_server_error(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts = 0

    def flaky_urlopen(request, timeout):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise urllib.error.HTTPError(request.full_url, 503, "unavailable", {}, None)
        return io.BytesIO(b"")

    monkeypatch.setattr("runner.urllib.request.urlopen", flaky_urlopen)
    monkeypatch.setattr("runner.time.sleep", lambda _: None)

    write_result("https://example.invalid/output?X-Amz-Signature=secret", {"status": "COMPLETED"})
    assert attempts == 2


def test_https_put_failure_raises_sanitized_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def failing_urlopen(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 403, "denied", {}, None)

    monkeypatch.setattr("runner.urllib.request.urlopen", failing_urlopen)

    with pytest.raises(RunnerError, match="output_upload_failed") as exc_info:
        write_result("https://example.invalid/output?X-Amz-Signature=secret", {"status": "COMPLETED"})
    assert "secret" not in str(exc_info.value)


def test_main_emits_structured_log_without_code_or_urls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    input_zip = tmp_path / "job.zip"
    output_json = tmp_path / "result.json"
    input_zip.write_bytes(build_job("submit", "reference", "log-job-1"))

    monkeypatch.setenv("RUNNER_INPUT", str(input_zip))
    monkeypatch.setenv("RUNNER_OUTPUT", str(output_json))
    monkeypatch.setenv("SUDOSOLVER_JOB_ID", "log-job-1")

    assert runner.main() == 0
    captured = capsys.readouterr()
    log_entry = json.loads(captured.err.strip().splitlines()[-1])

    assert log_entry["service"] == "sudosolver-runner"
    assert log_entry["event"] == "runner_finished"
    assert log_entry["jobId"] == "log-job-1"
    assert log_entry["mode"] == "submit"
    assert log_entry["status"] == "COMPLETED"
    assert log_entry["verdict"] == "PASS"
    assert isinstance(log_entry["duration_ms"], int)
    assert "hidden_cases" not in captured.err
    assert "TaskStore" not in captured.err
