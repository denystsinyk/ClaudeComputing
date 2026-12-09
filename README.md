# CS 1660 | Cloud Computing

## Claude Computing: SudoSolver

**Group name:** Claude Computing

**Project name:** SudoSolver

**Approved project scope:** The SudoSolver application and AWS architecture in
our instructor-approved [RFC](RFC.md).

SudoSolver is an invite-only, browser-based platform for practicing **practical
software engineering interview problems**, the kind that go beyond
LeetCode-style algorithms. Instead of reversing a linked list, you implement a
cache, recover abandoned job claims, or extend a small service.

Users sign in, pick a team-authored Python challenge from the catalog, and solve
it in a multi-file Monaco editor in the browser. They can run the visible pytest
tests, write their own tests, submit against hidden tests, and come back later to
their saved code and submission history.

### Motivation

Software engineering interviews now often ask candidates to work in a small,
realistic codebase: debug it, extend it, or build a component under real-world
constraints. SudoSolver offers a catalog of exactly these exercises. The workload
fits the cloud well. Code execution is bursty, so each run gets its own
short-lived Fargate container. The API uses Lambda, and execution containers run
only when jobs are dispatched.

### Features

- Invite-only sign-in through Amazon Cognito (no public sign-up)
- Problem catalog, sorted from easy to hard
- Multi-file Python editor (Monaco) with autosaved workspaces
- **Run Tests** runs the visible pytest tests plus your own draft tests, with
  per-test results, errors, and timing
- **Submit** runs hidden tests and returns a verdict and pass count, never the
  hidden test source
- Submission history for each problem
- Each execution runs in an isolated, resource-limited container

### Catalog

| Problem | ID |
| --- | --- |
| Build a Task Store | `task-store` |
| Filter a Support Inbox by Tags | `support-inbox` |
| Plan Incremental Builds | `incremental-build-planner` |
| Recover Abandoned Job Claims | `job-claim-recovery` |

## Team

