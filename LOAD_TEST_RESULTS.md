# SudoSolver Load Test Results

Generated with `python -m backend.load_test` (see [docs/load-test.md](docs/load-test.md)).
All numbers below come from the generated reports; none are estimates.

## Test environment

| Item | Value |
| --- | --- |
| Test date (UTC) | 2026-12-09, 03:03–03:10 |
| Deployed commit | `720bdfd` (repo HEAD at test time) |
| Runner task definition | `sudosolver-dev-runner:5` |
| Region | us-east-1 |
| Target | API Gateway HTTP API `https://xy9q2oli2b.execute-api.us-east-1.amazonaws.com` (`$default` stage) |
| API Gateway stage throttle | rate 10 req/s, burst 20 (Terraform defaults, confirmed on the deployed stage) |
| Runner limit | `max_active_executions = 4` |
| Load driver location | Developer laptop (Windows 11, Python 3.12.3) over the public internet |
| Accounts | 4 distinct invited Cognito test accounts |

Raw reports (Git-ignored, not committed):
- Reads: `backend/.local/load-tests/20261209T030305691441Z/{report.md,summary.json}`
- Execution: `backend/.local/load-tests/20261209T030719851161Z/{report.md,summary.json}`

## 1. Authenticated read traffic

Command:

```sh
python -m backend.load_test --base-url <API_URL> --scenario reads \
  --users 1 5 10 20 --duration 60 --think-time 0.5 \
  --tokens-file backend/.local/load-tests/tokens.json
```

Each virtual user cycles through catalog, problem detail, workspace, and submission history
with a 0.5 s pause after each request (closed loop). Each stage lasted 60 s.

| Concurrent users | Requests | Offered req/s | Successful (200) | Successful req/s | HTTP failures | Failure breakdown |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 68 | 1.13 | 68 | 1.13 | 0 (0.0%) | — |
| 5 | 359 | 5.98 | 359 | 5.98 | 0 (0.0%) | — |
| 10 | 788 | 13.09 | 624 | 10.36 | 164 (20.8%) | 164 × 429 |
| 20 | 1481 | 24.64 | 601 | 10.00 | 880 (59.4%) | 876 × 429, 4 × 503 |

Successful-request latency per endpoint (ms, p50 / p95):

| Users | catalog | problem | workspace | history |
| --- | --- | --- | --- | --- |
| 1 | 484 / 578 | 328 / 625 | 328 / 563 | 344 / 515 |
| 5 | 359 / 641 | 265 / 500 | 266 / 484 | 250 / 422 |
| 10 | 328 / 500 | 203 / 343 | 234 / 391 | 219 / 360 |
| 20 | 422 / 656 | 281 / 437 | 328 / 532 | 313 / 485 |

### Interpretation

- **Up to 5 concurrent clients (about 6 req/s): no errors**, and p95 latency stays under 650 ms on every endpoint.
- **At 10 and 20 clients the API Gateway stage throttle kicks in.** Nearly all failures are
  `429 Too Many Requests`. Successful throughput levels off at **about 10 req/s**, which matches the
  configured 10 req/s rate limit. This is the intended cost and abuse guard, not a backend fault.
- **Latency of the successful requests does not degrade under load.** At 20 clients the p95 is still
  437–656 ms. The Lambda and DynamoDB backend was not the bottleneck; the throttle was.
- **4 × `503` at 20 clients** (0.27% of requests in that stage) were the only non-throttle errors.
  They are likely transient Lambda concurrency or cold-start errors, worth a look in CloudWatch for
  03:06–03:07 UTC.
- Latency includes the round-trip from the laptop to us-east-1.

## 2. Concurrent execution burst

Command:

```sh
python -m backend.load_test --base-url <API_URL> --scenario execution \
  --users 1 2 4 --tokens-file backend/.local/load-tests/tokens.json
```

This sent 7 `run` jobs in total (1, then 2 at once, then 4 at once) using the public `task-store`
starter files, from four distinct accounts. It polled every 2 s with a 240 s deadline per job.

| Concurrent users | Jobs | Completed | Rejected | FAILED (system) | Verdicts | Job latency p50 / max (s) | Runner-only test time p50 / max (ms) | Submit (POST) p50 / max (ms) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 1 | 1 | 0 | 0 | FAIL × 1 | 52.9 / 52.9 | 684 / 684 | 609 / 609 |
| 2 | 2 | 2 | 0 | 0 | FAIL × 2 | 47.8 / 50.0 | 662 / 866 | 547 / 578 |
| 4 | 4 | 4 | 0 | 0 | FAIL × 4 | 49.2 / 58.0 | 816 / 983 | 516 / 688 |

Job-poll requests: 164 in total, 0 failures, p95 at or below 391 ms.

### Interpretation

- **7/7 jobs completed with no execution-system failures, no `409` rejections, and no HTTP errors.**
  Every verdict was `FAIL`, which is expected: the starter code intentionally fails some tests.
- **End-to-end job time is about 48–58 s, and almost all of it is Fargate task startup.** The tests
  themselves take under 1 s in the runner. Image pull and task provisioning dominate.
- **The 4-user burst ran within the 4-runner cap.** Job latency was about the same as for a single
  job (max 58 s vs 53 s), so all four ran in parallel with no extra queueing. Sending more than four
  jobs at once would queue them in SQS, and the extra jobs would wait for a free runner.
- Seven jobs is a small sample. These numbers describe this burst and do not establish sustained
  execution throughput or a reliable tail latency.

## Summary statement

> At 20 concurrent read clients, the API received 24.64 requests/s, but only about 10 requests/s
> succeeded. That cap is set by the API Gateway stage throttle: 59.4% of requests were throttled
> with HTTP 429, and 0.27% returned 503. The catalog p95 latency for successful requests was 656 ms.
> With 5 clients there were no errors at all. At four concurrent execution users, 4/4 jobs
> completed, with a maximum completion time of 58.0 seconds. The starter's FAIL verdicts were
> expected, and there were 0 execution-system failures.

## Scope and follow-ups

- **Not measured:** browser rendering, CloudFront asset delivery, Cognito sign-in throughput, and
  autosave writes. The read test did not write workspaces.
- **Throttle:** if more than about 10 req/s of real traffic is expected, raise
  `api_throttling_rate_limit` / `api_throttling_burst_limit` in Terraform. Keep in mind that the
  throttle applies to the whole stage, not per user.
- **Job latency:** if about 50 s per job is too slow, the cost is in Fargate cold start. A smaller
  runner image, or keeping warm capacity, would help. Test execution itself is negligible.
- **Untested:** the queueing path (more than 4 simultaneous jobs) was not exercised. That would
  need 5 or more distinct accounts (`--users 6`).
