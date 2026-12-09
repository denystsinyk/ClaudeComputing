import base64
import io
import json
from urllib.error import HTTPError, URLError

import pytest

from backend import load_test


class ScriptedClient:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    def request(self, *args):
        self.calls.append(args)
        return next(self.responses)


def execute(client, timeout=1):
    return load_test.execution_worker(
        client, "private-token", "/problems/task-store", {"task.py": ""}, "run", timeout, 0
    )


def test_completed_failing_starter_is_a_successful_execution():
    client = ScriptedClient([
        load_test.Response(202, {"jobId": "job-1"}),
        load_test.Response(200, {"status": "QUEUED"}),
        load_test.Response(200, {"status": "RUNNING"}),
        load_test.Response(200, {
            "status": "COMPLETED",
            "result": {"verdict": "FAIL", "summary": {"duration_ms": 100}},
        }),
    ])
    result = execute(client)
    assert result["outcome"] == "completed"
    assert result["verdict"] == "FAIL"
    assert result["runner_duration_ms"] == 100
    assert result["duration_ms"] >= 0
    assert [call[1] for call in client.calls] == ["POST", "GET", "GET", "GET"]


@pytest.mark.parametrize("code", ["active_job_exists", "execution_queue_full"])
def test_capacity_rejection_is_reported_without_retry(code):
    client = ScriptedClient([load_test.Response(409, {"error": {"code": code}})])
    assert execute(client) == {"outcome": "rejected", "unresolved": False}
    assert len(client.calls) == 1


@pytest.mark.parametrize("status", [0, 500, 503])
def test_ambiguous_acceptance_is_not_retried(status):
    client = ScriptedClient([load_test.Response(status, {})])
    assert execute(client) == {"outcome": "request_failed", "unresolved": True}
    assert len(client.calls) == 1


def test_job_failure_is_separate_from_http_success():
    client = ScriptedClient([
        load_test.Response(202, {"jobId": "job-1"}),
        load_test.Response(200, {"status": "FAILED", "result": {"verdict": None}}),
    ])
    assert execute(client)["outcome"] == "failed"


def test_poll_auth_failure_marks_job_unresolved():
    client = ScriptedClient([
        load_test.Response(202, {"jobId": "job-1"}),
        load_test.Response(401, {"error": {"code": "unauthorized"}}),
    ])
    assert execute(client) == {"outcome": "poll_failed", "unresolved": True}


@pytest.mark.parametrize("result", [["unexpected"], {}, {"verdict": "PASS", "summary": [1]}])
def test_malformed_completed_result_is_not_counted_as_success(result):
    client = ScriptedClient([
        load_test.Response(202, {"jobId": "job-1"}),
        load_test.Response(200, {"status": "COMPLETED", "result": result}),
    ])
    assert execute(client) == {"outcome": "invalid_job_result", "unresolved": False}


def test_deadline_does_not_resubmit_job(monkeypatch):
    ticks = iter([0, 2])
    monkeypatch.setattr(load_test.time, "monotonic", lambda: next(ticks))
    client = ScriptedClient([load_test.Response(202, {"jobId": "job-1"})])
    assert execute(client) == {"outcome": "timed_out", "unresolved": True}
    assert len(client.calls) == 1


def test_summaries_keep_http_failures_and_job_failures_visible():
    samples = [
        {"endpoint": "run", "status": 202, "duration_ms": 100, "ok": True, "error": ""},
        {"endpoint": "run", "status": 409, "duration_ms": 10,
         "ok": False, "error": "execution_queue_full"},
    ]
    jobs = [
        {"outcome": "completed", "unresolved": False, "duration_ms": 5000,
         "runner_duration_ms": 200, "verdict": "FAIL"},
        {"outcome": "rejected", "unresolved": False},
        {"outcome": "failed", "unresolved": False, "duration_ms": 6000},
    ]
    stage = load_test.summarize(3, 10, samples, jobs)
    assert stage["http_failure_percent"] == 50
    assert stage["requests_per_second"] == 0.2
    assert stage["job_outcomes"] == {"completed": 1, "rejected": 1, "failed": 1}
    assert stage["completed_job_latency"]["count"] == 1
    assert stage["endpoints"]["run"]["successful_latency"]["p50_ms"] == 100
    assert load_test.distribution([]) == {}


