CS 1660 / 2060 Final Project Proposal

**RFC 0001: SudoSolver**

| **Field**    | **Value**                                                                                      |
| ------------ | ---------------------------------------------------------------------------------------------- |
| Status       | Draft                                                                                          |
| Repository   | [*https://github.com/denystsinyk/ClaudeCompute*](https://github.com/denystsinyk/ClaudeCompute) |
| Last updated | *2026-12-05*                                                                                   |

# Team

| **Name**      | **Pitt username** | **GitHub**                                                   | **Owns**                               |
| ------------- | ----------------- | ------------------------------------------------------------ | -------------------------------------- |
| Denys Tsinyk  | det82             | [github.com/denystsinyk](https://github.com/denystsinyk)     | Frontend & browser IDE                 |
| Sean Milliken | sem402            | [github.com/sean-milliken](https://github.com/sean-milliken) | Application API, authentication & data |
| Jayden Kelly  | jak678            | [github.com/jkelly924](https://github.com/jkelly924)         | Code execution, Terraform & CI/CD      |
| Liam Brem     | leb253            | [github.com/liambrem](https://github.com/liambrem)           | Problem package validation            |

# Summary

SudoSolver is a browser-based platform for practicing practical software engineering interview problems beyond traditional LeetCode-style algorithms. Users sign in, choose a team-authored challenge from the catalog, and solve it in a lightweight multi-file Python editor. They can run visible tests, submit solutions against hidden tests, and return later to saved code and submission results.

# Motivation

Software engineering interviews increasingly include tasks such as implementing a cache, debugging an existing codebase, or extending a small service. SudoSolver offers a catalog focused on these workflows. Cloud infrastructure supports bursty code execution: Lambda and SQS handle asynchronous work, Fargate provides a fresh execution environment for each run, and S3/DynamoDB preserve user work across sessions. Most infrastructure can remain idle when nobody is practicing.

# Goals and Non-Goals

## Goals

- Users can sign in through an invite-only account and browse 1–2 prebuilt Python problems.
- Users can edit multiple Python files in-browser and have their working code autosaved.
- Users can run provided visible pytest tests and see per-test results, errors, and execution time.
- Users can submit code against hidden tests and review their verdict and past submissions.
- A GitHub Actions workflow builds the execution image into ECR, and the AWS stack is deployed using Terraform.

## Non-Goals

- Languages other than Python, external Python packages, or a full terminal/cloud IDE.
- Learner-driven problem generation, multi-round interviews, or AI code review.
- Payments or large-scale public registration.
- Production-grade sandboxing for arbitrary hostile code or multi-region availability.

# Architecture

The React/Monaco frontend is served from private S3 through CloudFront. Cognito authenticates users; API Gateway and Lambda handle application requests. DynamoDB stores metadata and job status, while private S3 stores code and test artifacts. SQS queues code execution jobs. An execution dispatcher Lambda launches a one-off Fargate task. EventBridge reports task completion to a finalizer Lambda. These AWS resources remain a target; the local implementation uses replaceable job and runner adapters. Team members validate catalog packages offline using the same runner image.



Example request: submitting a solution

- An authenticated user clicks Submit in the browser IDE; the frontend sends their current files to POST /problems/{id}/submit through API Gateway.
- The API Lambda checks ownership and execution capacity, saves a submission snapshot in private S3, creates a QUEUED job in DynamoDB, and sends its job ID to the execution SQS queue. It returns 202 Accepted with the job ID.
- A dispatcher Lambda launches a single Fargate task using the runner image stored in ECR. The trusted runner receives short-lived, job-specific S3 presigned URLs for inputs and output.
- The runner loads the submitted Python files and hidden pytest tests, executes them with time/resource limits, and uploads a results artifact to S3. The submitted code does not receive application IAM credentials.
- ECS emits a STOPPED event through EventBridge. A finalizer Lambda retrieves the results, records the verdict and immutable submission in DynamoDB, and marks the job COMPLETED or FAILED.
- The frontend polls GET /jobs/{jobId} and displays the pass count and verdict without returning the hidden test source.





# AWS Services

| **#** | **Service**                         | **Role in our system**                                                         | **Why this and not an alternative**                                                    |
| ----- | ----------------------------------- | ------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------- |
| 1     | Amazon S3                           | Private storage for the website, codebases, tests, workspaces, and results     | Better suited to files and snapshots than DynamoDB items                               |
| 2     | Amazon CloudFront                   | Serves the React app from a private S3 origin                                  | CDN delivery without an always-running web server                                      |
| 3     | Amazon Cognito                      | Invite-only sign-in and JWT issuance                                           | Avoids building and securing custom authentication                                     |
| 4     | Amazon API Gateway                  | Exposes authenticated REST endpoints                                           | Native Lambda integration instead of a dedicated load balancer                         |
| 5     | AWS Lambda                          | Handles the API, dispatching, and finalization                                  | Scales to sporadic requests without an idle server                                     |
| 6     | Amazon DynamoDB                     | Stores problems, ownership, saved-work metadata, jobs, and submissions | Serverless key-value access instead of managing RDS                                    |
| 7     | Amazon SQS                          | Buffers execution jobs                                                         | Durable asynchronous processing instead of long HTTP requests                          |
| 8     | Amazon ECS with Fargate             | Starts one short-lived container per code execution                            | Better workload isolation and resource controls than running code in API Lambda        |
| 9     | Amazon ECR                          | Stores the pinned Python/pytest runner Docker image                            | Private AWS-native container registry integrated with GitHub Actions                   |
| 10    | Amazon EventBridge                  | Routes ECS task completion events to the finalizer                             | Event-based completion handling instead of constantly polling ECS                      |

# Data Model

**DynamoDB access patterns (first):** Load a user's profile, load or update a workspace, retrieve a job, list submissions for a problem, and enforce global execution capacity. Catalog listings and individual packages come from the private artifacts bucket.

We will use one DynamoDB table, `SudoSolver`, with `PK` and `SK` plus `GSI1PK` / `GSI1SK` for list queries:

| **Item**                 | **PK**        | **SK**                                     | **Key fields / index**                                                                                             |
| ------------------------ | ------------- | ------------------------------------------ | ------------------------------------------------------------------------------------------------------------------ |
| User                     | USER#\<sub>   | PROFILE                                    | Cognito user ID, createdAt                                                                                         |
| Workspace                | USER#\<sub>   | WORKSPACE#\<problemId>                     | Latest S3 snapshot key, updatedAt                                                                                  |
| Job                      | JOB#\<id>     | META                                       | userId, problemId, type, status, timestamps, result key; GSI1 for user's job history                               |
| Submission               | USER#\<sub>   | SUBMISSION#\<problemId>#\<timestamp>#\<id> | Immutable S3 snapshot key, verdict, pass count                                                                     |
| Global execution counter | GLOBAL        | ACTIVE_EXECUTIONS                          | Bounded active Fargate executions, updated atomically |
| Active job lock          | USER#\<sub>   | ACTIVE_JOB                                 | jobId of the user's queued/running job; set in the job-create transaction, cleared on finish |

**S3 layout:** A private frontend bucket contains `index.html` and `assets/*` (readable only through CloudFront Origin Access Control). A separate private artifacts bucket contains `problems/public/<id>/package.zip`, `workspaces/<sub>/<problemId>/rev-<n>-<id>.zip` (the current snapshot is chosen by the DynamoDB workspace item's conditional revision update), `jobs/<jobId>/input.zip`, `jobs/<jobId>/results.json`, and `submissions/<sub>/<problemId>/<submissionId>.zip`. Problem packages distinguish starter files, visible tests, hidden tests, and reference solutions. The browser never receives hidden test files or reference solutions. The API authorizes each artifact access; execution runners use short-lived presigned URLs for specific job objects.



# API

All endpoints except `/health` require a valid Cognito JWT. Workspace, submission, and job endpoints also check resource ownership.

| **Method** | **Path**                   | **Auth** | **Description**                                       |
| ---------- | -------------------------- | -------- | ----------------------------------------------------- |
| GET        | /health                    | No       | Basic API health check                                |
| GET        | /problems                  | Yes      | List team-authored catalog problems                    |
| GET        | /problems/{id}             | Yes      | Get accessible problem instructions and visible files |
| GET        | /problems/{id}/workspace   | Yes      | Load saved working files                              |
| PUT        | /problems/{id}/workspace   | Yes      | Autosave editable files                               |
| POST       | /problems/{id}/run         | Yes      | Queue visible tests and user-written tests            |
| POST       | /problems/{id}/submit      | Yes      | Queue hidden tests and create submission              |
| GET        | /jobs/{id}                 | Yes      | Poll execution status and results                     |
| GET        | /problems/{id}/submissions | Yes      | List prior submission verdicts                        |

Expected errors: 400 for malformed files, 401 for missing/invalid tokens, 404 for unknown problems or inaccessible jobs, and 409 for conflicting execution jobs, a full global execution queue, or stale workspace writes.

## Problem authoring

Team members add packages under `examples/<id>/` using the [versioned package format](docs/problem-package.md). Before adding a problem, run `make validate-problem PROBLEM=<id>` to confirm the starter fails at least one test without test errors and the reference passes both test sets. The [catalog publisher](docs/problem-package.md#publish-to-the-private-catalog) runs this validation before uploading each package to private S3. Publishing does not require an API redeploy.

# Infrastructure as Code

Terraform will use a single infra/environments/dev root module and reusable modules for frontend, API/authentication, data, queues, and execution infrastructure. State lives in a separate private S3 backend with locking enabled; that state bucket is bootstrapped once and does not count toward the service requirement. The app stack, IAM roles, queue policies, networking, storage, and EventBridge rules are declared in Terraform. Catalog packages are published separately from infrastructure provisioning.



From a fresh clone, a teammate installs Terraform/AWS CLI, configures an authorized AWS role, initializes the backend, runs terraform plan and terraform apply (or uses the manual deployment workflow), and deploys the frontend and runner image using GitHub Actions. Required environment variables and bootstrap steps will be documented in the README.

# CI/CD

- Pull requests: GitHub Actions runs frontend/backend tests, Python formatting/static checks, and terraform fmt/validate.
- Push to main: Builds the pinned execution-runner Docker image and pushes it to Amazon ECR; builds the React frontend artifact. This does not automatically apply infrastructure changes.
- Manual workflow_dispatch: Assumes a scoped AWS deployment role using GitHub Actions OIDC, applies reviewed Terraform changes, and publishes the frontend to S3 (with CloudFront invalidation if needed). No long-lived AWS keys are stored in GitHub secrets.

# Security

- Authentication: Cognito handles invite-only user registration and JWTs; API Gateway/Lambda verifies tokens.
- Authorization: Lambda derives user identity from the verified token, not client-supplied owner IDs. Catalog problems are shared among authenticated learners; workspace, job, and submission records are private and checked before read/write.
- IAM: The API Lambda can access only its table, designated S3 buckets, and execution queue. The dispatcher can call ecs:RunTask for the designated task definition and pass only its execution role. The finalizer can read designated result objects and update job records. The Fargate task execution role can pull from ECR and write CloudWatch Logs; no application task role is granted to user-code execution tasks.
- Code execution: Each run uses an ephemeral Fargate task, a restricted network configuration, no general internet access, non-root Python execution, sanitized child-process environment, CPU/memory/time limits, and short-lived S3 URLs handled by the trusted runner. This is a restricted beta sandbox, not a production-grade guarantee against hostile code. Private-network ECR/Logs endpoints and an S3 gateway endpoint may be needed, with their costs tracked against credits.
- Capacity controls: A bounded global queue rejects new work when full; runner capacity is limited globally. The existing local execution flow allows one active execution per user. AWS workers must guard job transitions against SQS redelivery; stuck jobs require cleanup.





# Observability

Lambda and ECS write structured logs to CloudWatch Logs with jobId, user ID, operation, duration, and error category, excluding code contents and secrets. The /health endpoint checks API availability. Developers can inspect DynamoDB job states, SQS backlog, ECS task status, and correlated logs to diagnose failures. No custom CloudWatch dashboard or alarms are planned for the MVP. AWS budget notifications help watch credit usage.

# Demo Plan

- Sign in and choose a team-authored problem from the catalog (Goal 1).
- Edit two Python files in the browser and show saved work (Goal 2).
- Run visible tests, inspect a failing assertion, fix the code, and rerun (Goal 3).
- Submit the solution, poll the job, and show the hidden-test verdict and saved submission history (Goal 4).
- Show the deployed AWS resources and the GitHub Actions ECR build/deploy workflow briefly (Goal 5).



# Risks and Open Questions

- Sandbox safety: Fargate isolates tasks, but safely separating runner credentials, hidden tests, and untrusted Python within a task is difficult. We will restrict access and clearly document remaining risks.
- Problem quality: Package checks catch broken starters and references. The team still reviews instructions and test coverage.
- Latency: Starting a new Fargate task can make Run Tests noticeably slower than local execution. The demo will use a prepared problem.
- Costs/networking: Fargate and private VPC endpoints can consume promotional credits; we'll cap concurrency, avoid NAT Gateways, and monitor spending. The project depends on credits covering these resources.
- Schedule: Four weeks is tight. First milestone is a vertical slice that runs a prebuilt Python test through Fargate; workspace persistence integrates after that.
- Open review question: Is the restricted, invite-only execution model acceptable for the course's security expectations?

# Alternatives Considered



- Lambda for user-code execution: Rejected in favor of dedicated Fargate tasks for greater control over the execution environment and per-run isolation.
- Always-running ECS backend: Rejected because API traffic will be low and bursty; API Gateway + Lambda avoids idle compute cost.
- RDS instead of DynamoDB: Rejected because our main access patterns are predictable key-based lookups and the project does not require relational joins.
- Step Functions for execution orchestration: Rejected to limit scope; SQS, Lambda, and EventBridge cover job dispatch and completion for the MVP.

# AI Usage

*Per the syllabus: if AI tools contributed significantly to this proposal or your design, say how. "None" is a valid answer.*

TBD
