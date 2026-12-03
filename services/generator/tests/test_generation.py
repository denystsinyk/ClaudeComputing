import io
import json
import os
import socket
import ssl
import urllib.error
from zipfile import ZipFile

import pytest

from backend.problem_packages import PackageError
from backend.jobs import LocalDockerExecutor
from services.generator.contracts import GenerationRequest
from services.generator.package import GeneratedPackage
from services.generator.provider import GeminiProvider, GroqProvider, NemotronProvider, OpenAIProvider, OpenRouterProvider, ProviderError
from services.generator.validation import PackageValidator, ValidationError
from services.runner.runner import process_archive


def package_data():
    return {
        "title": "Build a cache", "instructions": "Implement the cache.",
        "starter_files": {"cache.py": "def get():\n    return None\n"},
        "reference_files": {"cache.py": "\n".join(f"def helper_{i}(): return {i}" for i in range(99)) + "\ndef get(): return 1\n"},
        "visible_tests": {"test_public.py": "from cache import get\ndef test_get(): assert get() == 1\n"},
        "hidden_tests": {"test_private.py": "from cache import get\ndef test_hidden(): assert get() == 1\n"},
    }


def test_options_and_package_reject_untrusted_inputs():
    assert GenerationRequest.parse({}).duration == 30
    request = GenerationRequest.parse({"topic": "random", "style": "random", "difficulty": "medium", "duration": 30, "notes": "a cache"})
    assert request.resolved().topic != "random"
    with pytest.raises(ValueError):
        GenerationRequest.parse({"topic": "other", "style": "random", "difficulty": "medium", "duration": 30, "notes": ""})
    data = package_data()
    data["starter_files"] = {"../escape.py": "pass"}
    with pytest.raises(PackageError):
        GeneratedPackage.parse(data)
    data = package_data()
    data["reference_files"]["cache.py"] = "import requests\n" + data["reference_files"]["cache.py"]
    with pytest.raises(PackageError, match="external dependency"):
        GeneratedPackage.parse(data)
    data = package_data()
    data["reference_files"]["cache.py"] = "import pytest\n" + data["reference_files"]["cache.py"]
    with pytest.raises(PackageError, match="external dependency"):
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


def test_generated_fixture_passes_real_runner_validation():
    class TrustedFixtureRunner:
        def run(self, job_id, archive, mode):
            return process_archive(archive)

    PackageValidator(TrustedFixtureRunner()).validate(GeneratedPackage.parse(package_data()))


@pytest.mark.skipif(os.environ.get("SUDOSOLVER_DOCKER_TEST") != "1", reason="opt-in Docker integration")
def test_generated_fixture_passes_isolated_docker_validation():
    PackageValidator(LocalDockerExecutor()).validate(GeneratedPackage.parse(package_data()))


def test_openai_adapter_sends_bounded_request_and_sanitizes_errors(monkeypatch):
    calls = []

    def fake_urlopen(request, timeout):
        calls.append((request, timeout))
        return io.BytesIO(json.dumps({"status": "completed", "output": [
            {"content": [{"type": "output_text", "text": json.dumps(package_data())}]}
        ]}).encode())

    monkeypatch.setattr("services.generator.provider.urllib.request.urlopen", fake_urlopen)
    request = GenerationRequest.parse({"topic": "concurrency", "style": "debugging", "difficulty": "medium", "duration": 30, "notes": "a race"})
    result = OpenAIProvider().generate("sk-test", request)
    assert result["title"] == "Build a cache"
    assert calls[0][0].get_header("Authorization") == "Bearer sk-test"
    assert calls[0][1] == 90

    def unauthorized(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 401, "secret response", {}, None)

    monkeypatch.setattr("services.generator.provider.urllib.request.urlopen", unauthorized)
    with pytest.raises(ProviderError, match="openai_invalid_key"):
        OpenAIProvider().generate("sk-test", request)