def jwt(subject):
    payload = json.dumps({"iss": "issuer", "sub": subject}).encode()
    return "header." + base64.urlsafe_b64encode(payload).decode().rstrip("=") + ".signature"


def test_execution_requires_distinct_users_even_with_different_tokens():
    assert load_test.distinct_identities([jwt("alice"), jwt("bob")])
    assert not load_test.distinct_identities([jwt("alice"), jwt("alice") + "extra"])
    assert not load_test.distinct_identities(["local-token"])
    assert not load_test.distinct_identities([jwt([])])


@pytest.mark.parametrize("url", [
    "http://example.com", "https://user:password@example.com", "https://example.com?token=secret",
])
def test_disallow_insecure_or_credential_bearing_urls(url):
    with pytest.raises(ValueError):
        load_test.Client(url, 1)


def test_http_metrics_do_not_retain_tokens_or_response_bodies(monkeypatch):
    class HttpResponse(io.BytesIO):
        code = 200

    class Opener:
        def open(self, request, timeout):
            assert request.get_header("Authorization") == "Bearer private-token"
            return HttpResponse(b'{"files":{"secret.py":"private-source"}}')

    monkeypatch.setattr(load_test, "build_opener", lambda handler: Opener())
    client = load_test.Client("https://example.com", 1)
    result = client.request("private-token", "GET", "/problems/task-store", "problem")
    assert result.status == 200
    serialized = json.dumps(client.samples)
    assert "private-token" not in serialized
    assert "private-source" not in serialized
    assert client.samples[0]["ok"]
    assert load_test.NoRedirect().redirect_request(None, None, 302, None, None, None) is None


@pytest.mark.parametrize("failure", [
    URLError("private transport details"),
    HTTPError("https://example.com", 401, "Unauthorized", {},
              io.BytesIO(b'{"error":{"code":"unauthorized"}}')),
])
def test_http_and_transport_errors_are_counted(monkeypatch, failure):
    class Opener:
        def open(self, request, timeout):
            raise failure

    monkeypatch.setattr(load_test, "build_opener", lambda handler: Opener())
    client = load_test.Client("https://example.com", 1)
    client.request("private-token", "GET", "/problems", "catalog")
    assert not client.samples[0]["ok"]
    assert client.samples[0]["error"] in {"transport_error", "unauthorized"}


def test_unresolved_jobs_stop_later_stages_and_save_report(tmp_path, monkeypatch):
    class UnresolvedClient:
        def __init__(self, base_url, timeout):
            self.base_url = base_url
            self.samples = []

        def request(self, token, method, path, label, body=None):
            if label == "preflight":
                return load_test.Response(200, {"files": {"task.py": ""}})
            assert method == "POST"
            self.samples.append({"endpoint": label, "status": 0, "duration_ms": 1,
                                 "ok": False, "error": "transport_error"})
            return load_test.Response(0, {})

    monkeypatch.setattr(load_test, "Client", UnresolvedClient)
    token_file = tmp_path / "tokens.json"
    token_file.write_text(json.dumps([jwt("alice"), jwt("bob")]))
    output = tmp_path / "results"
    assert load_test.main([
        "--base-url", "https://example.com", "--scenario", "execution",
        "--users", "1", "2", "--tokens-file", str(token_file), "--output", str(output),
    ]) == 1
    report = json.loads((output / "summary.json").read_text())
    assert len(report["stages"]) == 1
    assert report["stages"][0]["unresolved_jobs"] == 1
    assert "tokens" not in report
    assert (output / "report.md").exists()
