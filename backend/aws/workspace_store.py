"""S3 snapshot + DynamoDB pointer workspace repository with revision compare-and-swap."""

from __future__ import annotations

import io
import uuid
import zlib
from datetime import datetime, timedelta, timezone
from typing import Any
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from botocore.exceptions import ClientError

from backend.aws.execution_store import _is_conditional_failure, _normalize_ddb, utc_now_iso
from backend.workspaces import MAX_REVISION, Workspace, WorkspaceConflict

MAX_SNAPSHOT_BYTES = 1_000_000
MAX_SNAPSHOT_FILES = 64
MISSING_OBJECT_CODES = {"NoSuchKey", "404", "AccessDenied", "403"}
# Far beyond the 30s API Lambda timeout, so an in-flight save's upload is never swept.
STALE_SNAPSHOT_SECONDS = 300


class WorkspaceStoreError(Exception):
    """A stored workspace snapshot is missing or malformed."""


def workspace_snapshot_prefix(user_id: str, problem_id: str) -> str:
    return f"workspaces/{user_id}/{problem_id}/"


def workspace_snapshot_key(user_id: str, problem_id: str, revision: int) -> str:
    # A unique suffix keeps a losing concurrent writer from overwriting the winner's object.
    return f"{workspace_snapshot_prefix(user_id, problem_id)}rev-{revision}-{uuid.uuid4().hex}.zip"