def test_gemini_adapter_uses_key_header_and_json_mode(monkeypatch):
    calls = []
    def fake_urlopen(request, timeout):
        calls.append((request, timeout))
        return io.BytesIO(json.dumps({"candidates": [{"finishReason": "STOP", "content": {"parts": [
            {"text": json.dumps(package_data())}
        ]}}]}).encode())
    monkeypatch.setattr("services.generator.provider.urllib.request.urlopen", fake_urlopen)
    request = GenerationRequest.parse({"provider": "gemini"})
    result = GeminiProvider().generate("gemini-test", request)
    assert result["title"] == "Build a cache"
    sent = json.loads(calls[0][0].data)
    assert sent["generationConfig"]["responseMimeType"] == "application/json"
    assert calls[0][0].get_header("X-goog-api-key") == "gemini-test"
    assert "gemini-3.6-flash:generateContent" in calls[0][0].full_url
    assert calls[0][1] == 90

    with pytest.raises(ValueError, match="unsupported Gemini free-tier model"):
        GeminiProvider("gemini-4-carbon")

    def limited(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 429, "private", {}, None)
    monkeypatch.setattr("services.generator.provider.urllib.request.urlopen", limited)
    with pytest.raises(ProviderError, match="gemini_rate_limited"):
        GeminiProvider().generate("gemini-test", request)

    def truncated(request, timeout):
        return io.BytesIO(b'{"candidates":[{"finishReason":"MAX_TOKENS"}]}')
    monkeypatch.setattr("services.generator.provider.urllib.request.urlopen", truncated)
    with pytest.raises(ProviderError, match="gemini_invalid_response"):
        GeminiProvider().generate("gemini-test", request)


@pytest.mark.parametrize("status,code", [
    (400, "gemini_request_rejected"),
    (401, "gemini_invalid_key"),
    (403, "gemini_project_unavailable"),
    (402, "gemini_payment_required"),
    (404, "gemini_model_unavailable"),
    (429, "gemini_rate_limited"),
    (503, "gemini_service_unavailable"),
])
def test_gemini_http_failures_are_categorized_without_provider_details(monkeypatch, status, code):
    def rejected(call, timeout):
        raise urllib.error.HTTPError(call.full_url, status, "private provider response", {}, None)
    monkeypatch.setattr("services.generator.provider.urllib.request.urlopen", rejected)
    with pytest.raises(ProviderError) as failure:
        GeminiProvider().generate("gemini-test", GenerationRequest.parse({"provider": "gemini"}))
    assert failure.value.code == code
    assert "private" not in str(failure.value)


@pytest.mark.parametrize("reason,code", [
    (ssl.SSLCertVerificationError("private certificate detail"), "gemini_tls_error"),
    (socket.gaierror("private DNS detail"), "gemini_dns_error"),
    (TimeoutError("private timeout detail"), "gemini_connection_timeout"),
    (ConnectionResetError("private reset detail"), "gemini_connection_closed"),
    (OSError("private transport detail"), "gemini_connection_error"),
])
def test_gemini_transport_failures_are_categorized_without_details(monkeypatch, reason, code):
    def failed(call, timeout):
        raise urllib.error.URLError(reason)
    monkeypatch.setattr("services.generator.provider.urllib.request.urlopen", failed)
    with pytest.raises(ProviderError) as failure:
        GeminiProvider().generate("gemini-test", GenerationRequest.parse({"provider": "gemini"}))
    assert failure.value.code == code
    assert "private" not in str(failure.value)


def test_groq_adapter_uses_free_model_json_mode_and_bounded_output(monkeypatch):
    calls = []

    def fake_urlopen(call, timeout):
        calls.append((call, timeout))
        return io.BytesIO(json.dumps({"choices": [{"finish_reason": "stop", "message": {
            "content": json.dumps(package_data())
        }}]}).encode())

    monkeypatch.setattr("services.generator.provider.urllib.request.urlopen", fake_urlopen)
    request = GenerationRequest.parse({"provider": "groq", "topic": "systems_concepts"})
    result = GroqProvider().generate("groq-test", request)
    assert result["title"] == "Build a cache"
    call, timeout = calls[0]
    assert call.full_url == "https://api.groq.com/openai/v1/chat/completions"
    assert call.get_header("Authorization") == "Bearer groq-test"
    assert timeout == 90
    payload = json.loads(call.data)
    assert payload["model"] == "openai/gpt-oss-120b"
    assert payload["response_format"] == {"type": "json_object"}
    assert payload["max_tokens"] == 5500
    assert "groq-test" not in json.dumps(payload)
    assert request.resolved().provider == "groq"


