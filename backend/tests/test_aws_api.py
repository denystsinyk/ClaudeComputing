from __future__ import annotations

import base64
import io
import json
import zipfile
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from zipfile import ZipFile

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

from backend.aws import api as aws_api
from backend.aws.api import ApiAdapters, ApiConfig, AuthorizerClaimsIdentity, LambdaApi
from backend.aws.dispatcher import SqsDispatcher
from backend.aws.execution_store import (
    DynamoJobRepository,
    DynamoSubmissionRepository,
    job_input_key,
    submission_snapshot_key,
)
from backend.aws.problem_catalog import problem_key
from backend.aws.workspace_store import (
    MAX_SNAPSHOT_BYTES,
    S3WorkspaceRepository,
    WorkspaceStoreError,
)
from backend.execution import JobLifecycle
from backend.problem_archive import build_problem_zip
from backend.problem_packages import load_problem
from backend.tests.aws_helpers import BUCKET_NAME, REGION, TABLE_NAME, create_table
from backend.workspaces import LocalWorkspaceStore, WorkspaceConflict

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
POOL_ID = "us-east-1_TestPool"
CLIENT_ID = "spa-client-id"
ISSUER = f"https://cognito-idp.{REGION}.amazonaws.com/{POOL_ID}"
ALICE = "11111111-aaaa-4aaa-8aaa-111111111111"
BOB = "22222222-bbbb-4bbb-8bbb-222222222222"


def access_claims(sub: str = ALICE, **overrides: str) -> dict[str, str]:
    return {
        "iss": ISSUER,
        "token_use": "access",
        "client_id": CLIENT_ID,
        "sub": sub,
        **overrides,
    }


def http_event(
    method: str,
    path: str,
    claims: dict[str, str] | None = None,
    body: object = None,
    *,
    base64_body: bool = False,
) -> dict[str, Any]:
    raw = body if isinstance(body, str) or body is None else json.dumps(body)
    if base64_body and raw is not None:
        raw = base64.b64encode(raw.encode()).decode()
    context: dict[str, Any] = {"http": {"method": method, "path": path}}
    if claims is not None:
        context["authorizer"] = {"jwt": {"claims": claims, "scopes": None}}
    return {
        "version": "2.0",
        "rawPath": path,
        "requestContext": context,
        "body": raw,
        "isBase64Encoded": base64_body,
    }


def payload(response: dict[str, Any]) -> dict[str, Any]:
    assert response["headers"]["Cache-Control"] == "no-store"
    return json.loads(response["body"])