class S3WorkspaceRepository:
    """Implements backend.ports.WorkspaceRepository.

    Each save uploads a new immutable snapshot, then moves the DynamoDB pointer with a
    conditional update on the expected revision. Only the pointer decides the winner.
    """

    def __init__(
        self,
        table: Any,
        s3_client: Any,
        bucket: str,
        stale_snapshot_seconds: int = STALE_SNAPSHOT_SECONDS,
    ) -> None:
        self._table = table
        self._s3 = s3_client
        self._bucket = bucket
        self._stale_after = timedelta(seconds=stale_snapshot_seconds)

    @staticmethod
    def _key(user_id: str, problem_id: str) -> dict[str, str]:
        return {"PK": f"USER#{user_id}", "SK": f"WORKSPACE#{problem_id}"}

    def _pointer(self, user_id: str, problem_id: str) -> dict[str, Any] | None:
        response = self._table.get_item(Key=self._key(user_id, problem_id), ConsistentRead=True)
        item = response.get("Item")
        return _normalize_ddb(item) if item else None

    def get(self, user_id: str, problem_id: str) -> Workspace | None:
        for attempt in range(2):
            pointer = self._pointer(user_id, problem_id)
            if pointer is None:
                return None
            try:
                files = self._read_snapshot(pointer["snapshotKey"])
            except ClientError as exc:
                code = exc.response.get("Error", {}).get("Code")
                # A concurrent save may have replaced and deleted this snapshot; re-read once.
                # Without s3:ListBucket, S3 reports a missing key as AccessDenied/403.
                if code in MISSING_OBJECT_CODES and attempt == 0:
                    continue
                raise
            return Workspace(files, pointer["revision"], pointer["updatedAt"])
        raise WorkspaceStoreError("workspace snapshot unavailable")

    def save(
        self, user_id: str, problem_id: str, files: dict[str, str], expected_revision: int
    ) -> Workspace:
        if type(expected_revision) is not int or not 0 <= expected_revision <= MAX_REVISION:
            raise ValueError("invalid revision")
        new_revision = expected_revision + 1
        snapshot_key = workspace_snapshot_key(user_id, problem_id, new_revision)
        updated_at = utc_now_iso()
        self._s3.put_object(
            Bucket=self._bucket,
            Key=snapshot_key,
            Body=self._build_snapshot(files),
            ContentType="application/zip",
            ServerSideEncryption="AES256",
        )

        if expected_revision == 0:
            condition = "attribute_not_exists(PK)"
            values: dict[str, Any] = {}
        else:
            condition = "revision = :expected"
            values = {":expected": expected_revision}
        try:
            response = self._table.update_item(
                Key=self._key(user_id, problem_id),
                UpdateExpression=(
                    "SET itemType = :item_type, userId = :user_id, problemId = :problem_id, "
                    "revision = :revision, snapshotKey = :snapshot_key, updatedAt = :updated_at"
                ),
                ConditionExpression=condition,
                ExpressionAttributeValues={
                    **values,
                    ":item_type": "WORKSPACE",
                    ":user_id": user_id,
                    ":problem_id": problem_id,
                    ":revision": new_revision,
                    ":snapshot_key": snapshot_key,
                    ":updated_at": updated_at,
                },
                ReturnValues="UPDATED_OLD",
            )
        except ClientError as exc:
            # botocore retries throttled, 5xx, and lost-response calls on its own. If an earlier
            # attempt was applied, the retry fails the revision condition even though our
            # snapshot is now live, so check the pointer before deleting or reporting a conflict.
            try:
                committed = self._committed(user_id, problem_id, snapshot_key)
            except ClientError:
                raise exc from None
            if committed is not None:
                self._sweep_orphans(user_id, problem_id, snapshot_key)
                return Workspace(files.copy(), committed["revision"], committed["updatedAt"])
            self._delete_quietly(snapshot_key)
            if _is_conditional_failure(exc):
                raise WorkspaceConflict from exc
            raise

        previous_key = response.get("Attributes", {}).get("snapshotKey")
        if previous_key and previous_key != snapshot_key:
            self._delete_quietly(previous_key)
        self._sweep_orphans(user_id, problem_id, snapshot_key)
        return Workspace(files.copy(), new_revision, updated_at)

    def _committed(
        self, user_id: str, problem_id: str, snapshot_key: str
    ) -> dict[str, Any] | None:
        """Return the pointer if it already references snapshot_key, else None."""
        pointer = self._pointer(user_id, problem_id)
        if pointer is not None and pointer.get("snapshotKey") == snapshot_key:
            return pointer
        return None

    @staticmethod
    def _build_snapshot(files: dict[str, str]) -> bytes:
        buffer = io.BytesIO()
        with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
            for path, contents in sorted(files.items()):
                archive.writestr(path, contents)
        return buffer.getvalue()

    def _read_snapshot(self, key: str) -> dict[str, str]:
        response = self._s3.get_object(Bucket=self._bucket, Key=key)
        data = response["Body"].read(MAX_SNAPSHOT_BYTES + 1)
        if len(data) > MAX_SNAPSHOT_BYTES:
            raise WorkspaceStoreError("workspace snapshot too large")
        try:
            with ZipFile(io.BytesIO(data)) as archive:
                entries = archive.infolist()
                if len(entries) > MAX_SNAPSHOT_FILES:
                    raise WorkspaceStoreError("workspace snapshot too large")
                files: dict[str, str] = {}
                remaining = MAX_SNAPSHOT_BYTES
                for entry in entries:
                    # Count bytes actually decompressed; the declared file_size is untrusted.
                    with archive.open(entry) as member:
                        contents = member.read(remaining + 1)
                    if len(contents) > remaining:
                        raise WorkspaceStoreError("workspace snapshot too large")
                    remaining -= len(contents)
                    files[entry.filename] = contents.decode("utf-8")
                return files
        except (BadZipFile, UnicodeError, zlib.error, EOFError, NotImplementedError) as exc:
            raise WorkspaceStoreError("invalid workspace snapshot") from exc

    def _sweep_orphans(self, user_id: str, problem_id: str, current_key: str) -> None:
        """Delete this workspace's unreferenced snapshots older than the stale threshold.

        Orphans come from a crash between upload and pointer update, a failed cleanup delete,
        or a retried save. Best effort: a failure here never fails the save.
        """
        cutoff = datetime.now(timezone.utc) - self._stale_after
        try:
            listed = self._s3.list_objects_v2(
                Bucket=self._bucket,
                Prefix=workspace_snapshot_prefix(user_id, problem_id),
                MaxKeys=100,
            )
        except ClientError:
            return
        for item in listed.get("Contents", []):
            if item["Key"] != current_key and item["LastModified"] < cutoff:
                self._delete_quietly(item["Key"])

    def _delete_quietly(self, key: str) -> None:
        try:
            self._s3.delete_object(Bucket=self._bucket, Key=key)
        except ClientError:
            # Orphaned snapshots are private and harmless; never fail a save over cleanup.
            pass
