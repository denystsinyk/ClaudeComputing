"""Transport-independent API behavior for the local prebuilt-problem flow."""

import hmac
import io
import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from backend.execution import JobLifecycle
from backend.jobs import ActiveJobError, ExecutionQueueFull, failed_result
from backend.ports import DispatchError, Dispatcher, IdentityVerifier, WorkspaceRepository
from backend.problem_packages import (
    MAX_SOURCE_BYTES,
    PROBLEM_ID,
    FileProblemCatalog,
    PackageError,
    ProblemCatalog,
    ProblemPackage,
)
from backend.workspaces import MAX_REVISION, WorkspaceConflict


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
        catalog: Path | ProblemCatalog,
        auth: IdentityVerifier,
        lifecycle: JobLifecycle,
        dispatcher: Dispatcher,
        workspaces: WorkspaceRepository,
    ) -> None:
        self.catalog = FileProblemCatalog(catalog) if isinstance(catalog, Path) else catalog
        self.auth = auth
        self.lifecycle = lifecycle
        self.jobs = lifecycle.jobs
        self.submissions = lifecycle.submissions
        self.dispatcher = dispatcher
        self.workspaces = workspaces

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
                packages = self.catalog.list()
            except (OSError, PackageError) as exc:
                raise ApiError(500, "invalid_problem_package") from exc
            return Response(200, {"problems": [package.catalog_entry() for package in packages]})

        parts = path.strip("/").split("/")
        if method == "GET" and len(parts) == 2 and parts[0] == "problems":
            return Response(200, self._problem(parts[1]).public_detail())
        if (
            method == "GET"
            and len(parts) == 3
            and parts[0] == "problems"
            and parts[2] == "submissions"
        ):
            package = self._problem(parts[1])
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
            package = self._problem(parts[1])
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
            package = self._problem(parts[1])
            files, user_tests = self._parse_execution(body, package, mode)
            job_id = uuid.uuid4().hex
            submission_id = uuid.uuid4().hex if mode == "submit" else None
            archive = self._make_job_zip(job_id, files, package, mode, user_tests)
            try:
                self.jobs.create(job_id, user_id, package.id, mode, submission_id)
            except ActiveJobError as exc:
                raise ApiError(409, "active_job_exists") from exc
            except ExecutionQueueFull as exc:
                raise ApiError(409, "execution_queue_full") from exc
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

    def _problem(self, problem_id: str) -> ProblemPackage:
        if not PROBLEM_ID.fullmatch(problem_id):
            raise ApiError(404, "not_found")
        try:
            problem = self.catalog.get(problem_id)
        except (OSError, PackageError) as exc:
            raise ApiError(500, "invalid_problem_package") from exc
        if problem is None:
            raise ApiError(404, "not_found")
        return problem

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
    def _valid_source(contents: object) -> bool:
        if not isinstance(contents, str) or "\0" in contents:
            return False
        try:
            return len(contents.encode("utf-8")) <= MAX_SOURCE_BYTES
        except UnicodeError:
            return False

    @classmethod
    def _validate_files(cls, files: object, package: ProblemPackage) -> dict[str, str]:
        if not isinstance(files, dict) or set(files) != set(package.starter_files):
            raise ApiError(400, "invalid_files")
        if not all(cls._valid_source(contents) for contents in files.values()):
            raise ApiError(400, "invalid_files")
        return files

    @classmethod
    def _parse_execution(
        cls, body: bytes, package: ProblemPackage, mode: str
    ) -> tuple[dict[str, str], str | None]:
        request = cls._parse_json_body(body)
        allowed_keys = {"files", "userTests"} if mode == "run" else {"files"}
        if "files" not in request or request.keys() - allowed_keys:
            raise ApiError(400, "invalid_files")
        files = cls._validate_files(request["files"], package)
        if "userTests" not in request:
            return files, None
        user_tests = request["userTests"]
        if not cls._valid_source(user_tests):
            raise ApiError(400, "invalid_user_tests")
        return files, user_tests if user_tests.strip() else None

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
        job_id: str,
        files: dict[str, str],
        package: ProblemPackage,
        mode: str,
        user_tests: str | None,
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
            if mode == "run" and user_tests is not None:
                # Keep the pytest module distinct from problem files and provided tests.
                filenames = {path.rsplit("/", 1)[-1] for path in (*files, *tests)}
                name = "sudosolver_user_tests.py"
                while name in filenames:
                    name = "_" + name
                archive.writestr(f"tests/{name}", user_tests)
        return buffer.getvalue()
