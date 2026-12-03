import json
import os
from pathlib import Path

import pytest

from backend.api import Api, TokenAuth
from backend.execution import JobLifecycle, LocalDispatcher
from backend.generated_packages import LocalGeneratedPackages
from backend.generation import GenerationJobs, GenerationService, MemoryKeys
from backend.jobs import JobStore, LocalDockerExecutor
from backend.submissions import LocalSubmissionStore
from backend.workspaces import LocalWorkspaceStore
from services.generator.package import GeneratedPackage
from services.generator.provider import ProviderError
from services.generator.validation import ValidationError
from services.generator.validation import PackageValidator


EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
OPTIONS = {"topic": "systems_concepts", "style": "codebase_extension", "difficulty": "medium",
           "duration": 30, "notes": "a cache"}


def generated_data():
    return {
        "title": "Cache", "instructions": "Implement a cache.",
        "starter_files": {"cache.py": "def get(): return None\n"},
        "reference_files": {"cache.py": "\n".join(f"def helper_{n}(): return {n}" for n in range(99)) + "\ndef get(): return 1\n"},
        "visible_tests": {"test_public.py": "from cache import get\ndef test_get(): assert get() == 1\n"},
        "hidden_tests": {"test_private.py": "from cache import get\ndef test_secret(): assert get() == 1\n"},
    }


class ManualScheduler:
    def __init__(self):
        self.tasks = []

    def submit(self, fn, *args):
        self.tasks.append((fn, args))

    def run_next(self):
        fn, args = self.tasks.pop(0)
        fn(*args)
        return fn, args


class FakeProvider:
    def __init__(self):
        self.calls = []
        self.responses = [generated_data()]

    def generate(self, key, request, previous=None, feedback=None):
        self.calls.append((key, request, previous, feedback))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class FakeValidator:
    def __init__(self):
        self.calls = []
        self.failures = []

    def validate(self, package):
        self.calls.append(package)
        if self.failures:
            raise ValidationError(self.failures.pop(0))


@pytest.fixture
def system(tmp_path):
    keys, jobs = MemoryKeys(), GenerationJobs()
    packages = LocalGeneratedPackages(tmp_path / "generated")
    provider, validator, scheduler = FakeProvider(), FakeValidator(), ManualScheduler()
    generation = GenerationService(jobs, keys, packages, provider, validator, scheduler, capacity=2)
    lifecycle = JobLifecycle(JobStore(), LocalSubmissionStore(tmp_path / "submissions.sqlite3"))
    api = Api(EXAMPLES, TokenAuth({"alice-token": "alice", "bob-token": "bob"}), lifecycle,
              LocalDispatcher(None, scheduler, lifecycle), LocalWorkspaceStore(tmp_path / "workspaces.sqlite3"),
              generation, packages, keys)
    return api, keys, packages, provider, validator, scheduler


def call(api, method, path, body=None, token="alice-token"):
    return api.handle(method, path, f"Bearer {token}", json.dumps(body).encode() if body is not None else b"")


def queue(api):
    response = call(api, "POST", "/problems/generate", OPTIONS)
    assert response.status == 202
    return response.payload["jobId"]


def test_private_publication_and_every_access_route(system):
    api, keys, packages, provider, validator, scheduler = system
    assert call(api, "GET", "/settings/keys/openai").payload == {"connected": False}
    assert call(api, "PUT", "/settings/keys/openai", {"key": "sk-test"}).payload == {"connected": True}
    assert "sk-test" not in json.dumps(call(api, "GET", "/settings/keys/openai").payload)
    job_id = queue(api)
    assert call(api, "GET", f"/jobs/{job_id}", token="bob-token").status == 404
    fn, args = scheduler.run_next()
    fn(*args)  # duplicate delivery cannot publish or call OpenAI twice
    assert len(provider.calls) == 1
    job = call(api, "GET", f"/jobs/{job_id}").payload
    problem_id = job["result"]["problemId"]
    assert job["stage"] == "ready"
    assert [x["id"] for x in call(api, "GET", "/problems").payload["problems"]] == ["task-store", problem_id]
    assert [x["id"] for x in call(api, "GET", "/problems", token="bob-token").payload["problems"]] == ["task-store"]
    detail = call(api, "GET", f"/problems/{problem_id}")
    assert detail.status == 200
    assert "test_private" not in json.dumps(detail.payload)
    assert "reference" not in json.dumps(detail.payload)
    assert packages.get("alice", problem_id).id == problem_id
    assert LocalGeneratedPackages(packages.root).get("alice", problem_id).id == problem_id
    files = detail.payload["files"]
    for method, suffix, body in (("GET", "", None), ("GET", "/workspace", None),
                                  ("PUT", "/workspace", {"files": files, "revision": 0}),
                                  ("POST", "/run", {"files": files}),
                                  ("POST", "/submit", {"files": files}),
                                  ("GET", "/submissions", None)):
        assert call(api, method, f"/problems/{problem_id}{suffix}", body, token="bob-token").status == 404
    assert call(api, "GET", f"/problems/{problem_id}/workspace").payload["files"] == files
    assert call(api, "PUT", f"/problems/{problem_id}/workspace", {"files": files, "revision": 0}).status == 200
    assert call(api, "POST", f"/problems/{problem_id}/run", {"files": files}).status == 202


