"""SQS producer adapter and Dispatcher Lambda for ECS Fargate execution."""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from backend.aws.execution_store import (
    DynamoJobRepository,
    DynamoSubmissionRepository,
    ExecutionCapacityGuard,
    job_input_key,
    job_result_key,
)
from backend.aws.logging_utils import log_event
from backend.execution import JobLifecycle
from backend.jobs import failed_result
from backend.ports import DispatchError

MAX_INPUT_BYTES = 2_000_000
MAX_SQS_DELAY_SECONDS = 900


@dataclass(frozen=True)
class DispatcherConfig:
    table_name: str
    artifacts_bucket: str
    ecs_cluster_arn: str
    task_definition_arn: str
    subnet_ids: tuple[str, ...]
    security_group_id: str
    container_name: str = "runner"
    max_active_executions: int = 4
    presigned_ttl_seconds: int = 300
    # When set, a job that finds no free execution slot is re-sent to this queue with a
    # delay instead of being returned as a batch failure. A batch failure counts as a
    # receive, so waiting for capacity would otherwise push the job into the DLQ.
    execution_queue_url: str = ""
    capacity_retry_delay_seconds: int = 20

    @classmethod
    def from_env(cls) -> DispatcherConfig:
        subnets = tuple(
            part.strip()
            for part in os.environ["RUNNER_SUBNET_IDS"].split(",")
            if part.strip()
        )
        if not subnets:
            raise ValueError("RUNNER_SUBNET_IDS must contain at least one subnet")
        return cls(
            table_name=os.environ["SUDOSOLVER_TABLE_NAME"],
            artifacts_bucket=os.environ["SUDOSOLVER_ARTIFACTS_BUCKET"],
            ecs_cluster_arn=os.environ["ECS_CLUSTER_ARN"],
            task_definition_arn=os.environ["RUNNER_TASK_DEFINITION_ARN"],
            subnet_ids=subnets,
            security_group_id=os.environ["RUNNER_SECURITY_GROUP_ID"],
            container_name=os.environ.get("RUNNER_CONTAINER_NAME", "runner"),
            max_active_executions=int(os.environ.get("MAX_ACTIVE_EXECUTIONS", "4")),
            presigned_ttl_seconds=int(os.environ.get("PRESIGNED_URL_TTL_SECONDS", "300")),
            execution_queue_url=os.environ.get("EXECUTION_QUEUE_URL", ""),
            capacity_retry_delay_seconds=int(
                os.environ.get("CAPACITY_RETRY_DELAY_SECONDS", "20")
            ),
        )


class SqsDispatcher:
    """Uploads the job archive to private S3 and enqueues its jobId on SQS."""

    def __init__(self, s3_client: Any, sqs_client: Any, bucket: str, queue_url: str) -> None:
        self._s3 = s3_client
        self._sqs = sqs_client
        self._bucket = bucket
        self._queue_url = queue_url

    def dispatch(self, job_id: str, archive: bytes) -> None:
        if len(archive) > MAX_INPUT_BYTES:
            raise DispatchError("input_too_large")
        try:
            self._s3.put_object(
                Bucket=self._bucket,
                Key=job_input_key(job_id),
                Body=archive,
                ContentType="application/zip",
                ServerSideEncryption="AES256",
            )
            self._sqs.send_message(
                QueueUrl=self._queue_url,
                MessageBody=json.dumps({"jobId": job_id}, separators=(",", ":")),
            )
        except (BotoCoreError, ClientError) as exc:
            raise DispatchError("dispatch_unavailable") from exc


