"""DynamoDB and S3 repositories for AWS code execution jobs and submissions."""

from __future__ import annotations

import io
import time
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile

from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError

from backend.jobs import ActiveJobError, ExecutionQueueFull

GLOBAL_PK = "GLOBAL"
ACTIVE_EXECUTIONS_SK = "ACTIVE_EXECUTIONS"
QUEUED_EXECUTIONS_KEY = {"PK": GLOBAL_PK, "SK": "QUEUED_EXECUTIONS"}
# DynamoDB TTL removes job items after this long. Job S3 artifacts expire after 7 days,
# and submission history lives in separate items, so old jobs are no longer needed.
JOB_RECORD_TTL_SECONDS = 30 * 24 * 60 * 60
ACTIVE_JOB_SK = "ACTIVE_JOB"
ACTIVE_STATUSES = frozenset({"QUEUED", "RUNNING"})


def active_job_key(user_id: str) -> dict[str, str]:
    """Per-user lock item that makes one-active-job-per-user atomic."""
    return {"PK": f"USER#{user_id}", "SK": ACTIVE_JOB_SK}


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp with millisecond precision."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def job_input_key(job_id: str) -> str:
    return f"jobs/{job_id}/input.zip"


def job_result_key(job_id: str) -> str:
    return f"jobs/{job_id}/results.json"


def submission_snapshot_key(user_id: str, problem_id: str, submission_id: str) -> str:
    return f"submissions/{user_id}/{problem_id}/{submission_id}.zip"


