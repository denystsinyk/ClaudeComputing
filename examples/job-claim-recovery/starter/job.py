from dataclasses import dataclass


@dataclass(frozen=True)
class Job:
    id: str
    payload: str
    sequence: int


@dataclass(frozen=True)
class Claim:
    token: int
    job_id: str
    payload: str
    worker_id: str
    claimed_at: int