@pytest.mark.parametrize("status,code", [
    (400, "groq_request_rejected"), (401, "groq_invalid_key"),
    (404, "groq_model_unavailable"), (429, "groq_rate_limited"),
    (503, "groq_unavailable"),
])
def test_groq_http_failures_are_safe(monkeypatch, status, code):
    def rejected(call, timeout):
        raise urllib.error.HTTPError(call.full_url, status, "private provider response", {}, None)

    monkeypatch.setattr("services.generator.provider.urllib.request.urlopen", rejected)
    with pytest.raises(ProviderError) as failure:
        GroqProvider().generate("groq-test", GenerationRequest.parse({"provider": "groq"}))
    assert failure.value.code == code
    assert "private" not in str(failure.value)


def test_groq_rejects_truncated_response(monkeypatch):
    def truncated(call, timeout):
        return io.BytesIO(b'{"choices":[{"finish_reason":"length","message":{"content":"{}"}}]}')

    monkeypatch.setattr("services.generator.provider.urllib.request.urlopen", truncated)
    with pytest.raises(ProviderError, match="groq_invalid_response"):
        GroqProvider().generate("groq-test", GenerationRequest.parse({"provider": "groq"}))


def test_nemotron_adapter_uses_free_model_json_mode_and_bounded_output(monkeypatch):
    calls = []

    def fake_urlopen(call, timeout):
        calls.append((call, timeout))
        return io.BytesIO(json.dumps({"choices": [{"finish_reason": "stop", "message": {
            "content": json.dumps(package_data())
        }}]}).encode())

    monkeypatch.setattr("services.generator.provider.urllib.request.urlopen", fake_urlopen)
    request = GenerationRequest.parse({"provider": "nemotron", "topic": "systems_concepts"})
    result = NemotronProvider().generate("nemotron-test", request)
    assert result["title"] == "Build a cache"
    call, timeout = calls[0]
    assert call.full_url == "https://integrate.api.nvidia.com/v1/chat/completions"
    assert call.get_header("Authorization") == "Bearer nemotron-test"
    assert timeout == 90
    payload = json.loads(call.data)
    assert payload["model"] == "nvidia/nemotron-3.5-lightning-30b-a3b"
    assert payload["response_format"] == {"type": "json_object"}
    assert payload["max_tokens"] == 8192
    assert "nemotron-test" not in json.dumps(payload)
    assert request.resolved().provider == "nemotron"


def test_nemotron_model_env_var_override(monkeypatch):
    monkeypatch.setenv("SUDOSOLVER_NEMOTRON_MODEL", "nvidia/nemotron-3-nano-30b-a3b")
    provider = NemotronProvider()
    assert provider.model == "nvidia/nemotron-3-nano-30b-a3b"


@pytest.mark.parametrize("status,code", [
    (400, "nemotron_request_rejected"), (401, "nemotron_invalid_key"),
    (404, "nemotron_model_unavailable"), (410, "nemotron_model_end_of_life"),
    (429, "nemotron_rate_limited"), (503, "nemotron_unavailable"),
])
def test_nemotron_http_failures_are_safe(monkeypatch, status, code):
    def rejected(call, timeout):
        raise urllib.error.HTTPError(call.full_url, status, "private provider response", {}, None)

    monkeypatch.setattr("services.generator.provider.urllib.request.urlopen", rejected)
    with pytest.raises(ProviderError) as failure:
        NemotronProvider().generate("nemotron-test", GenerationRequest.parse({"provider": "nemotron"}))
    assert failure.value.code == code
    assert "private" not in str(failure.value)


