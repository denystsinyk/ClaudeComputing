from heapq import heappop, heappush

from job import Job


class PendingJobs:
    def __init__(self) -> None:
        self._entries: list[tuple[int, int, Job]] = []

    def add(self, job: Job, *, available_at: int) -> None:
        heappush(self._entries, (available_at, job.sequence, job))

    def take_ready(self, *, now: int) -> Job | None:
        if not self._entries or self._entries[0][0] > now:
            return None
        _, _, job = heappop(self._entries)
        return job
