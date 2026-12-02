"""Generation lifecycle and replaceable local adapters for keys and dispatch."""

import copy
import threading
import uuid
from concurrent.futures import Executor
from typing import Protocol

from backend.problem_packages import PackageError
from services.generator.contracts import GenerationRequest
from services.generator.package import GeneratedPackage
from services.generator.provider import Provider, ProviderError
from services.generator.validation import PackageValidator, ValidationError


class KeyRepository(Protocol):
    def get(self, user_id: str, provider: str = "openai") -> str | None: ...
    def put(self, user_id: str, key: str, provider: str = "openai") -> None: ...
    def delete(self, user_id: str, provider: str = "openai") -> None: ...


class PackageRepository(Protocol):
    def publish(self, user_id: str, problem_id: str, request: GenerationRequest,
                package: GeneratedPackage) -> None: ...


class MemoryKeys:
    def __init__(self):
        self._values: dict[tuple[str, str], str] = {}
        self._lock = threading.Lock()

    def get(self, user_id: str, provider: str = "openai") -> str | None:
        with self._lock:
            return self._values.get((user_id, provider))

    def put(self, user_id: str, key: str, provider: str = "openai") -> None:
        with self._lock:
            self._values[(user_id, provider)] = key

    def delete(self, user_id: str, provider: str = "openai") -> None:
        with self._lock:
            self._values.pop((user_id, provider), None)


class GenerationJobs:
    """Guarded transitions; duplicate deliveries cannot run or publish twice."""

    def __init__(self):
        self._jobs: dict[str, dict] = {}
        self._lock = threading.Lock()

    def create(self, job_id: str, user_id: str, provider: str = "openai") -> None:
        with self._lock:
            if job_id in self._jobs:
                raise ValueError("duplicate generation job")
            self._jobs[job_id] = {"jobId": job_id, "userId": user_id,
                                  "mode": "generate", "provider": provider, "status": "QUEUED", "stage": "queued"}

    def get(self, job_id: str) -> dict | None:
        with self._lock:
            return copy.deepcopy(self._jobs.get(job_id))

    def start(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or job["status"] != "QUEUED":
                return False
            job.update(status="RUNNING", stage="generating")
            return True

    def stage(self, job_id: str, stage: str) -> None:
        with self._lock:
            if self._jobs[job_id]["status"] == "RUNNING":
                self._jobs[job_id]["stage"] = stage

    def finish(self, job_id: str, problem_id: str | None = None, error: str | None = None) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or job["status"] != "RUNNING":
                return False
            job.update(status="FAILED" if error else "COMPLETED", stage="failed" if error else "ready")
            if error:
                job["result"] = {"error": {"code": error}}
            else:
                job["result"] = {"problemId": problem_id}
            return True


class CapacityError(Exception):
    pass


class GenerationService:
    def __init__(self, jobs: GenerationJobs, keys: KeyRepository,
                 packages: PackageRepository, provider: Provider | dict[str, Provider], validator: PackageValidator,
                 scheduler: Executor, capacity: int = 8):
        self.jobs, self.keys, self.packages = jobs, keys, packages
        self.providers = provider if isinstance(provider, dict) else {"openai": provider}
        self.validator, self.scheduler = validator, scheduler
        self._slots = threading.BoundedSemaphore(capacity)

    def submit(self, user_id: str, request: GenerationRequest) -> str:
        if not self._slots.acquire(blocking=False):
            raise CapacityError
        job_id = uuid.uuid4().hex
        self.jobs.create(job_id, user_id, request.provider)
        try:
            self.scheduler.submit(self._work, job_id, user_id, request.resolved())
        except RuntimeError:
            if self.jobs.start(job_id):
                self.jobs.finish(job_id, error="dispatch_unavailable")
            self._slots.release()
        return job_id

    def _work(self, job_id: str, user_id: str, request: GenerationRequest) -> None:
        started = False
        try:
            if not self.jobs.start(job_id):
                return
            started = True
            previous = None
            feedback = None
            for attempt in range(2):
                key = self.keys.get(user_id, request.provider)
                if key is None:
                    self.jobs.finish(job_id, error=f"{request.provider}_key_required")
                    return
                self.jobs.stage(job_id, "repairing" if attempt else "generating")
                try:
                    raw = self.providers[request.provider].generate(key, request, previous, feedback)
                except ProviderError as exc:
                    self.jobs.finish(job_id, error=exc.code)
                    return
                try:
                    package = GeneratedPackage.parse(raw)
                    self.jobs.stage(job_id, "validating")
                    self.validator.validate(package)
                except ValidationError as exc:
                    if exc.code == "validation_unavailable":
                        self.jobs.finish(job_id, error=exc.code)
                        return
                    feedback = exc.code
                except (PackageError, UnicodeError, ValueError):
                    feedback = "invalid_package"
                else:
                    problem_id = f"g-{job_id}"
                    self.packages.publish(user_id, problem_id, request, package)
                    self.jobs.finish(job_id, problem_id=problem_id)
                    return
                previous = raw
            self.jobs.finish(job_id, error="package_validation_failed")
        except Exception:
            self.jobs.finish(job_id, error="generation_internal_error")
        finally:
            if started:
                self._slots.release()
