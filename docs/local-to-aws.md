# Local-to-AWS handoff boundaries

The local API supports the team-authored problem catalog, workspace, run, and submit. AWS work can preserve the HTTP shapes in `backend/README.md`, the package format in `docs/problem-package.md`, and the job ZIP/result JSON in `services/runner/README.md`.

| Boundary | Local implementation | AWS replacement |
| --- | --- | --- |
| Identity verifier | `TokenAuth` maps a server-issued token to a user ID. | `AuthorizerClaimsIdentity` (`backend/aws/api.py`): API Gateway's Cognito JWT authorizer verifies the token; the Lambda re-checks `iss`, `token_use`, client, and `sub` from those claims and never reads a client-provided user ID. |
| Problem catalog | `backend/problem_packages.py` loads versioned packages from `examples/`. | `S3ProblemCatalog` loads validated archives from the private artifacts bucket with the same visible-only projection. |
| Job repository | `JobStore` keeps guarded state in memory. | `DynamoJobRepository` (`backend/aws/execution_store.py`): conditional create/start/finish. A `USER#<sub>`/`ACTIVE_JOB` lock item written in the create transaction makes one active job per user atomic. |
| Submission repository | `LocalSubmissionStore` stores private snapshots and summary history in SQLite. | `DynamoSubmissionRepository`: private S3 snapshots plus DynamoDB metadata/history. |
| Workspace repository | `LocalWorkspaceStore` stores each user's latest files and revision in SQLite. | `S3WorkspaceRepository` (`backend/aws/workspace_store.py`): a uniquely keyed S3 snapshot per save plus a `USER#<sub>`/`WORKSPACE#<problemId>` pointer moved by a conditional revision update. |
| Dispatcher | `LocalDispatcher` schedules a Docker run in a local thread. | `SqsDispatcher` (`backend/aws/dispatcher.py`) stores the job ZIP in private S3 and sends its job ID to SQS. |
| Completion rules | `JobLifecycle` checks state transitions and strips hidden-test details. | Invoke the same rules from the dispatcher/finalizer, with durable conditional updates. |

The API chooses `run` or `submit` and selects the corresponding provided test files before dispatch. A `run` can also include a user-written test module. A `submit` result is reduced to verdict, counts, duration, and a safe error code before either job polling or history can expose it. The runner image already accepts local paths or job-specific presigned HTTPS URLs through `RUNNER_INPUT` and `RUNNER_OUTPUT`.

The workspace contract uses an expected numeric revision. `GET` returns revision `0` and starter files when no saved workspace exists. `PUT` replaces the full editable file set only when the stored revision matches, then increments it. An AWS adapter should keep that compare-and-swap behavior so out-of-order autosave requests return `409` instead of losing newer edits.

The local job store is intentionally volatile. In AWS, the job record, ZIP object, submission snapshot, and final result need durable IDs and retry-safe conditional transitions. Duplicate SQS deliveries and ECS STOPPED events must not overwrite a terminal verdict. The local tests in `backend/tests/` cover those transition and privacy rules without AWS credentials.

The authoring check, `make validate-problem PROBLEM=<id>`, runs locally using the same runner image. If automated problem creation is added later, reuse the package format and isolated validation jobs before making a new package available.
