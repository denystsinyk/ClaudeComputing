from job_queue import JobQueue


def test_existing_delayed_retry_and_completion() -> None:
    queue = JobQueue()
    queue.enqueue("scan", "report.csv", available_at=2)
    assert queue.claim("alpha", now=1) is None
    first = queue.claim("alpha", now=2)
    assert first is not None
    assert queue.retry(first.token, now=3, delay=2)
    assert queue.claim("beta", now=4) is None

    second = queue.claim("beta", now=5)
    assert second is not None
    assert (second.job_id, second.payload) == ("scan", "report.csv")
    assert second.token != first.token
    assert queue.acknowledge(second.token, now=6)
    assert queue.completed_at("scan") == 6


def test_job_can_be_reclaimed_at_the_exact_expiry_time() -> None:
    queue = JobQueue(lease_seconds=5)
    queue.enqueue("scan", "report.csv")
    original = queue.claim("alpha", now=10)
    assert original is not None
    assert queue.claim("beta", now=14) is None

    recovered = queue.claim("beta", now=15)
    assert recovered is not None
    assert (recovered.job_id, recovered.worker_id) == ("scan", "beta")
    assert recovered.token != original.token
    assert not queue.acknowledge(original.token, now=15)
    assert queue.acknowledge(recovered.token, now=16)
    assert queue.claim("gamma", now=21) is None