class DispatcherService:
    """Consumes queued execution jobs and starts isolated Fargate runner tasks."""

    def __init__(
        self,
        config: DispatcherConfig,
        jobs: DynamoJobRepository,
        lifecycle: JobLifecycle,
        capacity: ExecutionCapacityGuard,
        s3_client: Any,
        ecs_client: Any,
        sqs_client: Any = None,
    ) -> None:
        self._config = config
        self._jobs = jobs
        self._lifecycle = lifecycle
        self._capacity = capacity
        self._s3 = s3_client
        self._ecs = ecs_client
        self._sqs = sqs_client

    def handle_sqs_event(self, event: dict[str, Any]) -> dict[str, list[dict[str, str]]]:
        failures: list[dict[str, str]] = []
        for record in event.get("Records", []):
            message_id = record.get("messageId", "")
            should_retry = self._process_record(record)
            if should_retry and message_id:
                failures.append({"itemIdentifier": message_id})
        return {"batchItemFailures": failures}

    def _process_record(self, record: dict[str, Any]) -> bool:
        started = time.monotonic()
        try:
            body = json.loads(record.get("body", "{}"))
            job_id = body.get("jobId")
        except (json.JSONDecodeError, TypeError, AttributeError):
            log_event("dispatcher", "parse_record", error_category="invalid_sqs_message")
            return False

        if not isinstance(job_id, str) or not job_id:
            log_event("dispatcher", "parse_record", error_category="missing_job_id")
            return False

        job = self._jobs.get(job_id)
        if not job:
            log_event("dispatcher", "lookup_job", job_id=job_id, error_category="job_not_found")
            return False

        user_id = job["userId"]
        mode = job["mode"]
        if job["status"] != "QUEUED":
            log_event(
                "dispatcher",
                "skip_duplicate",
                job_id=job_id,
                user_id=user_id,
                mode=mode,
                status=job["status"],
            )
            return False

        if not self._capacity.acquire(job_id):
            latest = self._jobs.get(job_id)
            if latest and latest["status"] == "QUEUED":
                requeued = self._requeue_with_delay(job_id)
                log_event(
                    "dispatcher",
                    "capacity_deferred",
                    job_id=job_id,
                    user_id=user_id,
                    error_category="capacity_reached",
                    requeued=requeued,
                )
                # A re-sent copy carries the job forward, so acknowledge this delivery.
                # Otherwise fall back to SQS redelivery after the visibility timeout.
                return not requeued
            log_event("dispatcher", "skip_duplicate", job_id=job_id, user_id=user_id)
            return False

        if not self._lifecycle.start(job_id):
            self._capacity.release(job_id)
            log_event("dispatcher", "skip_start_race", job_id=job_id, user_id=user_id)
            return False

        try:
            input_url = self._s3.generate_presigned_url(
                "get_object",
                Params={"Bucket": self._config.artifacts_bucket, "Key": job_input_key(job_id)},
                ExpiresIn=self._config.presigned_ttl_seconds,
            )
            output_url = self._s3.generate_presigned_url(
                "put_object",
                Params={
                    "Bucket": self._config.artifacts_bucket,
                    "Key": job_result_key(job_id),
                    "ContentType": "application/json",
                },
                ExpiresIn=self._config.presigned_ttl_seconds,
            )
            response = self._ecs.run_task(
                cluster=self._config.ecs_cluster_arn,
                taskDefinition=self._config.task_definition_arn,
                launchType="FARGATE",
                count=1,
                startedBy=job_id[:36],
                networkConfiguration={
                    "awsvpcConfiguration": {
                        "subnets": list(self._config.subnet_ids),
                        "securityGroups": [self._config.security_group_id],
                        "assignPublicIp": "DISABLED",
                    }
                },
                overrides={
                    "containerOverrides": [
                        {
                            "name": self._config.container_name,
                            "environment": [
                                {"name": "RUNNER_INPUT", "value": input_url},
                                {"name": "RUNNER_OUTPUT", "value": output_url},
                                {"name": "SUDOSOLVER_JOB_ID", "value": job_id},
                            ],
                        }
                    ]
                },
            )
            task_failures = response.get("failures", [])
            if task_failures or not response.get("tasks"):
                raise DispatchError("ecs_run_task_rejected")
        except (BotoCoreError, ClientError, DispatchError):
            self._lifecycle.finish(job_id, failed_result(job_id, "dispatch_unavailable", mode))
            self._capacity.release(job_id)
            log_event(
                "dispatcher",
                "run_task",
                job_id=job_id,
                user_id=user_id,
                duration_ms=round((time.monotonic() - started) * 1000),
                error_category="dispatch_unavailable",
            )
            return False

        log_event(
            "dispatcher",
            "run_task",
            job_id=job_id,
            user_id=user_id,
            mode=mode,
            duration_ms=round((time.monotonic() - started) * 1000),
        )
        return False


    def _requeue_with_delay(self, job_id: str) -> bool:
        """Re-send a capacity-deferred job so waiting does not consume SQS receives.

        Duplicate copies are harmless: only a QUEUED job can acquire a slot and start.
        The finalizer's stale-queued sweep bounds how long a job can keep waiting.
        """
        if self._sqs is None or not self._config.execution_queue_url:
            return False
        delay = max(0, min(self._config.capacity_retry_delay_seconds, MAX_SQS_DELAY_SECONDS))
        try:
            self._sqs.send_message(
                QueueUrl=self._config.execution_queue_url,
                MessageBody=json.dumps({"jobId": job_id}, separators=(",", ":")),
                DelaySeconds=delay,
            )
        except (BotoCoreError, ClientError):
            return False
        return True


def _build_service() -> DispatcherService:
    config = DispatcherConfig.from_env()
    dynamodb_resource = boto3.resource("dynamodb")
    dynamodb_client = boto3.client("dynamodb")
    s3_client = boto3.client("s3")
    ecs_client = boto3.client("ecs")
    sqs_client = boto3.client("sqs")
    table = dynamodb_resource.Table(config.table_name)
    jobs = DynamoJobRepository(table)
    submissions = DynamoSubmissionRepository(table, s3_client, config.artifacts_bucket)
    lifecycle = JobLifecycle(jobs, submissions)
    capacity = ExecutionCapacityGuard(
        dynamodb_client, config.table_name, config.max_active_executions
    )
    return DispatcherService(
        config, jobs, lifecycle, capacity, s3_client, ecs_client, sqs_client
    )


def lambda_handler(event: dict[str, Any], _context: object) -> dict[str, list[dict[str, str]]]:
    """AWS Lambda entrypoint triggered by the execution SQS queue."""
    return _build_service().handle_sqs_event(event)