def test_key_changes_queue_capacity_and_failure(system):
    api, keys, _, provider, _, scheduler = system
    assert call(api, "POST", "/problems/generate", OPTIONS).payload["error"]["code"] == "openai_key_required"
    assert call(api, "PUT", "/settings/keys/openai", {"key": " spaced "}).status == 400
    keys.put("alice", "old")
    first, second = queue(api), queue(api)
    assert call(api, "POST", "/problems/generate", OPTIONS).payload["error"]["code"] == "generation_capacity_reached"
    keys.put("alice", "new")
    scheduler.run_next()
    assert provider.calls[0][0] == "new"
    keys.delete("alice")
    scheduler.run_next()
    assert call(api, "GET", f"/jobs/{second}").payload["result"]["error"]["code"] == "openai_key_required"
    assert call(api, "GET", f"/jobs/{first}").payload["status"] == "COMPLETED"


def test_one_repair_and_no_provider_retry(system):
    api, keys, _, provider, validator, scheduler = system
    keys.put("alice", "sk-test")
    validator.failures = ["reference_tests_failed", "starter_invalid"]
    provider.responses = [generated_data(), generated_data()]
    job_id = queue(api)
    scheduler.run_next()
    assert call(api, "GET", f"/jobs/{job_id}").payload["result"]["error"]["code"] == "package_validation_failed"
    assert len(provider.calls) == 2
    assert provider.calls[1][3] == "reference_tests_failed"
    assert len(api.generated.list_for_user("alice")) == 0
    provider.responses = [ProviderError("openai_rate_limited")]
    another = queue(api)
    scheduler.run_next()
    assert call(api, "GET", f"/jobs/{another}").payload["result"]["error"]["code"] == "openai_rate_limited"
    assert len(provider.calls) == 3


def test_deleting_key_between_calls_prevents_repair(system):
    api, keys, _, provider, validator, scheduler = system
    keys.put("alice", "sk-test")
    def invalidate(package):
        keys.delete("alice")
        raise ValidationError("reference_tests_failed")
    validator.validate = invalidate
    job_id = queue(api)
    scheduler.run_next()
    assert len(provider.calls) == 1
    assert call(api, "GET", f"/jobs/{job_id}").payload["result"]["error"]["code"] == "openai_key_required"


def test_malformed_options_are_rejected(system):
    api, keys, *_ = system
    keys.put("alice", "sk-test")
    assert call(api, "POST", "/problems/generate", {**OPTIONS, "duration": True}).status == 400
    assert call(api, "POST", "/problems/generate", {**OPTIONS, "userId": "bob"}).status == 400
    assert call(api, "GET", "/settings/keys/anthropic").status == 404


def test_gemini_key_and_provider_are_isolated(system):
    api, keys, _, openai, _, scheduler = system
    gemini = FakeProvider()
    api.generation.providers["gemini"] = gemini
    assert call(api, "PUT", "/settings/keys/gemini", {"key": "gemini-test"}).status == 200
    assert call(api, "GET", "/settings/keys/openai").payload == {"connected": False}
    assert call(api, "POST", "/problems/generate", OPTIONS).payload["error"]["code"] == "openai_key_required"
    response = call(api, "POST", "/problems/generate", {**OPTIONS, "provider": "gemini"})
    assert response.status == 202
    scheduler.run_next()
    job = call(api, "GET", f"/jobs/{response.payload['jobId']}").payload
    assert job["provider"] == "gemini"
    assert job["status"] == "COMPLETED"
    assert gemini.calls[0][0] == "gemini-test"
    assert gemini.calls[0][1].provider == "gemini"
    assert openai.calls == []
    assert "gemini-test" not in json.dumps(job)
    assert call(api, "DELETE", "/settings/keys/gemini").payload == {"connected": False}
    assert call(api, "POST", "/problems/generate", {**OPTIONS, "provider": "gemini"}).payload["error"]["code"] == "gemini_key_required"
    assert call(api, "POST", "/problems/generate", {**OPTIONS, "provider": "unknown"}).status == 400


