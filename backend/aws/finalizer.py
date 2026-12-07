"""Finalize ECS executions and recover queued jobs from SQS or scheduled cleanup."""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from backend.aws.execution_store import (
    DynamoJobRepository,
    DynamoSubmissionRepository,
    ExecutionCapacityGuard,
    job_result_key,
)
from backend.aws.logging_utils import log_event
from backend.execution import JobLifecycle
from backend.jobs import MAX_RESULT_BYTES, failed_result


@dataclass(frozen=True)
class FinalizerConfig:
    table_name: str
    artifacts_bucket: str
    container_name: str = "runner"
    max_active_executions: int = 4
    stale_job_seconds: int = 180
    stale_queued_job_seconds: int = 600

    @classmethod
    def from_env(cls) -> FinalizerConfig:
        return cls(
            table_name=os.environ["SUDOSOLVER_TABLE_NAME"],
            artifacts_bucket=os.environ["SUDOSOLVER_ARTIFACTS_BUCKET"],
            container_name=os.environ.get("RUNNER_CONTAINER_NAME", "runner"),
            max_active_executions=int(os.environ.get("MAX_ACTIVE_EXECUTIONS", "4")),
            stale_job_seconds=int(os.environ.get("STALE_JOB_SECONDS", "180")),
            stale_queued_job_seconds=int(os.environ.get("STALE_QUEUED_JOB_SECONDS", "600")),
        )


def _extract_job_id(detail: dict[str, Any], container_name: str) -> str | None:
    overrides = detail.get("overrides", {})
    for container in overrides.get("containerOverrides", []):
        if container.get("name") == container_name:
            for env in container.get("environment", []):
                if env.get("name") == "SUDOSOLVER_JOB_ID" and isinstance(env.get("value"), str):
                    return env["value"]
    started_by = detail.get("startedBy")
    return started_by if isinstance(started_by, str) and started_by else None


def _classify_container_failure(detail: dict[str, Any], container_name: str) -> str:
    stopped_reason = str(detail.get("stoppedReason") or "")
    for container in detail.get("containers", []):
        if container.get("name") == container_name:
            exit_code = container.get("exitCode")
            reason = str(container.get("reason") or "")
            if exit_code == 137 or "OutOfMemory" in reason or "OutOfMemory" in stopped_reason:
                return "runner_oom"
            if exit_code not in (None, 0):
                return "runner_failed"
    if "OutOfMemory" in stopped_reason:
        return "runner_oom"
    stop_code = str(detail.get("stopCode") or "")
    if stop_code in {"TaskFailedToStart", "EssentialContainerExited"}:
        return "runner_failed"
    return "missing_runner_result"


