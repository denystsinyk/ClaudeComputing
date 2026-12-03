# Local application API

This is the local problem generation, workspace, run, and submit flow. It uses the real runner image through Docker. Active job state and provider keys are in memory; generated packages are private local files, while workspaces, submission snapshots, and verdict history are stored in SQLite. It does not use AWS or Cognito.

## Run locally

From the repository root:

```sh
make api-smoke
make api-local
```

`api-smoke` runs and submits the task-store reference solution through Docker, checking both results. `api-local` builds the image and starts an HTTP server on `127.0.0.1:8080`. It prints a random local bearer token. Use that token in the `Authorization: Bearer <token>` header. The token maps to one server-side local identity; a request cannot choose its user ID. Real generation uses your selected provider's key and an application-configured model (`gpt-4.1` for OpenAI, `gemini-3.6-flash` for Gemini, `openai/gpt-oss-120b` for Groq, `nvidia/nemotron-3.5-lightning-30b-a3b` for Nemotron, `openrouter/free` for OpenRouter); tests use fake providers. The server prints its selected Gemini and Nemotron models. To try the newer free-tier Flash model instead, start with `SUDOSOLVER_GEMINI_MODEL=gemini-3.8-flash make api-local`. To override the Nemotron model, start with `SUDOSOLVER_NEMOTRON_MODEL=<model-id> make api-local`. Only the documented Gemini free-tier Flash models are accepted via env var; changing any model requires restarting the API, which clears in-memory keys. Groq uses its default free-tier GPT-OSS model; no env var controls it yet.

The default databases are `backend/.local/workspaces.sqlite3` and `backend/.local/submissions.sqlite3`. Generated packages are under `backend/.local/generated/`. These are Git-ignored. Set `SUDOSOLVER_LOCAL_WORKSPACES_DB` or `SUDOSOLVER_LOCAL_DB` to use another path. Workspaces, generated problems and submission history survive a server restart; unfinished submissions are marked `FAILED` with `local_restart`. Active jobs, saved provider keys and the local token are in memory, so old job IDs cannot be polled after a restart and keys must be reconnected.

## Current endpoints

| Method | Path | Result |
| --- | --- | --- |
| GET | `/health` | `{"status":"ok"}`; no token required. |
| GET | `/problems` | Public prebuilt and owned generated problem catalog; token required. |
| GET | `/problems/{id}` | Instructions, editable starter files, visible tests; token required. |
| GET | `/problems/{id}/workspace` | The current user's saved files and revision; starts with starter files at revision `0`. |
| PUT | `/problems/{id}/workspace` | Save the complete editable file set at an expected revision. |
| POST | `/problems/{id}/run` | Queues a Docker run and returns `202` with `jobId`; token required. |
| POST | `/problems/{id}/submit` | Snapshots the files, queues hidden tests, and returns `202` with `jobId` and `submissionId`; token required. |
| GET | `/jobs/{id}` | Job status and, when finished, runner result; owner only. |
| GET | `/problems/{id}/submissions` | The current user's submission verdict history; token required. |
| GET | `/settings/keys/{provider}` | Returns `{"connected":true/false}`; never the key. `provider` is `openai`, `gemini`, `groq`, `nemotron`, or `openrouter`. |
| PUT | `/settings/keys/{provider}` | Save or replace that provider's key with `{"key":"..."}`. |
| DELETE | `/settings/keys/{provider}` | Delete that provider's saved key. |
| POST | `/problems/generate` | Queue a new private problem; `202` with `jobId`, or `503 generation_capacity_reached` when the bounded queue is full. |

Generate with `{"provider":"nemotron","topic":"random","style":"random","difficulty":"medium","duration":30,"notes":""}`. Omit `provider` to use OpenAI; other fields also have defaults. Topics are `collections`, `strings`, `files`, `application_logic`, `algorithms`, `concurrency`, `systems_concepts`, or `random`; styles are `implementation`, `debugging`, `codebase_extension`, or `random`; durations are 15, 30, or 60 minutes. Notes may contain up to 2,000 characters. Random choices resolve once per job. Poll `/jobs/{id}` for `mode: "generate"`, `provider`, `status: QUEUED/RUNNING/COMPLETED/FAILED`, and `stage: queued/generating/validating/repairing/ready/failed`. Success returns `result.problemId`; failure returns a sanitized `result.error.code`. Generation jobs do not contain reference code, hidden tests, or keys. A failed package may be repaired once; provider errors are not automatically retried. There is no per-user generation or daily quota; the local queue admits eight total active/pending jobs.

