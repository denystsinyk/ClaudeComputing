import pytest

from job_queue import JobQueue


@pytest.mark.parametrize("lease_seconds", [0, -4])
def test_nonpositive_lease_is_rejected(lease_seconds: int) -> None:
    with pytest.raises(ValueError):
        JobQueue(lease_seconds=lease_seconds)


def test_default_claim_does_not_expire() -> None:
    queue = JobQueue()
    queue.enqueue("scan", "report.csv")
    claim = queue.claim("alpha", now=1)
    assert claim is not None

    assert queue.claim("beta", now=10_000) is None
    assert queue.acknowledge(claim.token, now=10_000)


def test_late_acknowledgement_is_rejected_before_any_reclaim() -> None:
    queue = JobQueue(lease_seconds=3)
    queue.enqueue("scan", "report.csv")
    claim = queue.claim("alpha", now=1)
    assert claim is not None

    assert not queue.acknowledge(claim.token, now=4)
    assert queue.completed_at("scan") is None
    recovered = queue.claim("beta", now=4)
    assert recovered is not None
    assert queue.acknowledge(recovered.token, now=6)
    assert queue.completed_at("scan") == 6


def test_late_retry_cannot_delay_a_recovered_job_or_its_new_claim() -> None:
    queue = JobQueue(lease_seconds=3)
    queue.enqueue("scan", "report.csv")
    claim = queue.claim("alpha", now=1)
    assert claim is not None

    assert not queue.retry(claim.token, now=4, delay=100)
    recovered = queue.claim("beta", now=4)
    assert recovered is not None
    assert not queue.retry(claim.token, now=5, delay=100)
    assert queue.claim("gamma", now=6) is None
    next_claim = queue.claim("gamma", now=7)
    assert next_claim is not None
    assert next_claim.job_id == "scan"
    assert len({claim.token, recovered.token, next_claim.token}) == 3
    assert not queue.acknowledge(recovered.token, now=7)
    assert queue.acknowledge(next_claim.token, now=7)


def test_retried_job_waits_until_its_delayed_availability() -> None:
    queue = JobQueue(lease_seconds=3)
    queue.enqueue("scan", "report.csv")
    claim = queue.claim("alpha", now=1)
    assert claim is not None
    assert queue.retry(claim.token, now=3, delay=5)
    assert not queue.acknowledge(claim.token, now=3)

    assert queue.claim("beta", now=4) is None
    assert queue.claim("beta", now=7) is None
    next_claim = queue.claim("beta", now=8)
    assert next_claim is not None
    assert next_claim.token != claim.token
    assert queue.acknowledge(next_claim.token, now=10)


def test_mixed_jobs_are_ordered_by_availability_then_original_enqueue_order() -> None:
    queue = JobQueue(lease_seconds=5)
    queue.enqueue("first-enqueued", "A", available_at=2)
    queue.enqueue("second-enqueued", "B")
    queue.enqueue("delayed", "C", available_at=1)
    queue.enqueue("fresh", "D", available_at=5)
    queue.enqueue("earlier", "E", available_at=4)
    for job_id, now in (("second-enqueued", 0), ("delayed", 1), ("first-enqueued", 2)):
        claim = queue.claim("alpha", now=now)
        assert claim is not None
        assert claim.job_id == job_id
        if job_id == "delayed":
            assert queue.retry(claim.token, now=now, delay=4)

    for job_id in ("earlier", "second-enqueued", "delayed", "fresh", "first-enqueued"):
        claim = queue.claim("beta", now=10)
        assert claim is not None
        assert claim.job_id == job_id
    assert queue.claim("beta", now=10) is None


def test_simultaneous_expiries_break_ties_by_enqueue_order() -> None:
    queue = JobQueue(lease_seconds=5)
    queue.enqueue("first-enqueued", "A", available_at=2)
    queue.enqueue("first-claimed", "B")
    for job_id in ("first-claimed", "first-enqueued"):
        claim = queue.claim("alpha", now=2)
        assert claim is not None
        assert claim.job_id == job_id

    for job_id in ("first-enqueued", "first-claimed"):
        recovered = queue.claim("beta", now=7)
        assert recovered is not None
        assert recovered.job_id == job_id