class FinalizerService:
    """Reads runner output from S3, records terminal job state, and frees execution slots."""

    def __init__(
        self,
        config: FinalizerConfig,
        jobs: DynamoJobRepository,
        lifecycle: JobLifecycle,
        capacity: ExecutionCapacityGuard,
        s3_client: Any,
    ) -> None:
        self._config = config
        self._jobs = jobs
        self._lifecycle = lifecycle
        self._capacity = capacity
        self._s3 = s3_client

    def handle_event(self, event: dict[str, Any]) -> dict[str, Any]:
        if "Records" in event:
            return self._handle_dead_letters(event["Records"])
        if (
            event.get("detail-type") == "Scheduled Event"
            or event.get("action") == "cleanup_stale_jobs"
        ):
            cleaned = self.cleanup_stale_jobs()
            return {"status": "cleaned", "cleanedCount": cleaned}

        detail = event.get("detail", {})
        if detail.get("lastStatus") != "STOPPED":
            return {"status": "ignored"}

        started = time.monotonic()
        job_id = _extract_job_id(detail, self._config.container_name)
        if not job_id:
            log_event("finalizer", "extract_job_id", error_category="missing_job_id")
            return {"status": "ignored"}

        job = self._jobs.get(job_id)
        if not job:
            log_event("finalizer", "lookup_job", job_id=job_id, error_category="job_not_found")
            return {"status": "missing"}

        user_id = job["userId"]
        mode = job["mode"]
        if job["status"] in {"COMPLETED", "FAILED"}:
            self._capacity.release(job_id)
            log_event(
                "finalizer",
                "skip_duplicate",
                job_id=job_id,
                user_id=user_id,
                status=job["status"],
            )
            return {"status": "duplicate", "jobId": job_id}

        if job["status"] != "RUNNING":
            log_event(
                "finalizer",
                "unexpected_state",
                job_id=job_id,
                user_id=user_id,
                status=job["status"],
            )
            return {"status": "ignored", "jobId": job_id}

        result = self._load_or_synthesize_result(job_id, mode, detail)
        finished = self._lifecycle.finish(job_id, result)
        self._capacity.release(job_id)

        error = result.get("error")
        error_category = error.get("code") if isinstance(error, dict) else None
        log_event(
            "finalizer",
            "finalize_job",
            job_id=job_id,
            user_id=user_id,
            mode=mode,
            status=result.get("status"),
            verdict=result.get("verdict"),
            finished=finished,
            duration_ms=round((time.monotonic() - started) * 1000),
            error_category=error_category,
        )
        return {"status": "finalized", "jobId": job_id, "jobStatus": result["status"]}

    def _recover_queued_job(self, job_id: str, code: str) -> bool:
        recovered = self._lifecycle.fail_dispatch(job_id, code)
        job = self._jobs.get(job_id)
        if job and job["status"] in {"COMPLETED", "FAILED"}:
            self._capacity.release(job_id)
        return recovered

    def _handle_dead_letters(self, records: list[dict[str, Any]]) -> dict[str, Any]:
        failures = []
        for record in records:
            try:
                job_id = json.loads(record.get("body", "{}")).get("jobId")
            except (AttributeError, TypeError, ValueError):
                job_id = None
            if not isinstance(job_id, str) or not job_id:
                log_event("finalizer", "recover_dead_letter", error_category="invalid_sqs_message")
                continue
            try:
                recovered = self._recover_queued_job(job_id, "queue_delivery_failed")
                log_event("finalizer", "recover_dead_letter", job_id=job_id, recovered=recovered)
            except (ClientError, BotoCoreError):
                log_event(
                    "finalizer", "recover_dead_letter", job_id=job_id,
                    error_category="queue_recovery_failed",
                )
                failures.append({"itemIdentifier": record["messageId"]})
        return {"batchItemFailures": failures}

    def _load_or_synthesize_result(
        self, job_id: str, mode: str, detail: dict[str, Any]
    ) -> dict[str, Any]:
        key = job_result_key(job_id)
        try:
            response = self._s3.get_object(Bucket=self._config.artifacts_bucket, Key=key)
            body = response["Body"].read(MAX_RESULT_BYTES + 1)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code in {"NoSuchKey", "404"}:
                return failed_result(
                    job_id, _classify_container_failure(detail, self._config.container_name), mode
                )
            return failed_result(job_id, "result_store_error", mode)
        except (BotoCoreError, OSError):
            return failed_result(job_id, "result_store_error", mode)

        if len(body) > MAX_RESULT_BYTES:
            return failed_result(job_id, "invalid_runner_result", mode)
        try:
            parsed = json.loads(body)
        except (UnicodeError, json.JSONDecodeError):
            return failed_result(job_id, "invalid_runner_result", mode)
        if not isinstance(parsed, dict):
            return failed_result(job_id, "invalid_runner_result", mode)
        return parsed

    def cleanup_stale_jobs(self) -> int:
        now = datetime.now(timezone.utc)
        running_cutoff = (now - timedelta(seconds=self._config.stale_job_seconds)).isoformat(
            timespec="milliseconds"
        )
        queued_cutoff = (now - timedelta(seconds=self._config.stale_queued_job_seconds)).isoformat(
            timespec="milliseconds"
        )
        cleaned = 0
        for job in self._jobs.list_stale_running(running_cutoff):
            job_id = job["jobId"]
            mode = job["mode"]
            if self._lifecycle.finish(job_id, failed_result(job_id, "execution_timeout", mode)):
                cleaned += 1
            self._capacity.release(job_id)
            log_event(
                "finalizer",
                "cleanup_stale_job",
                job_id=job_id,
                user_id=job["userId"],
                error_category="execution_timeout",
            )
        for job in self._jobs.list_stale_queued(queued_cutoff):
            if self._recover_queued_job(job["jobId"], "queue_timeout"):
                cleaned += 1
                log_event(
                    "finalizer",
                    "cleanup_stale_job",
                    job_id=job["jobId"],
                    user_id=job["userId"],
                    error_category="queue_timeout",
                )
        return cleaned


def _build_service() -> FinalizerService:
    config = FinalizerConfig.from_env()
    dynamodb_resource = boto3.resource("dynamodb")
    dynamodb_client = boto3.client("dynamodb")
    s3_client = boto3.client("s3")
    table = dynamodb_resource.Table(config.table_name)
    jobs = DynamoJobRepository(table)
    submissions = DynamoSubmissionRepository(table, s3_client, config.artifacts_bucket)
    lifecycle = JobLifecycle(jobs, submissions)
    capacity = ExecutionCapacityGuard(
        dynamodb_client, config.table_name, config.max_active_executions
    )
    return FinalizerService(config, jobs, lifecycle, capacity, s3_client)


def lambda_handler(event: dict[str, Any], _context: object) -> dict[str, Any]:
    """AWS Lambda entrypoint triggered by EventBridge ECS STOPPED and cleanup events."""
    return _build_service().handle_event(event)