| Name | Pitt email | GitHub | Owns |
| --- | --- | --- | --- |
| Denys Tsinyk | det82@pitt.edu | [denystsinyk](https://github.com/denystsinyk) | Frontend & browser IDE |
| Sean Milliken | sem402@pitt.edu | [sean-milliken](https://github.com/sean-milliken) | Application API, authentication & data |
| Jayden Kelly | jak678@pitt.edu | [jkelly924](https://github.com/jkelly924) | Code execution, Terraform & CI/CD |
| Liam Brem | leb253@pitt.edu | [liambrem](https://github.com/liambrem) | Problem package validation |

### Responsibilities

- **Denys Tsinyk (frontend and browser IDE):** The React + TypeScript app in
  [`frontend/`](frontend/): the problem catalog, Monaco multi-file editor, the
  "My tests" drafts, job polling, results and submission history views, and
  Cognito sign-in in the browser.
- **Sean Milliken (application API, authentication, and data):** The HTTP API
  in [`backend/`](backend/): endpoints, verified-identity authorization and
  ownership checks, workspace save/load with revision conflict detection, and the
  AWS adapters (Cognito claims, S3 workspaces, and the DynamoDB data model).
- **Jayden Kelly (code execution, Terraform, and CI/CD):** The AWS
  infrastructure in [`infra/`](infra/), the SQS dispatcher and EventBridge
  finalizer Lambdas, DynamoDB job and submission repositories, global execution
  capacity, stuck-job cleanup, and the GitHub Actions workflows in
  [`.github/workflows/`](.github/workflows/).
- **Liam Brem (problem package validation):** The versioned problem package
  format ([`docs/problem-package.md`](docs/problem-package.md)), the
  team-authored problems in [`examples/`](examples/), validation that the starter
  fails and the reference passes (`make validate-problem`), and the catalog
  publisher (`backend/publish_catalog.py`).

## Code and infrastructure repositories

All project code and infrastructure as code (IaC) are in one repository:
**[denystsinyk/ClaudeComputing](https://github.com/denystsinyk/ClaudeComputing)**.

| Component | Repository location |
| --- | --- |
| React/Monaco frontend | [frontend/](https://github.com/denystsinyk/ClaudeComputing/tree/main/frontend) |
| Application API, AWS adapters, and load-test driver | [backend/](https://github.com/denystsinyk/ClaudeComputing/tree/main/backend) |
| Containerized Python/pytest runner | [services/runner/](https://github.com/denystsinyk/ClaudeComputing/tree/main/services/runner) |
| Terraform infrastructure and deployment scripts | [infra/](https://github.com/denystsinyk/ClaudeComputing/tree/main/infra) |
| GitHub Actions CI/CD | [.github/workflows/](https://github.com/denystsinyk/ClaudeComputing/tree/main/.github/workflows) |
| Team-authored problem packages | [examples/](https://github.com/denystsinyk/ClaudeComputing/tree/main/examples) |

**Grading access:** Give GitHub user `dansc0de` access to this repository before
submission. If any project code or IaC moves to another repository, list its URL
here and give `dansc0de` access there too.

## Deployed AWS architecture

The deployed application follows the approved SudoSolver architecture below.

```mermaid
flowchart TD
    Browser[React + Monaco browser IDE] -->|Load static assets over HTTPS| CDN[CloudFront]
    CDN -->|Origin Access Control| Web[(Private S3: frontend)]
    Browser -->|Sign in| Auth[Cognito user pool]
    Auth -->|JWT access token| Browser
    Browser -->|Authenticated requests and job polling| Gateway[API Gateway: Cognito JWT authorizer]
    Gateway --> API[API Lambda]
    API <--> DB[(DynamoDB: workspaces, jobs, submissions, capacity)]
    API <--> Files[(Private S3: problems, code, results)]
    API --> ExecQ[SQS: execution]
    ExecQ --> Dispatch[Dispatcher Lambda]
    Dispatch --> Runner[ECS/Fargate: one task per run]
    ECR[ECR: runner image] -.->|Image pull| Runner
    Runner <-->|Job-scoped presigned URLs| Files
    Runner --> Events[EventBridge: task stopped]
    Events --> Finalize[Finalizer Lambda]
    Finalize --> DB
    Finalize --> Files
```

**Request flow:**

1. CloudFront serves the React app from private S3. The user signs in through
   Cognito, and the browser sends the resulting JWT with API requests. API
   Gateway validates the token before invoking the API Lambda.
2. The API returns the shared problem catalog and checks the verified user's
   ownership when loading or saving private workspaces and submission history.
   Workspace files live in S3, with revision-controlled pointers in DynamoDB.
3. **Run Tests** sends files to `POST /problems/{id}/run`; **Submit** sends them
   to `POST /problems/{id}/submit`. The API checks capacity, stores job inputs in
   private S3, creates a `QUEUED` job in DynamoDB, and sends its ID to SQS.
   Submissions also receive an immutable code snapshot and history record.
4. The dispatcher Lambda starts a Fargate task using the runner image from ECR.
   The runner downloads its job through a scoped presigned URL, executes Python
   and pytest under resource/time limits, and uploads the result to private S3.
5. An ECS task-stopped event reaches the finalizer through EventBridge. The
   finalizer records the result and releases execution capacity in DynamoDB.
   The browser polls `GET /jobs/{id}` and displays the result. Hidden-test
   submissions expose only a verdict and summary, without private test details.

### AWS services

| Service | Role |
| --- | --- |
| S3 | Private storage for the website, problem packages, workspaces, job inputs/results, and submissions |
| CloudFront | Serves the React app from a private S3 origin |
| Cognito | Invite-only sign-in and JWTs |
| API Gateway | Authenticated REST endpoints |
| Lambda | API, execution dispatcher, and finalizer |
| DynamoDB | Workspace pointers, jobs, submissions, and capacity counters (single-table design) |
| SQS | Buffers execution jobs |
| ECS on Fargate | One short-lived, isolated container per code execution |
| ECR | Stores the pinned Python/pytest runner image |
| EventBridge | Routes ECS task-stopped events to the finalizer |
| CloudWatch Logs | API access logs and Lambda/runner logs for diagnosing requests and jobs |

SQS includes a dead-letter queue, and a scheduled EventBridge rule invokes
cleanup for stale jobs. The dispatcher and finalizer use guarded DynamoDB
updates to tolerate duplicate delivery and enforce execution limits. Networking,
IAM, storage, queues, compute, and these recovery rules are defined in Terraform.

See [ARCHITECTURE.md](ARCHITECTURE.md) for the full design and
[RFC.md](RFC.md) for the project proposal, data model, API, and security notes.

## Demo and load-test deliverables

The recorded demonstration must show the **deployed AWS application** running
end to end: sign in, choose a problem, edit and save multiple files, run tests,
submit against hidden tests, and reopen saved work and submission history.
Include the recording beside this README in the submission ZIP as **`demo.mp4`**
or **`demo.mov`**. If demonstrating in person, the assignment permits omitting
the recording. The recording is a separate deliverable; it is not included in
this repository.

Run the authenticated read-traffic and concurrent execution scenarios in the
[load-test guide](docs/load-test.md) against the deployed API. Include their
actual `report.md` and `summary.json` outputs in a `load-test/` directory in the
submission ZIP, with a short interpretation of latency, throughput, failures,
and execution queueing. Record the deployed version, AWS region, and capacity
limits alongside the results.

**Before submitting one ZIP per group:**

- Include this completed `README.md`, with the group, all members' Pitt emails,
  architecture diagram, component descriptions, and repository links.
- Include `demo.mp4` or `demo.mov`, unless demonstrating in person.
- Include the measured load-test reports and interpretation.
- Confirm `dansc0de` can open every project repository listed above.
- Exclude credentials, access tokens, `.env` files, and Terraform state.

## Repository structure

```text
.
├── frontend/              # React + TypeScript + Monaco
├── backend/               # Python API + authentication + data
├── services/              # Independent workers
│   └── runner/            # Dockerized pytest execution
├── infra/                 # Terraform AWS resources
├── examples/              # Prebuilt interview problems
├── docs/                  # Architecture + API contracts
├── .github/
│   └── workflows/         # CI/CD automation
└── Makefile               # Common development commands
```

## Getting started

### Prerequisites

- Python 3.12+ and [uv](https://docs.astral.sh/uv/)
- Node.js 22 and npm (matching CI)
- Docker (required to run and submit code locally)
- Terraform and the AWS CLI (only for deploying)

### Run locally

Start the local API (builds the runner image first):

```sh
make api-local
```

In a second terminal, start the frontend:

```sh
cd frontend
npm ci
npm run dev
```

Open the URL Vite prints and paste the local bearer token printed by
`make api-local`. Run `make help` to see every development command.

### Tests and checks

```sh
uv run pytest                    # backend and runner tests
uv run ruff check .              # Python lint
npm --prefix frontend test       # frontend tests
npm --prefix frontend run build  # type-check and build
```

## Guides

The prebuilt exercises are in [`examples/`](examples/), with their
package layout described in [`docs/problem-package.md`](docs/problem-package.md).
Run `make help` to see the available development commands.

- The [runner guide](services/runner/README.md) shows how to build and run the
  task-store exercise locally in Docker, using the same job format as AWS.
- The [local API guide](backend/README.md) covers the problem catalog, workspace
  save/load, run, and submit. Add team-authored packages under `examples/<id>/`
  and check them with `make validate-problem PROBLEM=<id>`.
- The [frontend guide](frontend/README.md) covers the local React and Monaco UI.
- The [infrastructure guide](infra/README.md) documents Terraform state
  bootstrapping, AWS deployment, and tearing down to save credits.
- The [load-test guide](docs/load-test.md) covers authenticated API traffic,
  concurrent execution jobs, and reports for the course submission.
- [`docs/local-to-aws.md`](docs/local-to-aws.md) maps the local adapters to their
  AWS counterparts.