def test_nemotron_rejects_truncated_response(monkeypatch):
    def truncated(call, timeout):
        return io.BytesIO(b'{"choices":[{"finish_reason":"length","message":{"content":"{}"}}]}')

    monkeypatch.setattr("services.generator.provider.urllib.request.urlopen", truncated)
    with pytest.raises(ProviderError, match="nemotron_output_truncated"):
        NemotronProvider().generate("nemotron-test", GenerationRequest.parse({"provider": "nemotron"}))


def test_nemotron_rejects_incomplete_response(monkeypatch):
    def incomplete(call, timeout):
        return io.BytesIO(b'{"choices":[{"finish_reason":"content_filter","message":{"content":"{}"}}]}')

    monkeypatch.setattr("services.generator.provider.urllib.request.urlopen", incomplete)
    with pytest.raises(ProviderError, match="nemotron_incomplete"):
        NemotronProvider().generate("nemotron-test", GenerationRequest.parse({"provider": "nemotron"}))


def test_openrouter_adapter_uses_free_router_and_bounded_output(monkeypatch):
    calls = []

    def fake_urlopen(call, timeout):
        calls.append((call, timeout))
        return io.BytesIO(json.dumps({"choices": [{"finish_reason": "stop", "message": {
            "content": json.dumps(package_data())
        }}]}).encode())

    monkeypatch.setattr("services.generator.provider.urllib.request.urlopen", fake_urlopen)
    request = GenerationRequest.parse({"provider": "openrouter", "topic": "systems_concepts"})
    result = OpenRouterProvider().generate("openrouter-test", request)
    assert result["title"] == "Build a cache"
    call, timeout = calls[0]
    assert call.full_url == "https://openrouter.ai/api/v1/chat/completions"
    assert call.get_header("Authorization") == "Bearer openrouter-test"
    assert timeout == 90
    payload = json.loads(call.data)
    assert payload["model"] == "openrouter/free"
    assert payload["response_format"] == {"type": "json_object"}
    assert payload["max_tokens"] == 5500
    assert "openrouter-test" not in json.dumps(payload)
    assert request.resolved().provider == "openrouter"


@pytest.mark.parametrize("status,code", [
    (400, "openrouter_request_rejected"), (401, "openrouter_invalid_key"),
    (404, "openrouter_model_unavailable"), (429, "openrouter_rate_limited"),
    (503, "openrouter_unavailable"),
])
def test_openrouter_http_failures_are_safe(monkeypatch, status, code):
    def rejected(call, timeout):
        raise urllib.error.HTTPError(call.full_url, status, "private provider response", {}, None)

    monkeypatch.setattr("services.generator.provider.urllib.request.urlopen", rejected)
    with pytest.raises(ProviderError) as failure:
        OpenRouterProvider().generate("openrouter-test", GenerationRequest.parse({"provider": "openrouter"}))
    assert failure.value.code == code
    assert "private" not in str(failure.value)


def test_openrouter_rejects_truncated_response(monkeypatch):
    def truncated(call, timeout):
        return io.BytesIO(b'{"choices":[{"finish_reason":"length","message":{"content":"{}"}}]}')

    monkeypatch.setattr("services.generator.provider.urllib.request.urlopen", truncated)
    with pytest.raises(ProviderError, match="openrouter_output_truncated"):
        OpenRouterProvider().generate("openrouter-test", GenerationRequest.parse({"provider": "openrouter"}))


def test_openrouter_rejects_incomplete_response(monkeypatch):
    def incomplete(call, timeout):
        return io.BytesIO(b'{"choices":[{"finish_reason":"content_filter","message":{"content":"{}"}}]}')

    monkeypatch.setattr("services.generator.provider.urllib.request.urlopen", incomplete)
    with pytest.raises(ProviderError, match="openrouter_incomplete"):
        OpenRouterProvider().generate("openrouter-test", GenerationRequest.parse({"provider": "openrouter"}))
