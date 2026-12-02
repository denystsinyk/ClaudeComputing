"""Transport-independent API behavior for the local prebuilt-problem flow."""

import hmac
import io
import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from backend.execution import JobLifecycle
from backend.generation import CapacityError, GenerationService, KeyRepository
from backend.generated_packages import LocalGeneratedPackages
from backend.jobs import ActiveJobError, failed_result
from backend.ports import DispatchError, Dispatcher, IdentityVerifier, WorkspaceRepository
from backend.problem_packages import (
    MAX_SOURCE_BYTES,
    PROBLEM_ID,
    PackageError,
    ProblemPackage,
    list_problems,
    load_problem,
)
from backend.workspaces import MAX_REVISION, WorkspaceConflict
from services.generator.contracts import GenerationRequest, PROVIDERS


MAX_REQUEST_BYTES = 256_000


@dataclass(frozen=True)
class Response:
    status: int
    payload: dict


class ApiError(Exception):
    def __init__(self, status: int, code: str) -> None:
        self.status = status
        self.code = code
        super().__init__(code)


class TokenAuth:
    """Local test identity; the caller cannot provide its own user ID."""

    def __init__(self, tokens: dict[str, str]) -> None:
        self._tokens = tokens.copy()

    def user_id(self, authorization: str | None) -> str | None:
        if not authorization or not authorization.startswith("Bearer "):
            return None
        presented = authorization.removeprefix("Bearer ")
        for token, user_id in self._tokens.items():
            try:
                if hmac.compare_digest(presented, token):
                    return user_id
            except TypeError:
                return None
        return None


