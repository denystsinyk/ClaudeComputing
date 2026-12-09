# CS 1660 | Cloud Computing

## Claude Computing: SudoSolver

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
short-lived Fargate container, and most of the stack sits idle (and nearly free)
when nobody is practicing.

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

| Name | Pitt username | GitHub | Owns |
| --- | --- | --- | --- |
| Denys Tsinyk | det82 | [denystsinyk](https://github.com/denystsinyk) | Frontend & browser IDE |
| Sean Milliken | sem402 | [sean-milliken](https://github.com/sean-milliken) | Application API, authentication & data |
| Jayden Kelly | jak678 | [jkelly924](https://github.com/jkelly924) | Code execution, Terraform & CI/CD |
| Liam Brem | leb253 | [liambrem](https://github.com/liambrem) | Problem package validation |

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

## Architecture

```mermaid
flowchart TD
    Browser[React + Monaco browser IDE] -->|Cognito JWT| API[API Gateway + API Lambda]
    Browser -. hosted via .-> Web[CloudFront + private S3]
    API <--> DB[(DynamoDB: metadata, jobs, ownership)]
    API <--> Files[(Private S3: problems, code, results)]
    API --> ExecQ[SQS: execution]
    ExecQ --> Dispatch[Dispatcher Lambda]
    Dispatch --> Runner[ECS/Fargate: one task per run]
    Runner <-->|Job-scoped presigned URLs| Files
    Runner --> Events[EventBridge: task stopped]
    Events --> Finalize[Finalizer Lambda]
    Finalize --> DB
    Finalize --> Files
```

**How a submission flows:** The browser sends the user's files to
`POST /problems/{id}/submit`. The API Lambda checks ownership and capacity,
stores a snapshot in S3, creates a `QUEUED` job in DynamoDB, and queues it on
SQS. The dispatcher launches a one-off Fargate task, which runs the code against
the hidden tests under time and resource limits and uploads the results. When
the task stops, EventBridge triggers the finalizer, which records the verdict.
Meanwhile the browser polls `GET /jobs/{id}`.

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

See [ARCHITECTURE.md](ARCHITECTURE.md) for the full design and
[RFC.md](RFC.md) for the project proposal, data model, API, and security notes.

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

- Python 3 and [uv](https://docs.astral.sh/uv/)
- Node.js and npm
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
npm install
npm run dev
```

Open the URL Vite prints and paste the local bearer token printed by
`make api-local`. Run `make help` to see every development command.

### Tests and checks

```sh
uv run pytest                 # backend and runner tests
uv run ruff check .           # Python lint
cd frontend && npm test       # frontend tests
cd frontend && npm run build  # type-check and build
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