Gemini's free API tier is managed by Google AI Studio and has model-specific project rate limits. No billing setting is required in SudoSolver. A free-tier Gemini key is distinct from a Google AI Pro/student subscription. Free-tier inputs and outputs may be used to improve Google products; review [Google's pricing and data-use terms](https://ai.google.dev/gemini-api/docs/pricing) before sending private notes. Check [AI Studio rate limits](https://aistudio.google.com/rate-limit) if a generation is rate-limited. The application does not automatically upgrade or switch providers on failure.

If generation fails, inspect the sanitized `result.error.code` from `/jobs/{id}`. In particular, `gemini_request_rejected` means Google returned HTTP 400 for our request; `gemini_project_unavailable` means HTTP 403 (check project verification and free-tier eligibility); `gemini_model_unavailable` means HTTP 404 for the configured model; `gemini_service_unavailable` means a transient server error; `gemini_payment_required` means HTTP 402; and `gemini_tls_error`, `gemini_dns_error`, `gemini_connection_timeout`, or `gemini_connection_closed` distinguish local transport failures. Google documents 402 for a paid/prepay project with no credits; if AI Studio shows Free tier, check that the key belongs to that exact project before considering billing. The API never returns provider error bodies or keys. Saving a key only stores it; it does not verify model access or make a paid request.

Groq's free tier is managed through GroqCloud and uses `openai/gpt-oss-120b` by default. No billing setting is required in SudoSolver; Groq free-plan limits apply (1,000 requests/day and 8K tokens/minute for that model at publication). A Groq key is distinct from a Google AI Studio key. Check [Groq rate limits](https://console.groq.com/docs/rate-limits) if generation is rate-limited. Because free-tier output budget is tight, Groq generates smaller packages (closer to 100-130 reference lines). The application does not automatically upgrade or switch providers on failure.

Nemotron is available through NVIDIA NIM and uses `nvidia/nemotron-3.5-lightning-30b-a3b` by default. Override it with `SUDOSOLVER_NEMOTRON_MODEL`. No billing setting is required in SudoSolver; NVIDIA NIM offers a free trial tier with no credit card required. A Nemotron key is distinct from a Google AI Studio or Groq key. Check [NVIDIA NIM rate limits](https://build.nvidia.com) if generation is rate-limited; free-tier capacity is intended for evaluation and prototyping. If a generation returns `nemotron_model_end_of_life`, the configured model has been retired — pick a current model from the NVIDIA API catalog and set `SUDOSOLVER_NEMOTRON_MODEL`. The application does not automatically upgrade or switch providers on failure.

OpenRouter uses `openrouter/free` by default, which routes to an available free model. No billing setting is required in SudoSolver; OpenRouter free models have provider-specific rate limits and availability can vary. Because the selected model rotates, problem quality may be less predictable than with a fixed model. The application does not automatically upgrade or switch providers on failure.

Generation uses replaceable key, provider, job, package, validator and scheduler boundaries in `backend/generation.py`, `backend/generated_packages.py`, and `services/generator/`. Local workers call the selected provider; validation archives run only in restricted Docker, not in API/generator processes. For AWS, substitute SSM SecureString, SQS/Lambda, DynamoDB, private S3, and ECS/Fargate adapters at those boundaries; persist job state and make publication idempotent across worker retries.

Run and submit requests use the same JSON body with exactly one `files` object. Its keys must exactly match the problem's editable file names:

```json
{"files":{"task.py":"...Python source...","task_store.py":"...Python source..."}}
```

Start with the `files` returned by `GET /problems/task-store`, edit them, then POST them to `/problems/task-store/run` or `/problems/task-store/submit`. Poll `/jobs/{jobId}` until its status is `COMPLETED` or `FAILED`. A failing assertion produces a completed job with `verdict: "FAIL"`; runner or dispatch errors produce a failed job. Run ZIPs contain visible tests; submit ZIPs contain hidden tests. Submit job results and submission history contain only a verdict and counts, never hidden-test names or failure text. The backend never returns reference files or the job ZIP to the client.

Workspace responses have `files`, `revision`, and `updatedAt`. Before the first save, `GET` returns starter files with revision `0` and `updatedAt: null`. Save with the revision you last loaded:

```json
{"files":{"task.py":"...Python source...","task_store.py":"...Python source..."},"revision":0}
```

`PUT` returns the new revision and timestamp. Send the full editable file set; unknown, missing, or oversized files return `400`. A stale revision returns `409 workspace_conflict`; fetch the current workspace before retrying so an older autosave cannot overwrite newer edits. Run and submit still take explicit file snapshots from their request bodies, so saving a workspace never changes a queued job or past submission.

The local API checks bearer tokens and scopes workspaces, jobs, and submissions to the verified identity. `JobLifecycle` guards `QUEUED → RUNNING → COMPLETED/FAILED` transitions, ignores duplicate dispatch and completion, and filters submit results before storage. The adapter boundaries for a later AWS implementation are in [`ports.py`](ports.py), with a focused [handoff note](../docs/local-to-aws.md). The job ZIP and result formats are in the [runner contract](../services/runner/README.md).
