from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

from backend.aws.dispatcher import DispatcherConfig, DispatcherService, SqsDispatcher
from backend.aws.execution_store import (
    JOB_RECORD_TTL_SECONDS,
    DynamoJobRepository,
    DynamoSubmissionRepository,
    ExecutionCapacityGuard,
    active_job_key,
    job_input_key,
    job_result_key,
    submission_snapshot_key,
)
from backend.aws.finalizer import FinalizerConfig, FinalizerService
from backend.execution import JobLifecycle
from backend.jobs import ActiveJobError, failed_result
from backend.tests.aws_helpers import BUCKET_NAME, REGION, TABLE_NAME, create_table



class FakeEcsClient:
    def __init__(self, fail_next: bool = False) -> None:
        self.calls: list[dict[str, Any]] = []
        self.fail_next = fail_next

    def run_task(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        if self.fail_next:
            self.fail_next = False
            return {"tasks": [], "failures": [{"reason": "RESOURCE:MEMORY"}]}
        return {
            "tasks": [{"taskArn": f"arn:aws:ecs:us-east-1:123456789012:task/test/{len(self.calls)}"}],
            "failures": [],
        }


def _ecs_stopped_event(
    job_id: str,
    *,
    exit_code: int = 0,
    reason: str = "",
    stop_code: str = "EssentialContainerExited",
    stopped_reason: str = "Essential container in task exited",
) -> dict[str, Any]:
    return {
        "source": "aws.ecs",
        "detail-type": "ECS Task State Change",
        "detail": {
            "lastStatus": "STOPPED",
            "startedBy": job_id[:36],
            "stopCode": stop_code,
            "stoppedReason": stopped_reason,
            "overrides": {
                "containerOverrides": [
                    {
                        "name": "runner",
                        "environment": [{"name": "SUDOSOLVER_JOB_ID", "value": job_id}],
                    }
                ]
            },
            "containers": [{"name": "runner", "exitCode": exit_code, "reason": reason}],
        },
    }


@pytest.fixture
def aws_env(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", REGION)

    with mock_aws():
        ddb_client = boto3.client("dynamodb", region_name=REGION)
        ddb_resource = boto3.resource("dynamodb", region_name=REGION)
        s3_client = boto3.client("s3", region_name=REGION)
        sqs_client = boto3.client("sqs", region_name=REGION)

        create_table(ddb_client)
        s3_client.create_bucket(Bucket=BUCKET_NAME)
        queue_url = sqs_client.create_queue(QueueName="sudosolver-execution")["QueueUrl"]
        table = ddb_resource.Table(TABLE_NAME)

        jobs = DynamoJobRepository(table)
        submissions = DynamoSubmissionRepository(table, s3_client, BUCKET_NAME)
        lifecycle = JobLifecycle(jobs, submissions)
        capacity = ExecutionCapacityGuard(ddb_client, TABLE_NAME, max_active=2)
        ecs = FakeEcsClient()

        disp_config = DispatcherConfig(
            table_name=TABLE_NAME,
            artifacts_bucket=BUCKET_NAME,
            ecs_cluster_arn="arn:aws:ecs:us-east-1:123456789012:cluster/sudosolver-dev",
            task_definition_arn="arn:aws:ecs:us-east-1:123456789012:task-definition/runner:1",
            subnet_ids=("subnet-111", "subnet-222"),
            security_group_id="sg-runner",
        )
        fin_config = FinalizerConfig(table_name=TABLE_NAME, artifacts_bucket=BUCKET_NAME)

        yield {
            "ddb_client": ddb_client,
            "table": table,
            "s3": s3_client,
            "sqs": sqs_client,
            "queue_url": queue_url,
            "jobs": jobs,
            "submissions": submissions,
            "lifecycle": lifecycle,
            "capacity": capacity,
            "ecs": ecs,
            "producer": SqsDispatcher(s3_client, sqs_client, BUCKET_NAME, queue_url),
            "dispatcher": DispatcherService(
                disp_config, jobs, lifecycle, capacity, s3_client, ecs
            ),
            "finalizer": FinalizerService(fin_config, jobs, lifecycle, capacity, s3_client),
        }


def test_run_and_submit_end_to_end_strips_hidden_details(aws_env: dict[str, Any]) -> None:
    jobs: DynamoJobRepository = aws_env["jobs"]
    submissions: DynamoSubmissionRepository = aws_env["submissions"]
    producer: SqsDispatcher = aws_env["producer"]
    dispatcher: DispatcherService = aws_env["dispatcher"]
    finalizer: FinalizerService = aws_env["finalizer"]
    capacity: ExecutionCapacityGuard = aws_env["capacity"]
    ecs: FakeEcsClient = aws_env["ecs"]
    s3 = aws_env["s3"]

    # 1. Run job happy path
    jobs.create("job-run-1", "alice", "task-store", "run", None)
    producer.dispatch("job-run-1", b"fake-zip-bytes")
    assert s3.get_object(Bucket=BUCKET_NAME, Key=job_input_key("job-run-1"))["Body"].read() == (
        b"fake-zip-bytes"
    )

    resp = dispatcher.handle_sqs_event(
        {"Records": [{"messageId": "m1", "body": json.dumps({"jobId": "job-run-1"})}]}
    )
    assert resp == {"batchItemFailures": []}
    assert len(ecs.calls) == 1
    assert ecs.calls[0]["networkConfiguration"]["awsvpcConfiguration"]["assignPublicIp"] == (
        "DISABLED"
    )
    assert capacity.active_count() == 1
    assert jobs.get("job-run-1")["status"] == "RUNNING"

    run_result = {
        "schema_version": 1,
        "job_id": "job-run-1",
        "mode": "run",
        "status": "COMPLETED",
        "verdict": "PASS",
        "summary": {"passed": 4, "failed": 0, "errors": 0, "skipped": 0, "duration_ms": 120},
        "tests": [{"name": "visible_cases.test_add", "status": "PASSED", "duration_ms": 10}],
    }
    s3.put_object(
        Bucket=BUCKET_NAME,
        Key=job_result_key("job-run-1"),
        Body=json.dumps(run_result).encode("utf-8"),
        ContentType="application/json",
    )
    fin_resp = finalizer.handle_event(_ecs_stopped_event("job-run-1"))
    assert fin_resp == {"status": "finalized", "jobId": "job-run-1", "jobStatus": "COMPLETED"}
    assert capacity.active_count() == 0
    finished_run = jobs.get("job-run-1")
    assert finished_run["status"] == "COMPLETED"
    assert finished_run["result"]["tests"][0]["name"] == "visible_cases.test_add"

    # 2. Submit job strips hidden test names even if runner JSON included them
    jobs.create("job-sub-1", "alice", "task-store", "submit", "sub-1")
    submissions.create("sub-1", "job-sub-1", "alice", "task-store", {"task.py": "pass"})
    assert (
        s3.head_object(
            Bucket=BUCKET_NAME, Key=submission_snapshot_key("alice", "task-store", "sub-1")
        )["ResponseMetadata"]["HTTPStatusCode"]
        == 200
    )
    producer.dispatch("job-sub-1", b"submit-zip")
    dispatcher.handle_sqs_event(
        {"Records": [{"messageId": "m2", "body": json.dumps({"jobId": "job-sub-1"})}]}
    )

    malformed_submit_result = {
        "schema_version": 1,
        "job_id": "job-sub-1",
        "mode": "submit",
        "status": "COMPLETED",
        "verdict": "FAIL",
        "summary": {"passed": 3, "failed": 2, "errors": 0, "skipped": 0, "duration_ms": 210},
        "tests": [{"name": "hidden_cases.test_secret", "message": "secret assertion"}],
    }
    s3.put_object(
        Bucket=BUCKET_NAME,
        Key=job_result_key("job-sub-1"),
        Body=json.dumps(malformed_submit_result).encode("utf-8"),
    )
    finalizer.handle_event(_ecs_stopped_event("job-sub-1"))

    finished_sub = jobs.get("job-sub-1")
    assert finished_sub["status"] == "COMPLETED"
    assert finished_sub["result"]["verdict"] == "FAIL"
    assert "tests" not in finished_sub["result"]
    assert "hidden_cases" not in json.dumps(finished_sub)

    history = submissions.list_for_user("alice", "task-store")
    assert len(history) == 1
    assert history[0]["submissionId"] == "sub-1"
    assert history[0]["verdict"] == "FAIL"
    assert "files" not in history[0]
    assert "hidden_cases" not in json.dumps(history)


def test_duplicate_sqs_and_eventbridge_deliveries_are_idempotent(aws_env: dict[str, Any]) -> None:
    jobs: DynamoJobRepository = aws_env["jobs"]
    dispatcher: DispatcherService = aws_env["dispatcher"]
    finalizer: FinalizerService = aws_env["finalizer"]
    capacity: ExecutionCapacityGuard = aws_env["capacity"]
    ecs: FakeEcsClient = aws_env["ecs"]
    s3 = aws_env["s3"]

    jobs.create("job-dup-1", "alice", "task-store", "run", None)
    sqs_event = {"Records": [{"messageId": "m1", "body": json.dumps({"jobId": "job-dup-1"})}]}

    assert dispatcher.handle_sqs_event(sqs_event) == {"batchItemFailures": []}
    assert dispatcher.handle_sqs_event(sqs_event) == {"batchItemFailures": []}
    assert len(ecs.calls) == 1
    assert capacity.active_count() == 1

    s3.put_object(
        Bucket=BUCKET_NAME,
        Key=job_result_key("job-dup-1"),
        Body=json.dumps(
            {
                "schema_version": 1,
                "job_id": "job-dup-1",
                "mode": "run",
                "status": "COMPLETED",
                "verdict": "PASS",
                "summary": {
                    "passed": 1,
                    "failed": 0,
                    "errors": 0,
                    "skipped": 0,
                    "duration_ms": 50,
                },
            }
        ).encode("utf-8"),
    )
    assert finalizer.handle_event(_ecs_stopped_event("job-dup-1"))["status"] == "finalized"
    assert capacity.active_count() == 0

    # Duplicate STOPPED event or forged failure result cannot overwrite terminal verdict
    s3.put_object(
        Bucket=BUCKET_NAME,
        Key=job_result_key("job-dup-1"),
        Body=json.dumps(
            {"schema_version": 1, "job_id": "job-dup-1", "mode": "run", "status": "FAILED"}
        ).encode("utf-8"),
    )
    assert finalizer.handle_event(_ecs_stopped_event("job-dup-1"))["status"] == "duplicate"
    assert jobs.get("job-dup-1")["status"] == "COMPLETED"
    assert capacity.active_count() == 0


def test_global_execution_capacity_defers_excess_jobs_for_sqs_retry(
    aws_env: dict[str, Any],
) -> None:
    jobs: DynamoJobRepository = aws_env["jobs"]
    dispatcher: DispatcherService = aws_env["dispatcher"]
    finalizer: FinalizerService = aws_env["finalizer"]
    capacity: ExecutionCapacityGuard = aws_env["capacity"]
    ecs: FakeEcsClient = aws_env["ecs"]

    jobs.create("job-cap-1", "u1", "task-store", "run", None)
    jobs.create("job-cap-2", "u2", "task-store", "run", None)
    jobs.create("job-cap-3", "u3", "task-store", "run", None)

    # Max active is 2 in fixture
    res1 = dispatcher.handle_sqs_event(
        {
            "Records": [
                {"messageId": "m1", "body": json.dumps({"jobId": "job-cap-1"})},
                {"messageId": "m2", "body": json.dumps({"jobId": "job-cap-2"})},
                {"messageId": "m3", "body": json.dumps({"jobId": "job-cap-3"})},
            ]
        }
    )
    assert res1 == {"batchItemFailures": [{"itemIdentifier": "m3"}]}
    assert len(ecs.calls) == 2
    assert capacity.active_count() == 2
    assert jobs.get("job-cap-3")["status"] == "QUEUED"

    # Finish job 1 (without S3 output -> runner_failed) to free a slot
    finalizer.handle_event(_ecs_stopped_event("job-cap-1", exit_code=1))
    assert capacity.active_count() == 1

    # Retried SQS message for job 3 now succeeds
    res2 = dispatcher.handle_sqs_event(
        {"Records": [{"messageId": "m3", "body": json.dumps({"jobId": "job-cap-3"})}]}
    )
    assert res2 == {"batchItemFailures": []}
    assert capacity.active_count() == 2
    assert jobs.get("job-cap-3")["status"] == "RUNNING"


def test_ecs_dispatch_failure_and_oom_and_stale_cleanup(aws_env: dict[str, Any]) -> None:
    jobs: DynamoJobRepository = aws_env["jobs"]
    dispatcher: DispatcherService = aws_env["dispatcher"]
    finalizer: FinalizerService = aws_env["finalizer"]
    capacity: ExecutionCapacityGuard = aws_env["capacity"]
    ecs: FakeEcsClient = aws_env["ecs"]
    table = aws_env["table"]

    # 1. ECS RunTask failure releases capacity and marks job FAILED
    ecs.fail_next = True
    jobs.create("job-fail-dispatch", "u1", "task-store", "run", None)
    dispatcher.handle_sqs_event(
        {"Records": [{"messageId": "m1", "body": json.dumps({"jobId": "job-fail-dispatch"})}]}
    )
    assert capacity.active_count() == 0
    failed = jobs.get("job-fail-dispatch")
    assert failed["status"] == "FAILED"
    assert failed["result"]["error"] == {"code": "dispatch_unavailable"}

    # 2. Container OOM without S3 result maps to runner_oom
    jobs.create("job-oom", "u2", "task-store", "run", None)
    dispatcher.handle_sqs_event(
        {"Records": [{"messageId": "m2", "body": json.dumps({"jobId": "job-oom"})}]}
    )
    finalizer.handle_event(
        _ecs_stopped_event("job-oom", exit_code=137, reason="OutOfMemoryError: Container killed")
    )
    oom_job = jobs.get("job-oom")
    assert oom_job["status"] == "FAILED"
    assert oom_job["result"]["error"] == {"code": "runner_oom"}
    assert capacity.active_count() == 0

    # 3. Stale RUNNING job cleanup releases stuck capacity
    jobs.create("job-stale", "u3", "task-store", "run", None)
    dispatcher.handle_sqs_event(
        {"Records": [{"messageId": "m3", "body": json.dumps({"jobId": "job-stale"})}]}
    )
    old_ts = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat(
        timespec="milliseconds"
    )
    table.update_item(
        Key={"PK": "JOB#job-stale", "SK": "META"},
        UpdateExpression="SET startedAt = :old",
        ExpressionAttributeValues={":old": old_ts},
    )
    cleanup_resp = finalizer.handle_event({"detail-type": "Scheduled Event"})
    assert cleanup_resp == {"status": "cleaned", "cleanedCount": 1}
    assert capacity.active_count() == 0
    stale = jobs.get("job-stale")
    assert stale["status"] == "FAILED"
    assert stale["result"]["error"] == {"code": "execution_timeout"}


def test_dead_letter_fails_a_queued_submission_and_allows_a_retry(
    aws_env: dict[str, Any],
) -> None:
    jobs = DynamoJobRepository(aws_env["table"], max_queued=1)
    submissions = aws_env["submissions"]
    capacity = aws_env["capacity"]
    finalizer = aws_env["finalizer"]
    jobs.create("lost-submit", "alice", "task-store", "submit", "submission-1")
    submissions.create("submission-1", "lost-submit", "alice", "task-store", {"task.py": "pass"})
    assert capacity.acquire("lost-submit")
    event = {"Records": [{"messageId": "dead-letter", "body": '{"jobId":"lost-submit"}'}]}

    assert finalizer.handle_event(event) == {"batchItemFailures": []}
    assert finalizer.handle_event(event) == {"batchItemFailures": []}
    assert jobs.get("lost-submit")["result"]["error"] == {"code": "queue_delivery_failed"}
    assert submissions.list_for_user("alice", "task-store")[0]["status"] == "FAILED"
    assert capacity.active_count() == 0
    jobs.create("retry", "alice", "task-store")


def test_scheduled_cleanup_recovers_only_expired_queued_jobs(aws_env: dict[str, Any]) -> None:
    jobs = aws_env["jobs"]
    table = aws_env["table"]
    finalizer = aws_env["finalizer"]
    jobs.create("expired-queue", "alice", "task-store")
    jobs.create("fresh-queue", "bob", "task-store")
    table.update_item(
        Key={"PK": "JOB#expired-queue", "SK": "META"},
        UpdateExpression="SET createdAt = :old",
        ExpressionAttributeValues={":old": "2000-01-01T00:00:00.000+00:00"},
    )

    assert finalizer.handle_event({"detail-type": "Scheduled Event"}) == {
        "status": "cleaned", "cleanedCount": 1,
    }
    assert jobs.get("expired-queue")["result"]["error"] == {"code": "queue_timeout"}
    assert jobs.get("fresh-queue")["status"] == "QUEUED"


def test_preexisting_queued_job_does_not_decrement_the_new_counter(aws_env: dict[str, Any]) -> None:
    table = aws_env["table"]
    jobs = DynamoJobRepository(table, max_queued=1)
    table.put_item(Item={
        "PK": "JOB#legacy", "SK": "META", "status": "QUEUED",
    })
    assert jobs.start("legacy")
    assert not jobs.start("legacy")
    jobs.create("new", "alice", "task-store")
    assert jobs.start("new")


def test_one_active_job_per_user_enforced(aws_env: dict[str, Any]) -> None:
    jobs: DynamoJobRepository = aws_env["jobs"]
    jobs.create("job-u1-a", "alice", "task-store", "run", None)
    with pytest.raises(ActiveJobError):
        jobs.create("job-u1-b", "alice", "task-store", "run", None)


def test_stale_cleanup_finds_jobs_beyond_first_scan_page(aws_env: dict[str, Any]) -> None:
    jobs: DynamoJobRepository = aws_env["jobs"]
    dispatcher: DispatcherService = aws_env["dispatcher"]
    finalizer: FinalizerService = aws_env["finalizer"]
    capacity: ExecutionCapacityGuard = aws_env["capacity"]
    table = aws_env["table"]

    # Unrelated items that a single Limit-bounded scan page could exhaust.
    with table.batch_writer() as batch:
        for index in range(60):
            batch.put_item(
                Item={"PK": f"USER#filler-{index}", "SK": "PROFILE", "itemType": "USER"}
            )

    jobs.create("job-deep-stale", "u9", "task-store", "run", None)
    dispatcher.handle_sqs_event(
        {"Records": [{"messageId": "m9", "body": json.dumps({"jobId": "job-deep-stale"})}]}
    )
    assert capacity.active_count() == 1
    old_ts = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat(
        timespec="milliseconds"
    )
    table.update_item(
        Key={"PK": "JOB#job-deep-stale", "SK": "META"},
        UpdateExpression="SET startedAt = :old",
        ExpressionAttributeValues={":old": old_ts},
    )

    assert [job["jobId"] for job in jobs.list_stale_running(old_ts + "Z", limit=1)] == [
        "job-deep-stale"
    ]
    assert finalizer.cleanup_stale_jobs() == 1
    assert capacity.active_count() == 0
    assert jobs.get("job-deep-stale")["status"] == "FAILED"


@pytest.mark.parametrize(
    ("exit_code", "reason", "stop_code", "expected"),
    [
        (1, "", "EssentialContainerExited", "runner_failed"),
        (137, "", "EssentialContainerExited", "runner_oom"),
        (0, "", "UserInitiated", "missing_runner_result"),
    ],
)
def test_missing_runner_result_is_classified_from_the_stopped_task(
    aws_env: dict[str, Any], exit_code: int, reason: str, stop_code: str, expected: str
) -> None:
    # With s3:ListBucket on the artifacts bucket, a missing results.json is a 404, so the
    # finalizer classifies the container exit instead of reporting a storage error.
    jobs: DynamoJobRepository = aws_env["jobs"]
    job_id = f"job-missing-{expected}"
    jobs.create(job_id, "u-missing", "task-store", "run", None)
    aws_env["dispatcher"].handle_sqs_event(
        {"Records": [{"messageId": "m", "body": json.dumps({"jobId": job_id})}]}
    )

    aws_env["finalizer"].handle_event(
        _ecs_stopped_event(job_id, exit_code=exit_code, reason=reason, stop_code=stop_code)
    )

    job = jobs.get(job_id)
    assert job["status"] == "FAILED"
    assert job["result"]["error"] == {"code": expected}
    assert aws_env["capacity"].active_count() == 0


def test_denied_result_read_is_reported_as_a_storage_error(aws_env: dict[str, Any]) -> None:
    # Without s3:ListBucket, S3 answers a missing key with AccessDenied. That must not be
    # mistaken for a runner crash, which is why the finalizer role needs ListBucket.
    class DeniedS3:
        def get_object(self, **_kwargs: Any) -> Any:
            raise ClientError(
                {"Error": {"Code": "AccessDenied", "Message": "Access Denied"}}, "GetObject"
            )

    jobs: DynamoJobRepository = aws_env["jobs"]
    jobs.create("job-denied", "u-denied", "task-store", "run", None)
    aws_env["dispatcher"].handle_sqs_event(
        {"Records": [{"messageId": "m", "body": json.dumps({"jobId": "job-denied"})}]}
    )
    finalizer = FinalizerService(
        FinalizerConfig(table_name=TABLE_NAME, artifacts_bucket=BUCKET_NAME),
        jobs,
        aws_env["lifecycle"],
        aws_env["capacity"],
        DeniedS3(),
    )

    finalizer.handle_event(_ecs_stopped_event("job-denied", exit_code=1))

    job = jobs.get("job-denied")
    assert job["status"] == "FAILED"
    assert job["result"]["error"] == {"code": "result_store_error"}
def _requeueing_dispatcher(aws_env: dict[str, Any], sqs_client: Any) -> DispatcherService:
    config = DispatcherConfig(
        table_name=TABLE_NAME,
        artifacts_bucket=BUCKET_NAME,
        ecs_cluster_arn="arn:aws:ecs:us-east-1:123456789012:cluster/sudosolver-dev",
        task_definition_arn="arn:aws:ecs:us-east-1:123456789012:task-definition/runner:1",
        subnet_ids=("subnet-111",),
        security_group_id="sg-runner",
        execution_queue_url=aws_env["queue_url"],
        capacity_retry_delay_seconds=0,
    )
    return DispatcherService(
        config,
        aws_env["jobs"],
        aws_env["lifecycle"],
        aws_env["capacity"],
        aws_env["s3"],
        aws_env["ecs"],
        sqs_client,
    )


def _receive_job_ids(aws_env: dict[str, Any]) -> list[str]:
    response = aws_env["sqs"].receive_message(
        QueueUrl=aws_env["queue_url"], MaxNumberOfMessages=10
    )
    return [json.loads(message["Body"])["jobId"] for message in response.get("Messages", [])]


def test_capacity_deferral_requeues_instead_of_consuming_receives(
    aws_env: dict[str, Any],
) -> None:
    jobs: DynamoJobRepository = aws_env["jobs"]
    dispatcher = _requeueing_dispatcher(aws_env, aws_env["sqs"])
    for index in (1, 2, 3):
        jobs.create(f"job-wait-{index}", f"u-wait-{index}", "task-store", "run", None)

    first = dispatcher.handle_sqs_event(
        {
            "Records": [
                {"messageId": f"m{index}", "body": json.dumps({"jobId": f"job-wait-{index}"})}
                for index in (1, 2, 3)
            ]
        }
    )
    assert first == {"batchItemFailures": []}
    assert aws_env["capacity"].active_count() == 2

    # The queue redrives after 3 receives; waiting longer than that must not fail the job.
    for attempt in range(5):
        assert _receive_job_ids(aws_env) == ["job-wait-3"]
        deferred = dispatcher.handle_sqs_event(
            {"Records": [{"messageId": f"retry-{attempt}", "body": '{"jobId":"job-wait-3"}'}]}
        )
        assert deferred == {"batchItemFailures": []}
        assert jobs.get("job-wait-3")["status"] == "QUEUED"

    aws_env["finalizer"].handle_event(_ecs_stopped_event("job-wait-1", exit_code=1))
    assert _receive_job_ids(aws_env) == ["job-wait-3"]
    started = dispatcher.handle_sqs_event(
        {"Records": [{"messageId": "final", "body": '{"jobId":"job-wait-3"}'}]}
    )
    assert started == {"batchItemFailures": []}
    assert jobs.get("job-wait-3")["status"] == "RUNNING"
    assert aws_env["capacity"].active_count() == 2


def test_capacity_deferral_falls_back_to_sqs_retry_when_requeue_fails(
    aws_env: dict[str, Any],
) -> None:
    class FailingSqs:
        def send_message(self, **_kwargs: Any) -> Any:
            raise ClientError(
                {"Error": {"Code": "AccessDenied", "Message": "denied"}}, "SendMessage"
            )

    jobs: DynamoJobRepository = aws_env["jobs"]
    dispatcher = _requeueing_dispatcher(aws_env, FailingSqs())
    for index in (1, 2, 3):
        jobs.create(f"job-fb-{index}", f"u-fb-{index}", "task-store", "run", None)

    result = dispatcher.handle_sqs_event(
        {
            "Records": [
                {"messageId": f"m{index}", "body": json.dumps({"jobId": f"job-fb-{index}"})}
                for index in (1, 2, 3)
            ]
        }
    )

    assert result == {"batchItemFailures": [{"itemIdentifier": "m3"}]}
    assert jobs.get("job-fb-3")["status"] == "QUEUED"
class _StaleIndexTable:
    """Wraps a moto table so GSI queries return nothing, like a lagging index."""

    def __init__(self, table: Any) -> None:
        self._table = table

    def query(self, **_kwargs: Any) -> dict[str, Any]:
        return {"Items": []}

    def __getattr__(self, name: str) -> Any:
        return getattr(self._table, name)


def test_active_job_lock_blocks_a_second_job_when_the_index_lags(
    aws_env: dict[str, Any],
) -> None:
    # Two concurrent requests can both pass the GSI pre-check; the lock item must still
    # let only one of them create a job.
    jobs = DynamoJobRepository(_StaleIndexTable(aws_env["table"]))
    jobs.create("job-race-a", "racer", "task-store", "run", None)

    with pytest.raises(ActiveJobError):
        jobs.create("job-race-b", "racer", "task-store", "run", None)
    assert jobs.get("job-race-b") is None
    lock = aws_env["table"].get_item(Key=active_job_key("racer"))["Item"]
    assert lock["jobId"] == "job-race-a"


def test_active_job_lock_is_released_when_the_job_finishes(aws_env: dict[str, Any]) -> None:
    jobs = DynamoJobRepository(_StaleIndexTable(aws_env["table"]))
    jobs.create("job-done-a", "finisher", "task-store", "run", None)
    assert jobs.start("job-done-a")
    assert jobs.finish("job-done-a", failed_result("job-done-a", "runner_failed", "run"))

    lock = aws_env["table"].get_item(Key=active_job_key("finisher"))["Item"]
    assert "jobId" not in lock
    jobs.create("job-done-b", "finisher", "task-store", "run", None)
    assert jobs.get("job-done-b")["status"] == "QUEUED"


def test_active_job_lock_is_released_when_a_queued_job_is_recovered(
    aws_env: dict[str, Any],
) -> None:
    jobs: DynamoJobRepository = aws_env["jobs"]
    jobs.create("job-dlq-a", "recovered", "task-store", "run", None)
    aws_env["finalizer"].handle_event(
        {
            "Records": [
                {
                    "messageId": "dlq-1",
                    "eventSource": "aws:sqs",
                    "body": json.dumps({"jobId": "job-dlq-a"}),
                }
            ]
        }
    )
    assert jobs.get("job-dlq-a")["status"] == "FAILED"

    jobs.create("job-dlq-b", "recovered", "task-store", "run", None)
    assert jobs.get("job-dlq-b")["status"] == "QUEUED"


def test_stale_active_job_lock_is_taken_over_once_its_job_is_done(
    aws_env: dict[str, Any],
) -> None:
    table = aws_env["table"]
    jobs = DynamoJobRepository(_StaleIndexTable(table))
    jobs.create("job-left-a", "leftover", "task-store", "run", None)
    assert jobs.start("job-left-a")
    assert jobs.finish("job-left-a", failed_result("job-left-a", "runner_failed", "run"))
    # Simulate a release that failed after the job reached a terminal state.
    table.put_item(Item={**active_job_key("leftover"), "jobId": "job-left-a"})

    jobs.create("job-left-b", "leftover", "task-store", "run", None)

    assert table.get_item(Key=active_job_key("leftover"))["Item"]["jobId"] == "job-left-b"
def test_job_items_expire_through_dynamodb_ttl(aws_env: dict[str, Any]) -> None:
    before = int(time.time())
    aws_env["jobs"].create("job-ttl", "u-ttl", "task-store", "run", None)

    item = aws_env["table"].get_item(Key={"PK": "JOB#job-ttl", "SK": "META"})["Item"]

    expires_at = int(item["expiresAt"])
    assert before + JOB_RECORD_TTL_SECONDS <= expires_at <= time.time() + JOB_RECORD_TTL_SECONDS
