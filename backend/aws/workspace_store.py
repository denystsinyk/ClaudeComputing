"""S3 snapshot + DynamoDB pointer workspace repository with revision compare-and-swap."""

from __future__ import annotations

import io
import uuid
from typing import Any
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from botocore.exceptions import ClientError

from backend.aws.execution_store import _is_conditional_failure, _normalize_ddb, utc_now_iso
from backend.workspaces import MAX_REVISION, Workspace, WorkspaceConflict

MAX_SNAPSHOT_BYTES = 1_000_000
MAX_SNAPSHOT_FILES = 64
MISSING_OBJECT_CODES = {"NoSuchKey", "404", "AccessDenied", "403"}


class WorkspaceStoreError(Exception):
    """A stored workspace snapshot is missing or malformed."""


def workspace_snapshot_key(user_id: str, problem_id: str, revision: int) -> str:
    # A unique suffix keeps a losing concurrent writer from overwriting the winner's object.
    return f"workspaces/{user_id}/{problem_id}/rev-{revision}-{uuid.uuid4().hex}.zip"


class S3WorkspaceRepository:
    """Implements backend.ports.WorkspaceRepository.

    Each save uploads a new immutable snapshot, then moves the DynamoDB pointer with a
    conditional update on the expected revision. Only the pointer decides the winner.
    """

    def __init__(self, table: Any, s3_client: Any, bucket: str) -> None:
        self._table = table
        self._s3 = s3_client
        self._bucket = bucket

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
                return Workspace(files.copy(), committed["revision"], committed["updatedAt"])
            self._delete_quietly(snapshot_key)
            if _is_conditional_failure(exc):
                raise WorkspaceConflict from exc
            raise

        previous_key = response.get("Attributes", {}).get("snapshotKey")
        if previous_key and previous_key != snapshot_key:
            self._delete_quietly(previous_key)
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
                if len(entries) > MAX_SNAPSHOT_FILES or (
                    sum(entry.file_size for entry in entries) > MAX_SNAPSHOT_BYTES
                ):
                    raise WorkspaceStoreError("workspace snapshot too large")
                return {entry.filename: archive.read(entry).decode("utf-8") for entry in entries}
        except (BadZipFile, UnicodeError) as exc:
            raise WorkspaceStoreError("invalid workspace snapshot") from exc

    def _delete_quietly(self, key: str) -> None:
        try:
            self._s3.delete_object(Bucket=self._bucket, Key=key)
        except ClientError:
            # Orphaned snapshots are private and harmless; never fail a save over cleanup.
            pass