def test_groq_key_and_job_are_isolated(system):
    api, keys, _, openai, _, scheduler = system
    groq = FakeProvider()
    api.generation.providers["groq"] = groq
    assert call(api, "PUT", "/settings/keys/groq", {"key": "groq-test"}).status == 200
    assert call(api, "GET", "/settings/keys/gemini").payload == {"connected": False}
    assert call(api, "GET", "/settings/keys/openai").payload == {"connected": False}
    response = call(api, "POST", "/problems/generate", {**OPTIONS, "provider": "groq"})
    assert response.status == 202
    scheduler.run_next()
    job = call(api, "GET", f"/jobs/{response.payload['jobId']}").payload
    assert job["status"] == "COMPLETED"
    assert job["provider"] == "groq"
    assert groq.calls[0][0] == "groq-test"
    assert openai.calls == []
    assert "groq-test" not in json.dumps(job)
    assert call(api, "GET", f"/jobs/{response.payload['jobId']}", token="bob-token").status == 404
    assert call(api, "DELETE", "/settings/keys/groq").payload == {"connected": False}
    assert call(api, "POST", "/problems/generate", {**OPTIONS, "provider": "groq"}).payload["error"]["code"] == "groq_key_required"


def test_nemotron_key_and_job_are_isolated(system):
    api, keys, _, openai, _, scheduler = system
    nemotron = FakeProvider()
    api.generation.providers["nemotron"] = nemotron
    assert call(api, "PUT", "/settings/keys/nemotron", {"key": "nemotron-test"}).status == 200
    assert call(api, "GET", "/settings/keys/gemini").payload == {"connected": False}
    assert call(api, "GET", "/settings/keys/openai").payload == {"connected": False}
    response = call(api, "POST", "/problems/generate", {**OPTIONS, "provider": "nemotron"})
    assert response.status == 202
    scheduler.run_next()
    job = call(api, "GET", f"/jobs/{response.payload['jobId']}").payload
    assert job["status"] == "COMPLETED"
    assert job["provider"] == "nemotron"
    assert nemotron.calls[0][0] == "nemotron-test"
    assert openai.calls == []
    assert "nemotron-test" not in json.dumps(job)
    assert call(api, "GET", f"/jobs/{response.payload['jobId']}", token="bob-token").status == 404
    assert call(api, "DELETE", "/settings/keys/nemotron").payload == {"connected": False}
    assert call(api, "POST", "/problems/generate", {**OPTIONS, "provider": "nemotron"}).payload["error"]["code"] == "nemotron_key_required"


def test_openrouter_key_and_job_are_isolated(system):
    api, keys, _, openai, _, scheduler = system
    openrouter = FakeProvider()
    api.generation.providers["openrouter"] = openrouter
    assert call(api, "PUT", "/settings/keys/openrouter", {"key": "openrouter-test"}).status == 200
    assert call(api, "GET", "/settings/keys/gemini").payload == {"connected": False}
    assert call(api, "GET", "/settings/keys/openai").payload == {"connected": False}
    response = call(api, "POST", "/problems/generate", {**OPTIONS, "provider": "openrouter"})
    assert response.status == 202
    scheduler.run_next()
    job = call(api, "GET", f"/jobs/{response.payload['jobId']}").payload
    assert job["status"] == "COMPLETED"
    assert job["provider"] == "openrouter"
    assert openrouter.calls[0][0] == "openrouter-test"
    assert openai.calls == []
    assert "openrouter-test" not in json.dumps(job)
    assert call(api, "GET", f"/jobs/{response.payload['jobId']}", token="bob-token").status == 404
    assert call(api, "DELETE", "/settings/keys/openrouter").payload == {"connected": False}
    assert call(api, "POST", "/problems/generate", {**OPTIONS, "provider": "openrouter"}).payload["error"]["code"] == "openrouter_key_required"


@pytest.mark.skipif(os.environ.get("SUDOSOLVER_DOCKER_TEST") != "1", reason="opt-in Docker integration")
def test_api_to_docker_to_private_catalog(system):
    api, keys, _, _, _, scheduler = system
    api.generation.validator = PackageValidator(LocalDockerExecutor())
    keys.put("alice", "fake-provider-key")
    job_id = queue(api)
    scheduler.run_next()
    job = call(api, "GET", f"/jobs/{job_id}").payload
    assert job["status"] == "COMPLETED"
    problem_id = job["result"]["problemId"]
    assert call(api, "GET", f"/problems/{problem_id}").status == 200
    assert call(api, "GET", f"/problems/{problem_id}", token="bob-token").status == 404