@pytest.fixture
def aws(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        monkeypatch.setenv(name, "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", REGION)
    with mock_aws():
        ddb_client = boto3.client("dynamodb", region_name=REGION)
        create_table(ddb_client)
        s3 = boto3.client("s3", region_name=REGION)
        s3.create_bucket(Bucket=BUCKET_NAME)
        sqs = boto3.client("sqs", region_name=REGION)
        queue_url = sqs.create_queue(QueueName="sudosolver-execution")["QueueUrl"]
        table = boto3.resource("dynamodb", region_name=REGION).Table(TABLE_NAME)
        yield {"table": table, "s3": s3, "sqs": sqs, "queue_url": queue_url}


@pytest.fixture
def lambda_api(aws: dict[str, Any]) -> LambdaApi:
    table, s3 = aws["table"], aws["s3"]
    lifecycle = JobLifecycle(
        DynamoJobRepository(table), DynamoSubmissionRepository(table, s3, BUCKET_NAME)
    )
    adapters = ApiAdapters(
        lifecycle=lifecycle,
        dispatcher=SqsDispatcher(s3, aws["sqs"], BUCKET_NAME, aws["queue_url"]),
        workspaces=S3WorkspaceRepository(table, s3, BUCKET_NAME),
    )
    config = ApiConfig(TABLE_NAME, BUCKET_NAME, aws["queue_url"], POOL_ID, CLIENT_ID, REGION)
    return LambdaApi(config, adapters, EXAMPLES)


def snapshot_keys(aws: dict[str, Any], prefix: str) -> list[str]:
    listed = aws["s3"].list_objects_v2(Bucket=BUCKET_NAME, Prefix=prefix)
    return sorted(item["Key"] for item in listed.get("Contents", []))


def starter(lambda_api: LambdaApi) -> dict[str, str]:
    return payload(
        lambda_api.handle_event(http_event("GET", "/problems/task-store", access_claims()))
    )["files"]


# --- Identity -----------------------------------------------------------------------------


def test_claims_identity_accepts_access_and_id_tokens() -> None:
    assert AuthorizerClaimsIdentity(access_claims(), CLIENT_ID, ISSUER).user_id(None) == ALICE
    id_claims = {"iss": ISSUER, "token_use": "id", "aud": CLIENT_ID, "sub": BOB}
    assert AuthorizerClaimsIdentity(id_claims, CLIENT_ID, ISSUER).user_id(None) == BOB


@pytest.mark.parametrize(
    "claims",
    [
        None,
        {},
        access_claims(iss="https://cognito-idp.us-east-1.amazonaws.com/other-pool"),
        access_claims(client_id="another-app"),
        access_claims(token_use="refresh"),
        {"iss": ISSUER, "token_use": "id", "aud": "another-app", "sub": ALICE},
        access_claims(sub=""),
        access_claims(sub="../etc"),
        access_claims(sub="USER#x"),
    ],
)
def test_claims_identity_fails_closed(claims: object) -> None:
    assert AuthorizerClaimsIdentity(claims, CLIENT_ID, ISSUER).user_id("Bearer ignored") is None


def test_health_is_public_and_other_routes_require_valid_claims(lambda_api: LambdaApi) -> None:
    health = lambda_api.handle_event(http_event("GET", "/health"))
    assert health["statusCode"] == 200 and payload(health) == {"status": "ok"}

    for claims in (None, access_claims(client_id="another-app")):
        denied = lambda_api.handle_event(http_event("GET", "/problems", claims))
        assert denied["statusCode"] == 401
        assert payload(denied) == {"error": {"code": "unauthorized"}}

    catalog = lambda_api.handle_event(http_event("GET", "/problems", access_claims()))
    assert catalog["statusCode"] == 200
    assert "task-store" in {problem["id"] for problem in payload(catalog)["problems"]}


def test_lambda_reads_only_published_catalog_and_keeps_private_tests_out_of_the_browser(
    aws: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    for key, value in {
        "SUDOSOLVER_TABLE_NAME": TABLE_NAME,
        "SUDOSOLVER_ARTIFACTS_BUCKET": BUCKET_NAME,
        "EXECUTION_QUEUE_URL": aws["queue_url"],
        "COGNITO_USER_POOL_ID": POOL_ID,
        "COGNITO_CLIENT_ID": CLIENT_ID,
        "AWS_REGION": REGION,
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(aws_api, "_service", None)

    def invoke(method: str, path: str, claims: dict[str, str], body: object = None) -> dict:
        return aws_api.lambda_handler(http_event(method, path, claims, body), None)

    assert payload(invoke("GET", "/problems", access_claims())) == {"problems": []}
    path = "/problems/task-store"
    assert invoke("GET", path, access_claims())["statusCode"] == 404

    package = load_problem(EXAMPLES, "task-store")
    aws["s3"].put_object(
        Bucket=BUCKET_NAME, Key=problem_key(package.id), Body=build_problem_zip(package)
    )
    assert payload(invoke("GET", "/problems", access_claims())) == {
        "problems": [package.catalog_entry()],
    }
    detail = payload(invoke("GET", path, access_claims()))
    assert detail == package.public_detail()
    assert "hidden_cases" not in json.dumps(detail)
    assert "reference" not in json.dumps(detail)

    for mode, user, expected in [
        ("run", ALICE, set(package.visible_tests)),
        ("submit", BOB, set(package.hidden_tests)),
    ]:
        response = invoke("POST", f"{path}/{mode}", access_claims(user), {"files": detail["files"]})
        assert response["statusCode"] == 202
        data = aws["s3"].get_object(
            Bucket=BUCKET_NAME, Key=job_input_key(payload(response)["jobId"]),
        )["Body"].read()
        with ZipFile(io.BytesIO(data)) as archive:
            assert {name for name in archive.namelist() if name.startswith("tests/")} == expected


# --- Run / submit / jobs ------------------------------------------------------------------


def test_run_persists_job_uploads_input_and_enqueues(
    lambda_api: LambdaApi, aws: dict[str, Any]
) -> None:
    files = starter(lambda_api)
    response = lambda_api.handle_event(
        http_event("POST", "/problems/task-store/run", access_claims(), {"files": files})
    )
    assert response["statusCode"] == 202
    job_id = payload(response)["jobId"]

    item = aws["table"].get_item(Key={"PK": f"JOB#{job_id}", "SK": "META"})["Item"]
    assert item["userId"] == ALICE and item["status"] == "QUEUED"
    archive = aws["s3"].get_object(Bucket=BUCKET_NAME, Key=job_input_key(job_id))["Body"].read()
    with ZipFile(io.BytesIO(archive)) as job_zip:
        names = set(job_zip.namelist())
    assert "job.json" in names and not any("hidden" in name for name in names)
    messages = aws["sqs"].receive_message(QueueUrl=aws["queue_url"])["Messages"]
    assert json.loads(messages[0]["Body"]) == {"jobId": job_id}

    owner = lambda_api.handle_event(http_event("GET", f"/jobs/{job_id}", access_claims()))
    assert owner["statusCode"] == 200 and payload(owner)["status"] == "QUEUED"
    other = lambda_api.handle_event(http_event("GET", f"/jobs/{job_id}", access_claims(BOB)))
    assert other["statusCode"] == 404

    busy = lambda_api.handle_event(
        http_event("POST", "/problems/task-store/run", access_claims(), {"files": files})
    )
    assert busy["statusCode"] == 409


def test_full_queue_rejects_submit_before_storing_any_artifacts(aws: dict[str, Any]) -> None:
    table, s3 = aws["table"], aws["s3"]
    jobs = DynamoJobRepository(table, max_queued=1)
    api = LambdaApi(
        ApiConfig(TABLE_NAME, BUCKET_NAME, aws["queue_url"], POOL_ID, CLIENT_ID, REGION),
        ApiAdapters(
            lifecycle=JobLifecycle(jobs, DynamoSubmissionRepository(table, s3, BUCKET_NAME)),
            dispatcher=SqsDispatcher(s3, aws["sqs"], BUCKET_NAME, aws["queue_url"]),
            workspaces=S3WorkspaceRepository(table, s3, BUCKET_NAME),
        ),
        EXAMPLES,
    )
    jobs.create("queued", ALICE, "task-store")
    event = http_event("POST", "/problems/task-store/submit", access_claims(BOB), {
        "files": starter(api),
    })

    rejected = api.handle_event(event)
    assert rejected["statusCode"] == 409
    assert payload(rejected) == {"error": {"code": "execution_queue_full"}}
    assert snapshot_keys(aws, "") == []

    assert jobs.start("queued")
    assert not jobs.start("queued")
    assert api.handle_event(event)["statusCode"] == 202


def test_submit_stores_private_snapshot_and_history(
    lambda_api: LambdaApi, aws: dict[str, Any]
) -> None:
    files = starter(lambda_api)
    response = lambda_api.handle_event(
        http_event(
            "POST",
            "/problems/task-store/submit",
            access_claims(),
            {"files": files},
            base64_body=True,
        )
    )
    assert response["statusCode"] == 202
    body = payload(response)
    key = submission_snapshot_key(ALICE, "task-store", body["submissionId"])
    assert aws["s3"].head_object(Bucket=BUCKET_NAME, Key=key)

    history = lambda_api.handle_event(
        http_event("GET", "/problems/task-store/submissions", access_claims())
    )
    assert [entry["submissionId"] for entry in payload(history)["submissions"]] == [
        body["submissionId"]
    ]
    bob_history = lambda_api.handle_event(
        http_event("GET", "/problems/task-store/submissions", access_claims(BOB))
    )
    assert payload(bob_history)["submissions"] == []


@pytest.mark.parametrize(
    ("event", "code"),
    [
        (
            http_event("POST", "/problems/task-store/run", access_claims(), "not json"),
            "invalid_json",
        ),
        (
            {
                **http_event("POST", "/problems/task-store/run", access_claims(), "x"),
                "body": "%%%",
                "isBase64Encoded": True,
            },
            "invalid_json",
        ),
        (
            http_event("POST", "/problems/task-store/run", access_claims(), "x" * 300_000),
            "request_too_large",
        ),
    ],
)
def test_malformed_bodies_are_rejected(lambda_api: LambdaApi, event: dict, code: str) -> None:
    response = lambda_api.handle_event(event)
    assert response["statusCode"] == 400
    assert payload(response) == {"error": {"code": code}}


def test_unexpected_store_errors_become_internal_error(
    lambda_api: LambdaApi, aws: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    aws["table"].delete()
    response = lambda_api.handle_event(http_event("GET", "/jobs/abc", access_claims()))
    assert response["statusCode"] == 500
    assert payload(response) == {"error": {"code": "internal_error"}}
    assert ALICE not in capsys.readouterr().out


# --- Workspaces ---------------------------------------------------------------------------


def test_workspace_round_trip_through_lambda(lambda_api: LambdaApi, aws: dict[str, Any]) -> None:
    path = "/problems/task-store/workspace"
    initial = payload(lambda_api.handle_event(http_event("GET", path, access_claims())))
    assert initial["revision"] == 0 and initial["updatedAt"] is None

    files = {**initial["files"], "task_store.py": "# saved in AWS\n"}
    saved = lambda_api.handle_event(
        http_event("PUT", path, access_claims(), {"files": files, "revision": 0})
    )
    assert saved["statusCode"] == 200 and payload(saved)["revision"] == 1
    assert payload(lambda_api.handle_event(http_event("GET", path, access_claims()))) == payload(
        saved
    )

    stale = lambda_api.handle_event(
        http_event("PUT", path, access_claims(), {"files": files, "revision": 0})
    )
    assert stale["statusCode"] == 409
    assert payload(stale) == {"error": {"code": "workspace_conflict"}}
    assert (
        payload(lambda_api.handle_event(http_event("GET", path, access_claims(BOB))))["revision"]
        == 0
    )
    assert len(snapshot_keys(aws, f"workspaces/{ALICE}/task-store/")) == 1


@pytest.fixture(params=["local", "aws"])
def workspace_store(request: pytest.FixtureRequest, tmp_path: Path) -> Any:
    if request.param == "local":
        return LocalWorkspaceStore(tmp_path / "workspaces.sqlite3")
    aws = request.getfixturevalue("aws")
    return S3WorkspaceRepository(aws["table"], aws["s3"], BUCKET_NAME)


def test_workspace_contract_cas_and_isolation(workspace_store: Any) -> None:
    assert workspace_store.get("alice", "task-store") is None
    first = workspace_store.save("alice", "task-store", {"task.py": "v1"}, 0)
    assert first.revision == 1 and first.updated_at
    second = workspace_store.save("alice", "task-store", {"task.py": "v2"}, 1)
    assert second.revision == 2

    for stale_revision in (0, 1, 5):
        with pytest.raises(WorkspaceConflict):
            workspace_store.save("alice", "task-store", {"task.py": "stale"}, stale_revision)
    loaded = workspace_store.get("alice", "task-store")
    assert (loaded.files, loaded.revision) == ({"task.py": "v2"}, 2)
    assert workspace_store.get("bob", "task-store") is None
    assert workspace_store.get("alice", "other-problem") is None
    with pytest.raises(ValueError):
        workspace_store.save("alice", "task-store", {"task.py": "x"}, -1)


def test_workspace_contract_concurrent_first_save(workspace_store: Any) -> None:
    if isinstance(workspace_store, S3WorkspaceRepository):
        # moto evaluates DynamoDB conditions and writes without a lock, so two threads can
        # both pass attribute_not_exists (real DynamoDB is atomic). The AWS store's conflict
        # handling is covered deterministically by the sequential stale-save contract test.
        pytest.skip("moto conditional writes are not atomic across threads")

    def save(content: str) -> str:
        try:
            workspace_store.save("alice", "task-store", {"task.py": content}, 0)
            return content
        except WorkspaceConflict:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(save, ["a", "b"]))
    assert outcomes.count("conflict") == 1
    winner = next(outcome for outcome in outcomes if outcome != "conflict")
    assert workspace_store.get("alice", "task-store").files == {"task.py": winner}


def test_s3_workspace_cleans_up_orphans_and_previous_snapshots(aws: dict[str, Any]) -> None:
    store = S3WorkspaceRepository(aws["table"], aws["s3"], BUCKET_NAME)
    prefix = "workspaces/alice/task-store/"
    store.save("alice", "task-store", {"task.py": "v1"}, 0)
    first_keys = snapshot_keys(aws, prefix)
    store.save("alice", "task-store", {"task.py": "v2"}, 1)
    second_keys = snapshot_keys(aws, prefix)
    assert len(second_keys) == 1 and second_keys != first_keys

    with pytest.raises(WorkspaceConflict):
        store.save("alice", "task-store", {"task.py": "lost"}, 1)
    assert snapshot_keys(aws, prefix) == second_keys

    item = aws["table"].get_item(Key={"PK": "USER#alice", "SK": "WORKSPACE#task-store"})["Item"]
    assert item["itemType"] == "WORKSPACE" and item["snapshotKey"] == second_keys[0]


class AppliedThenRetriedTable:
    """Simulates botocore retrying an update_item whose first attempt was applied."""

    def __init__(self, table: Any) -> None:
        self._table = table
        self.fail_next_update = True

    def __getattr__(self, name: str) -> Any:
        return getattr(self._table, name)

    def update_item(self, **kwargs: Any) -> Any:
        response = self._table.update_item(**kwargs)
        if self.fail_next_update:
            self.fail_next_update = False
            raise ClientError(
                {"Error": {"Code": "ConditionalCheckFailedException", "Message": "retry"}},
                "UpdateItem",
            )
        return response


class AccessDeniedOnceS3:
    """Simulates S3 answering a missing key with 403 when the caller lacks s3:ListBucket."""

    def __init__(self, s3: Any, failures: int = 1) -> None:
        self._s3 = s3
        self.failures = failures

    def __getattr__(self, name: str) -> Any:
        return getattr(self._s3, name)

    def get_object(self, **kwargs: Any) -> Any:
        if self.failures:
            self.failures -= 1
            raise ClientError({"Error": {"Code": "AccessDenied", "Message": "denied"}}, "GetObject")
        return self._s3.get_object(**kwargs)


def test_save_applied_before_retry_is_success_and_keeps_snapshot(aws: dict[str, Any]) -> None:
    table = AppliedThenRetriedTable(aws["table"])
    store = S3WorkspaceRepository(table, aws["s3"], BUCKET_NAME)
    prefix = "workspaces/alice/task-store/"

    saved = store.save("alice", "task-store", {"task.py": "v1"}, 0)
    assert saved.revision == 1
    keys = snapshot_keys(aws, prefix)
    assert len(keys) == 1
    loaded = store.get("alice", "task-store")
    assert (loaded.files, loaded.revision) == ({"task.py": "v1"}, 1)

    # A genuinely stale save still conflicts and leaves no orphan behind.
    with pytest.raises(WorkspaceConflict):
        store.save("alice", "task-store", {"task.py": "stale"}, 0)
    assert snapshot_keys(aws, prefix) == keys


def test_get_rereads_pointer_when_s3_reports_missing_snapshot_as_403(
    aws: dict[str, Any],
) -> None:
    S3WorkspaceRepository(aws["table"], aws["s3"], BUCKET_NAME).save(
        "alice", "task-store", {"task.py": "v1"}, 0
    )
    flaky = AccessDeniedOnceS3(aws["s3"])
    loaded = S3WorkspaceRepository(aws["table"], flaky, BUCKET_NAME).get("alice", "task-store")
    assert loaded.files == {"task.py": "v1"}

    always_denied = AccessDeniedOnceS3(aws["s3"], failures=2)
    with pytest.raises(ClientError):
        S3WorkspaceRepository(aws["table"], always_denied, BUCKET_NAME).get("alice", "task-store")


def test_body_errors_are_checked_after_identity_like_local_server(lambda_api: LambdaApi) -> None:
    bad_base64 = {"body": "%%%", "isBase64Encoded": True}
    health = lambda_api.handle_event({**http_event("GET", "/health"), **bad_base64})
    assert health["statusCode"] == 200

    for body_overrides in (bad_base64, {"body": "x" * 300_000, "isBase64Encoded": False}):
        anonymous = lambda_api.handle_event(
            {**http_event("POST", "/problems/task-store/run"), **body_overrides}
        )
        assert anonymous["statusCode"] == 401


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, contents in entries.items():
            archive.writestr(name, contents)
    return buffer.getvalue()


def _point_workspace_at(aws: dict[str, Any], key: str, data: bytes) -> S3WorkspaceRepository:
    aws["s3"].put_object(Bucket=BUCKET_NAME, Key=key, Body=data)
    aws["table"].put_item(
        Item={
            "PK": "USER#alice",
            "SK": "WORKSPACE#task-store",
            "revision": 1,
            "snapshotKey": key,
            "updatedAt": "2026-12-06T00:00:00.000+00:00",
        }
    )
    return S3WorkspaceRepository(aws["table"], aws["s3"], BUCKET_NAME)


def test_snapshot_reads_are_bounded_by_decompressed_bytes(aws: dict[str, Any]) -> None:
    # Highly compressible: tiny on disk, but expands past MAX_SNAPSHOT_BYTES.
    bomb = _zip_bytes({"task.py": b"0" * (MAX_SNAPSHOT_BYTES + 1)})
    assert len(bomb) < MAX_SNAPSHOT_BYTES
    store = _point_workspace_at(aws, "workspaces/alice/task-store/bomb.zip", bomb)
    with pytest.raises(WorkspaceStoreError, match="too large"):
        store.get("alice", "task-store")


def test_corrupt_snapshot_is_reported_as_invalid(aws: dict[str, Any]) -> None:
    good = _zip_bytes({"task.py": b"print('hello world') " * 50})
    # Set the first deflate block to the reserved type, so decompression raises zlib.error
    # (previously unclassified) while the zip directory stays readable.
    member_data = 30 + len("task.py")
    corrupt = good[:member_data] + bytes([0xFF]) + good[member_data + 1 :]
    store = _point_workspace_at(aws, "workspaces/alice/task-store/corrupt.zip", corrupt)
    with pytest.raises(WorkspaceStoreError, match="invalid"):
        store.get("alice", "task-store")


def test_successful_save_sweeps_stale_orphan_snapshots(aws: dict[str, Any]) -> None:
    prefix = "workspaces/alice/task-store/"
    orphan = f"{prefix}rev-9-crashed.zip"
    aws["s3"].put_object(Bucket=BUCKET_NAME, Key=orphan, Body=b"left behind")
    other_user = "workspaces/bob/task-store/rev-1-x.zip"
    aws["s3"].put_object(Bucket=BUCKET_NAME, Key=other_user, Body=b"bob")

    fresh = S3WorkspaceRepository(aws["table"], aws["s3"], BUCKET_NAME)
    fresh.save("alice", "task-store", {"task.py": "v1"}, 0)
    # Too new to be safely considered abandoned: an in-flight save may still commit it.
    assert orphan in snapshot_keys(aws, prefix)

    sweeping = S3WorkspaceRepository(
        aws["table"], aws["s3"], BUCKET_NAME, stale_snapshot_seconds=-60
    )
    saved = sweeping.save("alice", "task-store", {"task.py": "v2"}, 1)
    remaining = snapshot_keys(aws, prefix)
    assert len(remaining) == 1 and orphan not in remaining
    assert sweeping.get("alice", "task-store").files == {"task.py": "v2"}
    assert saved.revision == 2
    assert snapshot_keys(aws, "workspaces/bob/") == [other_user]
