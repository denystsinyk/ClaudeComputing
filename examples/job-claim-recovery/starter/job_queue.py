from itertools import count

from job import Claim, Job
from pending_jobs import PendingJobs


class JobQueue:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._pending = PendingJobs()
        self._active: dict[int, Claim] = {}
        self._completed: dict[str, int] = {}
        self._tokens = count(1)

    def enqueue(self, job_id: str, payload: str, *, available_at: int = 0) -> None:
        if job_id in self._jobs:
            raise ValueError(f"job already exists: {job_id}")
        job = Job(job_id, payload, sequence=len(self._jobs))
        self._jobs[job_id] = job
        self._pending.add(job, available_at=available_at)

    def claim(self, worker_id: str, *, now: int) -> Claim | None:
        job = self._pending.take_ready(now=now)
        if job is None:
            return None
        claim = Claim(next(self._tokens), job.id, job.payload, worker_id, now)
        self._active[claim.token] = claim
        return claim

    def acknowledge(self, token: int, *, now: int) -> bool:
        claim = self._active.pop(token, None)
        if claim is None:
            return False
        self._completed[claim.job_id] = now
        return True

    def retry(self, token: int, *, now: int, delay: int = 0) -> bool:
        claim = self._active.pop(token, None)
        if claim is None:
            return False
        self._pending.add(self._jobs[claim.job_id], available_at=now + delay)
        return True

    def completed_at(self, job_id: str) -> int | None:
        return self._completed.get(job_id)
