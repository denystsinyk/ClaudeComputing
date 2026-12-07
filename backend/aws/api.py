"""API Gateway HTTP API (payload v2) Lambda entrypoint for the application API."""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import boto3

from backend.api import Api, Response
from backend.aws.dispatcher import SqsDispatcher
from backend.aws.execution_store import DynamoJobRepository, DynamoSubmissionRepository
from backend.aws.logging_utils import log_event
from backend.aws.problem_catalog import S3ProblemCatalog
from backend.aws.workspace_store import S3WorkspaceRepository
from backend.execution import JobLifecycle
from backend.ports import Dispatcher, WorkspaceRepository
from backend.problem_packages import ProblemCatalog

# Not valid UTF-8, so routes that parse a body reject it as invalid_json after auth.
UNDECODABLE_BODY = bytes([0xFF])
COGNITO_SUB = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,127}\Z")
RESPONSE_HEADERS = {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
}


class AuthorizerClaimsIdentity:
    """Identity from claims the API Gateway Cognito JWT authorizer already verified.

    The Authorization header is never parsed here. The claims are re-checked so a
    misconfigured route or authorizer fails closed instead of trusting another pool or app.
    """

    def __init__(self, claims: object, client_id: str, issuer: str) -> None:
        self._claims = claims if isinstance(claims, dict) else {}
        self._client_id = client_id
        self._issuer = issuer

    def user_id(self, authorization: str | None) -> str | None:
        claims = self._claims
        if not self._client_id or claims.get("iss") != self._issuer:
            return None
        token_use = claims.get("token_use")
        if token_use == "access":
            if claims.get("client_id") != self._client_id:
                return None
        elif token_use == "id":
            if claims.get("aud") != self._client_id:
                return None
        else:
            return None
        sub = claims.get("sub")
        if not isinstance(sub, str) or not COGNITO_SUB.fullmatch(sub):
            return None
        return sub


@dataclass(frozen=True)
class ApiConfig:
    table_name: str
    artifacts_bucket: str
    execution_queue_url: str
    user_pool_id: str
    client_id: str
    region: str
    max_queued_jobs: int = 32

    @classmethod
    def from_env(cls) -> ApiConfig:
        return cls(
            table_name=os.environ["SUDOSOLVER_TABLE_NAME"],
            artifacts_bucket=os.environ["SUDOSOLVER_ARTIFACTS_BUCKET"],
            execution_queue_url=os.environ["EXECUTION_QUEUE_URL"],
            user_pool_id=os.environ["COGNITO_USER_POOL_ID"],
            client_id=os.environ["COGNITO_CLIENT_ID"],
            region=os.environ["AWS_REGION"],
            max_queued_jobs=int(os.environ.get("MAX_QUEUED_JOBS", "32")),
        )

    @property
    def issuer(self) -> str:
        return f"https://cognito-idp.{self.region}.amazonaws.com/{self.user_pool_id}"


@dataclass(frozen=True)
class ApiAdapters:
    lifecycle: JobLifecycle
    dispatcher: Dispatcher
    workspaces: WorkspaceRepository


class LambdaApi:
    """Converts HTTP API events to `Api.handle` calls with a per-request verified identity."""

    def __init__(
        self, config: ApiConfig, adapters: ApiAdapters, catalog: Path | ProblemCatalog
    ) -> None:
        self._config = config
        self._adapters = adapters
        self._catalog = catalog

    def handle_event(self, event: dict[str, Any]) -> dict[str, Any]:
        context = event.get("requestContext") or {}
        method = (context.get("http") or {}).get("method", "")
        path = event.get("rawPath", "")
        # Body errors are left to Api so identity is checked first and /health ignores the
        # body, matching the local server. Api enforces MAX_REQUEST_BYTES where it parses JSON.
        body = self._body(event)

        claims = ((context.get("authorizer") or {}).get("jwt") or {}).get("claims")
        api = Api(
            self._catalog,
            AuthorizerClaimsIdentity(claims, self._config.client_id, self._config.issuer),
            self._adapters.lifecycle,
            self._adapters.dispatcher,
            self._adapters.workspaces,
        )
        try:
            response = api.handle(method, path, None, body)
        except Exception as exc:
            log_event(
                "api",
                "handle_request",
                method=method,
                error_category="internal_error",
                exception=type(exc).__name__,
            )
            response = Response(500, {"error": {"code": "internal_error"}})
        return self._respond(response)

    @staticmethod
    def _body(event: dict[str, Any]) -> bytes:
        raw = event.get("body")
        if raw is None:
            return b""
        if not isinstance(raw, str):
            return UNDECODABLE_BODY
        if event.get("isBase64Encoded"):
            # API Gateway caps payloads at 10 MB, so decoding before Api's size check is bounded.
            try:
                return base64.b64decode(raw, validate=True)
            except (binascii.Error, ValueError):
                return UNDECODABLE_BODY
        return raw.encode("utf-8", errors="surrogatepass")

    @staticmethod
    def _respond(response: Response) -> dict[str, Any]:
        return {
            "statusCode": response.status,
            "headers": dict(RESPONSE_HEADERS),
            "body": json.dumps(response.payload, separators=(",", ":")),
        }


def build_adapters(config: ApiConfig) -> ApiAdapters:
    s3_client = boto3.client("s3")
    sqs_client = boto3.client("sqs")
    table = boto3.resource("dynamodb").Table(config.table_name)
    lifecycle = JobLifecycle(
        DynamoJobRepository(table, config.max_queued_jobs),
        DynamoSubmissionRepository(table, s3_client, config.artifacts_bucket),
    )
    return ApiAdapters(
        lifecycle=lifecycle,
        dispatcher=SqsDispatcher(
            s3_client, sqs_client, config.artifacts_bucket, config.execution_queue_url
        ),
        workspaces=S3WorkspaceRepository(table, s3_client, config.artifacts_bucket),
    )


_service: LambdaApi | None = None


def lambda_handler(event: dict[str, Any], _context: object) -> dict[str, Any]:
    """AWS Lambda entrypoint behind the API Gateway HTTP API."""
    global _service
    if _service is None:
        config = ApiConfig.from_env()
        catalog = S3ProblemCatalog(boto3.client("s3"), config.artifacts_bucket)
        _service = LambdaApi(config, build_adapters(config), catalog)
    return _service.handle_event(event)