def _normalize_ddb(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == int(value) else float(value)
    if isinstance(value, list):
        return [_normalize_ddb(item) for item in value]
    if isinstance(value, dict):
        return {k: _normalize_ddb(v) for k, v in value.items()}
    return value


def _is_conditional_failure(exc: ClientError) -> bool:
    code = exc.response.get("Error", {}).get("Code")
    return code in {"ConditionalCheckFailedException", "TransactionCanceledException"}


def _transaction_condition_failed(exc: ClientError, index: int) -> bool:
    reasons = exc.response.get("CancellationReasons") or []
    return index < len(reasons) and reasons[index].get("Code") == "ConditionalCheckFailed"


class _ActiveJobLockHeld(Exception):
    """The user's ACTIVE_JOB lock is held by another job."""


class DynamoJobRepository:
    """Single-table DynamoDB repository implementing backend.ports.JobRepository."""

    def __init__(self, table: Any, max_queued: int = 32) -> None:
        if max_queued < 1:
            raise ValueError("max_queued must be at least 1")
        self._table = table
        self._max_queued = max_queued

    @staticmethod
    def _key(job_id: str) -> dict[str, str]:
        return {"PK": f"JOB#{job_id}", "SK": "META"}

    @staticmethod
    def _to_job_dict(item: dict[str, Any]) -> dict[str, Any]:
        normalized = _normalize_ddb(item)
        return {
            "jobId": normalized["jobId"],
            "userId": normalized["userId"],
            "problemId": normalized["problemId"],
            "mode": normalized["mode"],
            "submissionId": normalized.get("submissionId"),
            "status": normalized["status"],
            "result": normalized.get("result"),
            "createdAt": normalized.get("createdAt"),
            "startedAt": normalized.get("startedAt"),
            "finishedAt": normalized.get("finishedAt"),
            "inputKey": normalized.get("inputKey"),
            "resultKey": normalized.get("resultKey"),
        }

    def create(
        self,
        job_id: str,
        user_id: str,
        problem_id: str,
        mode: str = "run",
        submission_id: str | None = None,
    ) -> None:
        if mode not in {"run", "submit"}:
            raise ValueError("invalid job mode")

        recent = self._table.query(
            IndexName="GSI1",
            KeyConditionExpression=Key("GSI1PK").eq(f"USER#{user_id}#JOBS"),
            ScanIndexForward=False,
            Limit=10,
        )
        # Fast path, and the only guard for jobs created before the ACTIVE_JOB lock existed.
        if any(item.get("status") in ACTIVE_STATUSES for item in recent.get("Items", [])):
            raise ActiveJobError

        created_at = utc_now_iso()
        item: dict[str, Any] = {
            **self._key(job_id),
            "GSI1PK": f"USER#{user_id}#JOBS",
            "GSI1SK": f"{created_at}#{job_id}",
            "itemType": "JOB",
            "jobId": job_id,
            "userId": user_id,
            "problemId": problem_id,
            "mode": mode,
            "status": "QUEUED",
            "queueCounted": True,
            "createdAt": created_at,
            "inputKey": job_input_key(job_id),
            "resultKey": job_result_key(job_id),
            "result": None,
            "expiresAt": int(time.time()) + JOB_RECORD_TTL_SECONDS,
        }
        if submission_id is not None:
            item["submissionId"] = submission_id

        try:
            self._create_with_lock(item, stale_holder=None)
        except _ActiveJobLockHeld:
            # The lock can outlive its job if a release failed after the job finished.
            # Take it over only when the recorded holder is no longer active.
            holder = self._active_lock_holder(user_id)
            if holder is not None and self._is_active(holder):
                raise ActiveJobError from None
            try:
                self._create_with_lock(item, stale_holder=holder)
            except _ActiveJobLockHeld:
                raise ActiveJobError from None

    def _create_with_lock(self, item: dict[str, Any], stale_holder: str | None) -> None:
        lock_condition = "attribute_not_exists(jobId)"
        lock_values: dict[str, Any] = {}
        if stale_holder is not None:
            lock_condition += " OR jobId = :stale"
            lock_values[":stale"] = stale_holder
        lock_put: dict[str, Any] = {
            "TableName": self._table.name,
            "Item": {
                **active_job_key(item["userId"]),
                "itemType": "ACTIVE_JOB",
                "jobId": item["jobId"],
                "acquiredAt": item["createdAt"],
            },
            "ConditionExpression": lock_condition,
        }
        if lock_values:
            lock_put["ExpressionAttributeValues"] = lock_values
        try:
            self._table.meta.client.transact_write_items(
                TransactItems=[
                    {"Put": {
                        "TableName": self._table.name,
                        "Item": item,
                        "ConditionExpression": "attribute_not_exists(PK)",
                    }},
                    {"Update": {
                        "TableName": self._table.name,
                        "Key": QUEUED_EXECUTIONS_KEY,
                        "UpdateExpression": "ADD queuedCount :one",
                        "ConditionExpression": (
                            "attribute_not_exists(queuedCount) OR queuedCount < :limit"
                        ),
                        "ExpressionAttributeValues": {":one": 1, ":limit": self._max_queued},
                    }},
                    {"Put": lock_put},
                ],
            )
        except ClientError as exc:
            if _transaction_condition_failed(exc, 0):
                raise ValueError("job already exists") from exc
            if _transaction_condition_failed(exc, 2):
                raise _ActiveJobLockHeld from exc
            if _transaction_condition_failed(exc, 1):
                raise ExecutionQueueFull from exc
            raise

    def _active_lock_holder(self, user_id: str) -> str | None:
        response = self._table.get_item(Key=active_job_key(user_id), ConsistentRead=True)
        holder = (response.get("Item") or {}).get("jobId")
        return holder if isinstance(holder, str) else None

    def _is_active(self, job_id: str) -> bool:
        job = self.get(job_id)
        return job is not None and job["status"] in ACTIVE_STATUSES

    def _release_active_lock(self, user_id: str, job_id: str) -> None:
        """Clear the user's lock if this job still holds it. Best effort: a lock left
        behind by a failed release is taken over by the next create once the job is done.
        """
        try:
            self._table.update_item(
                Key=active_job_key(user_id),
                UpdateExpression="REMOVE jobId",
                ConditionExpression="jobId = :job_id",
                ExpressionAttributeValues={":job_id": job_id},
            )
        except ClientError:
            pass

    def get(self, job_id: str) -> dict[str, Any] | None:
        response = self._table.get_item(Key=self._key(job_id), ConsistentRead=True)
        item = response.get("Item")
        return self._to_job_dict(item) if item else None

    def start(self, job_id: str) -> bool:
        transition = {
            "Key": self._key(job_id),
            "UpdateExpression": "SET #status = :running, startedAt = :started_at",
            "ExpressionAttributeNames": {"#status": "status"},
            "ExpressionAttributeValues": {
                ":queued": "QUEUED",
                ":running": "RUNNING",
                ":started_at": utc_now_iso(),
            },
        }
        try:
            self._table.meta.client.transact_write_items(
                TransactItems=[
                    {"Update": {
                        **transition,
                        "TableName": self._table.name,
                        "ConditionExpression": "#status = :queued AND queueCounted = :counted",
                        "ExpressionAttributeValues": {
                            **transition["ExpressionAttributeValues"],
                            ":counted": True,
                        },
                    }},
                    {"Update": {
                        "TableName": self._table.name,
                        "Key": QUEUED_EXECUTIONS_KEY,
                        "UpdateExpression": "ADD queuedCount :minus_one",
                        "ConditionExpression": "queuedCount >= :one",
                        "ExpressionAttributeValues": {":minus_one": -1, ":one": 1},
                    }},
                ],
            )
            return True
        except ClientError as exc:
            if not _transaction_condition_failed(exc, 0):
                raise

        # Jobs queued before the counter was introduced never reserved a queue slot.
        try:
            self._table.update_item(
                **transition,
                ConditionExpression="#status = :queued AND attribute_not_exists(queueCounted)",
            )
            return True
        except ClientError as exc:
            if _is_conditional_failure(exc):
                return False
            raise

    def finish(self, job_id: str, result: dict[str, Any]) -> bool:
        status = result.get("status")
        if result.get("job_id") != job_id or status not in {"COMPLETED", "FAILED"}:
            raise ValueError("invalid terminal job result")
        try:
            response = self._table.update_item(
                Key=self._key(job_id),
                UpdateExpression=(
                    "SET #status = :terminal, #result = :result, finishedAt = :finished_at"
                ),
                ConditionExpression="#status = :running",
                ExpressionAttributeNames={"#status": "status", "#result": "result"},
                ExpressionAttributeValues={
                    ":running": "RUNNING",
                    ":terminal": status,
                    ":result": result,
                    ":finished_at": utc_now_iso(),
                },
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if _is_conditional_failure(exc):
                return False
            raise
        user_id = response.get("Attributes", {}).get("userId")
        if isinstance(user_id, str):
            self._release_active_lock(user_id, job_id)
        return True

    def list_stale_running(self, cutoff_iso: str, limit: int = 25) -> list[dict[str, Any]]:
        return self._list_stale("RUNNING", "startedAt", cutoff_iso, limit)

    def list_stale_queued(self, cutoff_iso: str, limit: int = 25) -> list[dict[str, Any]]:
        return self._list_stale("QUEUED", "createdAt", cutoff_iso, limit)

    def _list_stale(
        self, status: str, timestamp: str, cutoff_iso: str, limit: int
    ) -> list[dict[str, Any]]:
        # Scan's Limit caps items *evaluated* before filtering, so page until enough
        # matches are found or the table is exhausted.
        scan_kwargs: dict[str, Any] = {
            "FilterExpression": (
                Attr("itemType").eq("JOB")
                & Attr("status").eq(status)
                & Attr(timestamp).lt(cutoff_iso)
            ),
        }
        stale: list[dict[str, Any]] = []
        while len(stale) < limit:
            response = self._table.scan(**scan_kwargs)
            stale.extend(self._to_job_dict(item) for item in response.get("Items", []))
            last_key = response.get("LastEvaluatedKey")
            if not last_key:
                break
            scan_kwargs["ExclusiveStartKey"] = last_key
        return stale[:limit]


class DynamoSubmissionRepository:
    """Private S3 snapshot + DynamoDB verdict history implementing SubmissionRepository."""

    def __init__(self, table: Any, s3_client: Any, bucket: str) -> None:
        self._table = table
        self._s3 = s3_client
        self._bucket = bucket

    @staticmethod
    def _build_snapshot_zip(files: dict[str, str]) -> bytes:
        buffer = io.BytesIO()
        with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
            for path, content in sorted(files.items()):
                archive.writestr(path, content)
        return buffer.getvalue()

    def create(
        self,
        submission_id: str,
        job_id: str,
        user_id: str,
        problem_id: str,
        files: dict[str, str],
    ) -> None:
        created_at = utc_now_iso()
        s3_key = submission_snapshot_key(user_id, problem_id, submission_id)
        self._s3.put_object(
            Bucket=self._bucket,
            Key=s3_key,
            Body=self._build_snapshot_zip(files),
            ContentType="application/zip",
            ServerSideEncryption="AES256",
        )
        self._table.put_item(
            Item={
                "PK": f"USER#{user_id}",
                "SK": f"SUBMISSION#{problem_id}#{created_at}#{submission_id}",
                "GSI1PK": f"JOB#{job_id}#SUBMISSION",
                "GSI1SK": "META",
                "itemType": "SUBMISSION",
                "submissionId": submission_id,
                "jobId": job_id,
                "userId": user_id,
                "problemId": problem_id,
                "createdAt": created_at,
                "snapshotKey": s3_key,
                "status": "QUEUED",
                "verdict": None,
            },
            ConditionExpression="attribute_not_exists(PK) AND attribute_not_exists(SK)",
        )

    def _find_key_by_job_id(self, job_id: str) -> dict[str, str] | None:
        response = self._table.query(
            IndexName="GSI1",
            KeyConditionExpression=Key("GSI1PK").eq(f"JOB#{job_id}#SUBMISSION"),
            Limit=1,
        )
        items = response.get("Items", [])
        if not items:
            return None
        return {"PK": items[0]["PK"], "SK": items[0]["SK"]}

    def start(self, job_id: str) -> None:
        key = self._find_key_by_job_id(job_id)
        if key is None:
            return
        try:
            self._table.update_item(
                Key=key,
                UpdateExpression="SET #status = :running",
                ConditionExpression="#status = :queued",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={":queued": "QUEUED", ":running": "RUNNING"},
            )
        except ClientError as exc:
            if not _is_conditional_failure(exc):
                raise

    def finish(self, job_id: str, result: dict[str, Any]) -> None:
        key = self._find_key_by_job_id(job_id)
        if key is None:
            return
        summary = result.get("summary")
        error = result.get("error")
        error_code = error.get("code") if isinstance(error, dict) else None
        try:
            self._table.update_item(
                Key=key,
                UpdateExpression=(
                    "SET #status = :terminal, verdict = :verdict, "
                    "summary = :summary, errorCode = :error_code"
                ),
                ConditionExpression="#status IN (:queued, :running)",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={
                    ":queued": "QUEUED",
                    ":running": "RUNNING",
                    ":terminal": result["status"],
                    ":verdict": result.get("verdict"),
                    ":summary": summary,
                    ":error_code": error_code,
                },
            )
        except ClientError as exc:
            if not _is_conditional_failure(exc):
                raise

    def list_for_user(self, user_id: str, problem_id: str) -> list[dict[str, Any]]:
        response = self._table.query(
            KeyConditionExpression=(
                Key("PK").eq(f"USER#{user_id}")
                & Key("SK").begins_with(f"SUBMISSION#{problem_id}#")
            ),
            ScanIndexForward=False,
        )
        history: list[dict[str, Any]] = []
        for raw in response.get("Items", []):
            item = _normalize_ddb(raw)
            entry: dict[str, Any] = {
                "submissionId": item["submissionId"],
                "jobId": item["jobId"],
                "createdAt": item["createdAt"],
                "status": item["status"],
                "verdict": item.get("verdict"),
            }
            if item.get("summary") is not None:
                entry["summary"] = item["summary"]
            if item.get("errorCode") is not None:
                entry["error"] = {"code": item["errorCode"]}
            history.append(entry)
        return history


class ExecutionCapacityGuard:
    """Atomic, idempotent global counter for concurrent Fargate runner tasks."""

    def __init__(self, dynamodb_client: Any, table_name: str, max_active: int) -> None:
        if max_active < 1:
            raise ValueError("max_active must be at least 1")
        self._client = dynamodb_client
        self._table_name = table_name
        self._max_active = max_active

    def acquire(self, job_id: str) -> bool:
        """Reserve one global execution slot for a QUEUED job, at most once."""
        try:
            self._client.transact_write_items(
                TransactItems=[
                    {
                        "Update": {
                            "TableName": self._table_name,
                            "Key": {"PK": {"S": f"JOB#{job_id}"}, "SK": {"S": "META"}},
                            "UpdateExpression": "SET capacityAcquired = :true",
                            "ConditionExpression": (
                                "#status = :queued AND attribute_not_exists(capacityAcquired)"
                            ),
                            "ExpressionAttributeNames": {"#status": "status"},
                            "ExpressionAttributeValues": {
                                ":queued": {"S": "QUEUED"},
                                ":true": {"BOOL": True},
                            },
                        }
                    },
                    {
                        "Update": {
                            "TableName": self._table_name,
                            "Key": {"PK": {"S": GLOBAL_PK}, "SK": {"S": ACTIVE_EXECUTIONS_SK}},
                            "UpdateExpression": "ADD activeCount :one",
                            "ConditionExpression": (
                                "attribute_not_exists(activeCount) OR activeCount < :max_active"
                            ),
                            "ExpressionAttributeValues": {
                                ":one": {"N": "1"},
                                ":max_active": {"N": str(self._max_active)},
                            },
                        }
                    },
                ]
            )
            return True
        except ClientError as exc:
            if _is_conditional_failure(exc):
                return False
            raise

    def release(self, job_id: str) -> bool:
        """Release the global execution slot for a job, at most once."""
        try:
            self._client.transact_write_items(
                TransactItems=[
                    {
                        "Update": {
                            "TableName": self._table_name,
                            "Key": {"PK": {"S": f"JOB#{job_id}"}, "SK": {"S": "META"}},
                            "UpdateExpression": "SET capacityReleased = :true",
                            "ConditionExpression": (
                                "capacityAcquired = :true "
                                "AND attribute_not_exists(capacityReleased)"
                            ),
                            "ExpressionAttributeValues": {":true": {"BOOL": True}},
                        }
                    },
                    {
                        "Update": {
                            "TableName": self._table_name,
                            "Key": {"PK": {"S": GLOBAL_PK}, "SK": {"S": ACTIVE_EXECUTIONS_SK}},
                            "UpdateExpression": "ADD activeCount :minus_one",
                            "ConditionExpression": "activeCount >= :one",
                            "ExpressionAttributeValues": {
                                ":minus_one": {"N": "-1"},
                                ":one": {"N": "1"},
                            },
                        }
                    },
                ]
            )
            return True
        except ClientError as exc:
            if _is_conditional_failure(exc):
                return False
            raise

    def active_count(self) -> int:
        response = self._client.get_item(
            TableName=self._table_name,
            Key={"PK": {"S": GLOBAL_PK}, "SK": {"S": ACTIVE_EXECUTIONS_SK}},
            ConsistentRead=True,
        )
        item = response.get("Item")
        if not item or "activeCount" not in item:
            return 0
        return int(item["activeCount"]["N"])
