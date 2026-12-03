# Local-to-AWS handoff boundaries

The local API supports prebuilt and owner-scoped generated problems, generation, workspace, run, and submit. AWS work can preserve the HTTP shapes in `backend/README.md`, the package format in `docs/problem-package.md`, and the job ZIP/result JSON in `services/runner/README.md`.

| Boundary | Local implementation | AWS replacement |
| --- | --- | --- |
| Identity verifier | `TokenAuth` maps a server-issued token to a user ID. | Verify Cognito JWT claims; never use a client-provided user ID. |
| Job repository | `JobStore` keeps guarded state in memory. | DynamoDB conditional writes for create/start/finish and owner lookup. |
| Submission repository | `LocalSubmissionStore` stores private snapshots and summary history in SQLite. | Private S3 snapshots plus DynamoDB metadata/history. |
| Workspace repository | `LocalWorkspaceStore` stores each user's latest files and revision in SQLite. | Private S3 snapshot plus DynamoDB revision/pointer with a conditional update. |
| Dispatcher | `LocalDispatcher` schedules a Docker run in a local thread. | Store the job ZIP in private S3 and send its job ID to SQS. |
| Completion rules | `JobLifecycle` checks state transitions and strips hidden-test details. | Invoke the same rules from the dispatcher/finalizer, with durable conditional updates. |

The API chooses `run` or `submit` and selects only the corresponding test files before dispatch. A `submit` result is reduced to verdict, counts, duration, and a safe error code before either job polling or history can expose it. The runner image already accepts local paths or job-specific presigned HTTPS URLs through `RUNNER_INPUT` and `RUNNER_OUTPUT`.

The workspace contract uses an expected numeric revision. `GET` returns revision `0` and starter files when no saved workspace exists. `PUT` replaces the full editable file set only when the stored revision matches, then increments it. An AWS adapter should keep that compare-and-swap behavior so out-of-order autosave requests return `409` instead of losing newer edits.

The local job store is intentionally volatile. In AWS, the job record, ZIP object, submission snapshot, and final result need durable IDs and retry-safe conditional transitions. Duplicate SQS deliveries and ECS STOPPED events must not overwrite a terminal verdict. The local tests in `backend/tests/` cover those transition and privacy rules without AWS credentials.

## Generation handoff

| Boundary | Local implementation | AWS replacement |
| --- | --- | --- |
| Provider key repository | `MemoryKeys` stores per-user, per-provider keys in process memory. | SSM SecureString keyed by verified Cognito identity and allowlisted provider; API writes/deletes, generator reads. Resolve at each provider call, never place the key in a queued message. |
| Provider | `OpenAIProvider` calls the Responses API; `GeminiProvider` calls Gemini GenerateContent; `GroqProvider` calls Groq's OpenAI-compatible chat endpoint; `NemotronProvider` calls NVIDIA NIM's OpenAI-compatible chat endpoint; `OpenRouterProvider` calls OpenRouter's OpenAI-compatible chat endpoint with bounded output tokens. All implement the `Provider` protocol. | Use the same provider contract in generation Lambda, with application-selected models and bounded call time/size. |
| Admission and dispatch | `GenerationService` admits up to eight queued/running jobs and schedules a separate thread pool. | Bounded global SQS backlog/admission plus generation Lambda concurrency; persist a job before enqueueing and reconcile send failures. No per-user generation quota. |
| Generation job state | `GenerationJobs` guards one start/finish per job in memory. | DynamoDB conditional state transitions and lease/timeout recovery for at-least-once SQS deliveries; expose only sanitized stages/results. |
| Package repository | `LocalGeneratedPackages` writes an owner-scoped directory atomically. | Private S3 objects plus owner metadata in DynamoDB; stage artifacts under an unpublished key, then publish metadata conditionally by deterministic `g-{jobId}`. Never enumerate uncommitted artifacts. |
| Validation | `PackageValidator` builds runner ZIPs and calls `LocalDockerExecutor`. | Dispatch the same `validate` archives to isolated Fargate runner tasks, await their results without running generated code in Lambda, and keep runner outputs private. Bound global validation execution capacity. |

The local generation worker completes validation synchronously inside its own thread. AWS must persist its progress across asynchronous validation dispatch and completion (or use an explicitly bounded wait within the generation worker); a Lambda timeout must not leave a job permanently RUNNING. An already-sent provider call can finish after a key is deleted, but the next repair call must re-read that provider's key. Repeated delivery of a completed job must never call the provider again or republish a different package. Generated packages persist locally across server restarts, but in-memory generation jobs and keys do not.
