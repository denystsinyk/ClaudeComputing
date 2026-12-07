"""Exercise the prebuilt problem API through the real local Docker executor."""

import json
import tempfile
from pathlib import Path

from backend.api import Api, TokenAuth
from backend.execution import JobLifecycle, LocalDispatcher
from backend.jobs import JobStore, LocalDockerExecutor
from backend.submissions import LocalSubmissionStore
from backend.workspaces import LocalWorkspaceStore


class ImmediateScheduler:
    def submit(self, function, *args) -> None:
        function(*args)


def main() -> None:
    examples = Path(__file__).resolve().parents[1] / "examples"
    with tempfile.TemporaryDirectory(prefix="sudosolver-smoke-") as directory:
        lifecycle = JobLifecycle(
            JobStore(), LocalSubmissionStore(Path(directory) / "submissions.sqlite3")
        )
        api = Api(
            examples,
            TokenAuth({"smoke-token": "smoke-user"}),
            lifecycle,
            LocalDispatcher(LocalDockerExecutor(), ImmediateScheduler(), lifecycle),
            LocalWorkspaceStore(Path(directory) / "workspaces.sqlite3"),
        )
        detail = api.handle("GET", "/problems/task-store", "Bearer smoke-token")
        if detail.status != 200:
            raise SystemExit(f"Could not load task-store: {detail.payload}")

        files = detail.payload["files"]
        files["task_store.py"] = (examples / "task-store/reference/task_store.py").read_text()
        saved = api.handle(
            "PUT",
            "/problems/task-store/workspace",
            "Bearer smoke-token",
            json.dumps({"files": files, "revision": 0}).encode(),
        )
        loaded = api.handle("GET", "/problems/task-store/workspace", "Bearer smoke-token")
        if saved.status != 200 or loaded.payload["files"] != files:
            raise SystemExit("Workspace save/load smoke test failed")
        for mode in ("run", "submit"):
            request: dict[str, object] = {"files": files}
            if mode == "run":
                request["userTests"] = (
                    "from task_store import TaskStore\n\n"
                    "def test_my_empty_store():\n"
                    "    assert TaskStore().list_all() == []\n"
                )
            accepted = api.handle(
                "POST",
                f"/problems/task-store/{mode}",
                "Bearer smoke-token",
                json.dumps(request).encode(),
            )
            if accepted.status != 202:
                raise SystemExit(f"Could not queue {mode}: {accepted.payload}")
            job_id = accepted.payload["jobId"]
            job = api.handle("GET", f"/jobs/{job_id}", "Bearer smoke-token").payload
            print(json.dumps(job, indent=2))
            if job["status"] != "COMPLETED" or job["result"]["verdict"] != "PASS":
                raise SystemExit(f"Local {mode} API-to-Docker smoke test failed")
            if mode == "run":
                tests = job["result"]["tests"]
                if not any(test["name"].endswith(".test_my_empty_store") for test in tests):
                    raise SystemExit("User-written test did not run")
        history = api.handle("GET", "/problems/task-store/submissions", "Bearer smoke-token")
        if len(history.payload["submissions"]) != 1:
            raise SystemExit("Submission history was not saved")


if __name__ == "__main__":
    main()