class Api:
    def __init__(
        self,
        examples_root: Path,
        auth: IdentityVerifier,
        lifecycle: JobLifecycle,
        dispatcher: Dispatcher,
        workspaces: WorkspaceRepository,
        generation: GenerationService | None = None,
        generated: LocalGeneratedPackages | None = None,
        keys: KeyRepository | None = None,
    ) -> None:
        self.examples_root = examples_root
        self.auth = auth
        self.lifecycle = lifecycle
        self.jobs = lifecycle.jobs
        self.submissions = lifecycle.submissions
        self.dispatcher = dispatcher
        self.workspaces = workspaces
        self.generation = generation
        self.generated = generated
        self.keys = keys

    def handle(
        self, method: str, path: str, authorization: str | None = None, body: bytes = b""
    ) -> Response:
        try:
            return self._handle(method, path, authorization, body)
        except ApiError as exc:
            return Response(exc.status, {"error": {"code": exc.code}})

    def _handle(self, method: str, path: str, authorization: str | None, body: bytes) -> Response:
        if method == "GET" and path == "/health":
            return Response(200, {"status": "ok"})

        user_id = self.auth.user_id(authorization)
        if user_id is None:
            raise ApiError(401, "unauthorized")

        if method == "GET" and path == "/problems":
            try:
                packages = list_problems(self.examples_root)
                if self.generated:
                    packages += self.generated.list_for_user(user_id)
            except (OSError, PackageError) as exc:
                raise ApiError(500, "invalid_problem_package") from exc
            return Response(200, {"problems": [package.catalog_entry() for package in packages]})

        if path.startswith("/settings/keys/") and path.removeprefix("/settings/keys/") in PROVIDERS and self.keys:
            provider = path.removeprefix("/settings/keys/")
            if method == "GET":
                return Response(200, {"connected": self.keys.get(user_id, provider) is not None})
            if method == "PUT":
                key = self._parse_json_body(body)
                if (set(key) != {"key"} or not isinstance(key["key"], str)
                    or not 1 <= len(key["key"]) <= 512 or key["key"] != key["key"].strip()
                    or any(ord(char) < 33 or ord(char) > 126 for char in key["key"])):
                    raise ApiError(400, f"invalid_{provider}_key")
                self.keys.put(user_id, key["key"], provider)
                return Response(200, {"connected": True})
            if method == "DELETE":
                self.keys.delete(user_id, provider)
                return Response(200, {"connected": False})

        if method == "POST" and path == "/problems/generate" and self.generation:
            try:
                request = GenerationRequest.parse(self._parse_json_body(body))
            except ValueError as exc:
                raise ApiError(400, "invalid_generation_options") from exc
            if self.keys.get(user_id, request.provider) is None:
                raise ApiError(400, f"{request.provider}_key_required")
            try:
                job_id = self.generation.submit(user_id, request)
            except CapacityError as exc:
                raise ApiError(503, "generation_capacity_reached") from exc
            return Response(202, {"jobId": job_id, "status": "QUEUED"})

        parts = path.strip("/").split("/")
        if method == "GET" and len(parts) == 2 and parts[0] == "problems":
            return Response(200, self._problem(user_id, parts[1]).public_detail())
        if (
            method == "GET"
            and len(parts) == 3
            and parts[0] == "problems"
            and parts[2] == "submissions"
        ):
            package = self._problem(user_id, parts[1])
            try:
                history = self.submissions.list_for_user(user_id, package.id)
            except Exception as exc:
                raise ApiError(500, "submission_store_error") from exc
            return Response(200, {"submissions": history})
        if (
            method in {"GET", "PUT"}
            and len(parts) == 3
            and parts[0] == "problems"
            and parts[2] == "workspace"
        ):
            package = self._problem(user_id, parts[1])
            if method == "GET":
                try:
                    workspace = self.workspaces.get(user_id, package.id)
                except Exception as exc:
                    raise ApiError(500, "workspace_store_error") from exc
                if workspace is None:
                    return Response(
                        200,
                        {"files": package.starter_files.copy(), "revision": 0, "updatedAt": None},
                    )
                if set(workspace.files) != set(package.starter_files):
                    raise ApiError(500, "invalid_workspace")
                return Response(200, workspace.response())
            files, revision = self._parse_workspace(body, package)
            try:
                saved = self.workspaces.save(user_id, package.id, files, revision)
            except WorkspaceConflict as exc:
                raise ApiError(409, "workspace_conflict") from exc
            except Exception as exc:
                raise ApiError(500, "workspace_store_error") from exc
            return Response(200, saved.response())
        if (
            method == "POST"
            and len(parts) == 3
            and parts[0] == "problems"
            and parts[2] in {"run", "submit"}
        ):
            mode = parts[2]
            package = self._problem(user_id, parts[1])
            files = self._parse_files(body, package)
            job_id = uuid.uuid4().hex
            submission_id = uuid.uuid4().hex if mode == "submit" else None
            archive = self._make_job_zip(job_id, files, package, mode)
            try:
                self.jobs.create(job_id, user_id, package.id, mode, submission_id)
            except ActiveJobError as exc:
                raise ApiError(409, "active_job_exists") from exc
            if submission_id is not None:
                try:
                    self.submissions.create(submission_id, job_id, user_id, package.id, files)
                except Exception as exc:
                    self.jobs.start(job_id)
                    self.jobs.finish(job_id, failed_result(job_id, "submission_store_error", mode))
                    raise ApiError(500, "submission_store_error") from exc
            try:
                self.dispatcher.dispatch(job_id, archive)
            except DispatchError:
                self.lifecycle.fail_dispatch(job_id)
            response = {"jobId": job_id, "status": "QUEUED"}
            if submission_id is not None:
                response["submissionId"] = submission_id
            return Response(202, response)
        if method == "GET" and len(parts) == 2 and parts[0] == "jobs":
            if self.generation:
                generation_job = self.generation.jobs.get(parts[1])
                if generation_job:
                    if generation_job["userId"] != user_id:
                        raise ApiError(404, "not_found")
                    return Response(200, {k: v for k, v in generation_job.items() if k != "userId"})
            job = self.jobs.get(parts[1])
            if not job or job["userId"] != user_id:
                raise ApiError(404, "not_found")
            payload = {
                "jobId": job["jobId"],
                "problemId": job["problemId"],
                "mode": job["mode"],
                "status": job["status"],
            }
            if job["submissionId"] is not None:
                payload["submissionId"] = job["submissionId"]
            if job["result"] is not None:
                payload["result"] = job["result"]
            return Response(200, payload)
        raise ApiError(404, "not_found")

    def _problem(self, user_id: str, problem_id: str) -> ProblemPackage:
        if not PROBLEM_ID.fullmatch(problem_id):
            raise ApiError(404, "not_found")
        try:
            if self.generated:
                owned = self.generated.get(user_id, problem_id)
                if owned:
                    return owned
            if not (self.examples_root / problem_id).is_dir():
                raise ApiError(404, "not_found")
            return load_problem(self.examples_root, problem_id)
        except PackageError as exc:
            raise ApiError(500, "invalid_problem_package") from exc

    @staticmethod
    def _parse_json_body(body: bytes) -> dict:
        if len(body) > MAX_REQUEST_BYTES:
            raise ApiError(400, "request_too_large")
        try:
            request = json.loads(body)
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise ApiError(400, "invalid_json") from exc
        if not isinstance(request, dict):
            raise ApiError(400, "invalid_files")
        return request

    @staticmethod
    def _validate_files(files: object, package: ProblemPackage) -> dict[str, str]:
        if not isinstance(files, dict) or set(files) != set(package.starter_files):
            raise ApiError(400, "invalid_files")
        for contents in files.values():
            if not isinstance(contents, str) or "\0" in contents:
                raise ApiError(400, "invalid_files")
            try:
                size = len(contents.encode("utf-8"))
            except UnicodeError as exc:
                raise ApiError(400, "invalid_files") from exc
            if size > MAX_SOURCE_BYTES:
                raise ApiError(400, "invalid_files")
        return files

    @classmethod
    def _parse_files(cls, body: bytes, package: ProblemPackage) -> dict[str, str]:
        request = cls._parse_json_body(body)
        if set(request) != {"files"}:
            raise ApiError(400, "invalid_files")
        return cls._validate_files(request["files"], package)

    @classmethod
    def _parse_workspace(cls, body: bytes, package: ProblemPackage) -> tuple[dict[str, str], int]:
        request = cls._parse_json_body(body)
        if set(request) != {"files", "revision"}:
            raise ApiError(400, "invalid_workspace")
        revision = request["revision"]
        if type(revision) is not int or not 0 <= revision <= MAX_REVISION:
            raise ApiError(400, "invalid_workspace")
        return cls._validate_files(request["files"], package), revision

    @staticmethod
    def _make_job_zip(
        job_id: str, files: dict[str, str], package: ProblemPackage, mode: str
    ) -> bytes:
        metadata = {"schema_version": 1, "job_id": job_id, "mode": mode, "timeout_seconds": 10}
        buffer = io.BytesIO()
        with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
            archive.writestr("job.json", json.dumps(metadata))
            for path, contents in sorted(files.items()):
                archive.writestr(f"submission/{path}", contents)
            tests = package.visible_tests if mode == "run" else package.hidden_tests
            for path, contents in sorted(tests.items()):
                archive.writestr(path, contents)
        return buffer.getvalue()
