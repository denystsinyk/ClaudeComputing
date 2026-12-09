# Deployed load test

Run the dependency-free test driver from the repository root with Python 3.12+.
It tests the deployed API; it does not provision resources or change infrastructure.
Execution tests do launch real jobs, incur normal AWS costs, and `--mode submit`
creates submission-history records. Read tests do not write workspaces or launch jobs.

## 1. Get the API URL and a test access token

Use your deployed API Gateway URL, not the CloudFront website URL. If your local
Terraform backend is configured, retrieve it with:

```sh
terraform -chdir=infra/environments/dev output -raw api_gateway_url
```

Sign into the deployed app with an invited test account. In browser developer
tools, open Network, refresh the problem catalog, and inspect the `/problems`
request. Copy the access token from the `Authorization: Bearer ...` request
header (without `Bearer `). The script prompts for it without echoing it.
Use a fresh token before testing; an expired token fails preflight. Sign-in
requests are deliberately outside the measured workload.

## 2. Run increasing authenticated read traffic

```sh
python3 -m backend.load_test \
  --base-url https://YOUR_API_ID.execute-api.us-east-1.amazonaws.com \
  --scenario reads --users 1 5 10 20 --duration 60 --think-time 0.5
```

This runs four consecutive 60-second stages. Each virtual user cycles through
catalog, problem details, workspace loading, and submission history, pausing
0.5 seconds after each request. One account is sufficient for reads: these are
concurrent clients sharing an identity, not distinct students. You can supply
multiple tokens with `--tokens-file` to distribute reads across accounts.

These are closed-loop clients: each waits for its response before sending the
next request. Throughput is observed, not a promised fixed arrival rate. Preflight
warms problem loading; the run does not isolate cold-start performance. Check
both error rate and latency when comparing stages.

The default result directory is `backend/.local/load-tests/<UTC timestamp>/`,
which is Git-ignored. It contains `report.md` for presentation and `summary.json`
for exact results. The report includes request counts, achieved requests/second,
HTTP status/error counts, and successful-request p50/p95 latency per endpoint.
Results contain no access tokens, source code, or raw response bodies.

## 3. Run a small concurrent execution burst

Use separate invited test accounts, such as the four team members. The app
permits one active execution per user, so sharing a token would primarily test
`409 active_job_exists`, rather than concurrent execution.

Collect a fresh access token from each account as above. Save a local JSON array
to `backend/.local/load-tests/tokens.json` (create the directory first):

```json
["ACCESS_TOKEN_USER_1", "ACCESS_TOKEN_USER_2", "ACCESS_TOKEN_USER_3", "ACCESS_TOKEN_USER_4"]
```

Keep this file private and out of the submission. The script checks distinct
Cognito identities from token claims; the deployed API verifies the tokens.
Then run:

```sh
python3 -m backend.load_test \
  --base-url https://YOUR_API_ID.execute-api.us-east-1.amazonaws.com \
  --scenario execution --users 1 2 4 \
  --tokens-file backend/.local/load-tests/tokens.json
```

This sends **seven jobs total**: one job, then a two-user burst, then a four-user
burst. Each stage waits for its accepted jobs to finish. The default runner
capacity in Terraform is four; record the actual deployed limit with your results.
For a queueing demonstration, use six distinct accounts and `--users 6` to send
six jobs against a four-runner limit, without changing infrastructure. A small
burst measures completion under concurrency; it does not establish sustained
execution throughput or maximum system capacity.

The driver submits the public starter files for `task-store`, not saved student
work. The starter intentionally fails some tests. A job with `COMPLETED` and
verdict `FAIL` therefore demonstrates successful execution; a job with status
`FAILED` indicates an execution-system failure. It polls every two seconds for
up to 240 seconds by default. Adjust `--job-timeout` if needed; an in-flight HTTP
request can extend the deadline by up to `--request-timeout` seconds.

The report separates HTTP latency from end-to-end job latency. Job latency
includes queueing, Fargate startup, tests, finalization, and polling delay;
runner-only test duration is also saved in JSON. Job p95 from a handful of jobs
is only descriptive: show sample counts and the maximum alongside it.

Repeat with `--mode submit --users 4` if you want four hidden-test submissions
as well. Each run saves a separate report. No POST is automatically retried:
an ambiguous response may already have created a job. If a job times out or
cannot be polled, later stages stop; inspect the jobs in AWS before repeating.
Stopping the driver does not cancel accepted jobs.

All unexpected HTTP errors, job failures, and rejections result in exit code 1;
results are still written. Known `409` capacity/user conflicts are visible as
rejections, not successes. There is no instructor-defined performance threshold
in the supplied assignment, so report observed behavior rather than claiming
an arbitrary latency target is a course requirement.

## 4. What to submit and show

Include the read and execution `report.md` / `summary.json` files in a `load-test/`
folder in the submission ZIP. Add a brief interpretation with the test date,
deployed commit/image version, region, actual runner/queue limits, where the
load driver ran, and whether errors or throttling occurred. Keep credential
files out of the ZIP. These reports are generated results, not example numbers.

For a concise demonstration:

1. Show the load command and concurrent-user stages in the terminal.
2. Show the report's request rate, error counts, and per-endpoint p95 latency.
3. Show the execution report's completed/rejected/failed counts and job latency.
4. During the execution burst, show ECS tasks and SQS backlog in AWS, or use
   CloudWatch history for the same UTC interval. Explain how the runner cap
   affects queueing and startup latency. CloudWatch metrics may lag the live run.

For example, fill in this statement from your actual reports:

> At 20 concurrent read clients, the API processed ___ requests/s, with ___%
> HTTP failures and ___ ms p95 catalog latency. At four concurrent execution
> users, ___/4 jobs completed, with a maximum completion time of ___ seconds.
> The starter's FAIL verdicts were expected; execution-system failures were ___.

This demonstrates the API and asynchronous execution path. It does not measure
browser rendering, CloudFront asset delivery, Cognito sign-in throughput, or
autosave writes; state that scope when presenting the results.
