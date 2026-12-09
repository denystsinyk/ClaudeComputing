"""Bounded authenticated API and execution load tests using only the standard library."""

from __future__ import annotations

import argparse
import base64
import getpass
import http.client
import json
import math
import os
import re
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward a bearer token to a redirect target.
        return None


@dataclass(frozen=True)
class Response:
    status: int
    payload: dict


def distribution(values: list[float]) -> dict:
    """Nearest-rank percentiles; retain small-sample limitations in the report."""
    ordered = sorted(values)
    if not ordered:
        return {}
    return {
        "count": len(ordered),
        "p50_ms": round(ordered[math.ceil(len(ordered) * 0.50) - 1], 2),
        "p95_ms": round(ordered[math.ceil(len(ordered) * 0.95) - 1], 2),
        "max_ms": round(ordered[-1], 2),
    }


class Client:
    def __init__(self, base_url: str, timeout: float) -> None:
        parsed = urlsplit(base_url)
        if (
            not parsed.hostname or parsed.username or parsed.password or parsed.query
            or parsed.fragment
            or (parsed.scheme != "https" and not (
                parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}
            ))
        ):
            raise ValueError("Use an HTTPS API base URL, or HTTP on loopback for local testing.")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.samples: list[dict] = []
        self._lock = threading.Lock()

    def request(self, token: str, method: str, path: str, label: str, body=None) -> Response:
        request = Request(
            self.base_url + path,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            method=method,
        )
        started = time.monotonic()
        status, payload, error = 0, {}, ""
        try:
            try:
                response = build_opener(NoRedirect()).open(request, timeout=self.timeout)
            except HTTPError as exc:
                response = exc
            with response:
                status = response.code
                raw = response.read(1_000_001)
            if len(raw) > 1_000_000:
                error = "response_too_large"
            else:
                payload = json.loads(raw)
                if not isinstance(payload, dict):
                    payload, error = {}, "invalid_response"
        except (ValueError, UnicodeError):
            error = "invalid_json"
        except (OSError, URLError, http.client.HTTPException):
            error = "transport_error"
        if not error and not 200 <= status < 300:
            error_value = payload.get("error")
            code = error_value.get("code") if isinstance(error_value, dict) else None
            error = code if isinstance(code, str) and re.fullmatch(r"[a-z_]{1,80}", code) else "http_error"
        elapsed = (time.monotonic() - started) * 1000
        with self._lock:
            self.samples.append({
                "endpoint": label, "status": status, "duration_ms": elapsed,
                "ok": 200 <= status < 300 and not error, "error": error,
            })
        return Response(status if not error or status >= 300 else 0, payload)


def read_worker(client, token: str, problem_path: str, deadline: float, pause: float) -> None:
    endpoints = [
        ("/problems", "catalog"), (problem_path, "problem"),
        (problem_path + "/workspace", "workspace"),
        (problem_path + "/submissions", "history"),
    ]
    index = 0
    while time.monotonic() < deadline:
        path, label = endpoints[index % len(endpoints)]
        client.request(token, "GET", path, label)
        index += 1
        time.sleep(min(pause, max(0, deadline - time.monotonic())))


def execution_worker(client, token: str, problem_path: str, files: dict,
                     mode: str, job_timeout: float, poll_interval: float) -> dict:
    started = time.monotonic()
    accepted = client.request(token, "POST", problem_path + "/" + mode, mode, {"files": files})
    if accepted.status != 202:
        error = accepted.payload.get("error")
        code = error.get("code") if isinstance(error, dict) else None
        outcome = "rejected" if accepted.status == 409 and code in {
            "active_job_exists", "execution_queue_full"
        } else "request_failed"
        # A transport/server failure may have occurred after the job was created.
        return {"outcome": outcome, "unresolved": accepted.status == 0 or accepted.status >= 500}
    job_id = accepted.payload.get("jobId")
    if not isinstance(job_id, str) or not job_id:
        return {"outcome": "invalid_acceptance", "unresolved": True}
    deadline = started + job_timeout
    while time.monotonic() < deadline:
        polled = client.request(token, "GET", "/jobs/" + quote(job_id, safe=""), "job_poll")
        if polled.status != 200:
            return {"outcome": "poll_failed", "unresolved": True}
        state = polled.payload.get("status")
        if state in {"COMPLETED", "FAILED"}:
            result = polled.payload.get("result") or {}
            if not isinstance(result, dict):
                return {"outcome": "invalid_job_result", "unresolved": False}
            summary = result.get("summary") or {}
            if not isinstance(summary, dict) or (
                state == "COMPLETED" and result.get("verdict") not in {"PASS", "FAIL"}
            ):
                return {"outcome": "invalid_job_result", "unresolved": False}
            return {
                "outcome": state.lower(), "unresolved": False,
                "duration_ms": (time.monotonic() - started) * 1000,
                "verdict": result.get("verdict"),
                "runner_duration_ms": summary.get("duration_ms"),
            }
        if state not in {"QUEUED", "RUNNING"}:
            return {"outcome": "invalid_job_state", "unresolved": True}
        time.sleep(min(poll_interval, max(0, deadline - time.monotonic())))
    return {"outcome": "timed_out", "unresolved": True}


def summarize(users: int, seconds: float, samples: list[dict], jobs: list[dict]) -> dict:
    endpoints = {}
    for label in sorted({sample["endpoint"] for sample in samples}):
        group = [sample for sample in samples if sample["endpoint"] == label]
        endpoints[label] = {
            "requests": len(group),
            "failures": sum(not sample["ok"] for sample in group),
            "statuses": dict(Counter(str(sample["status"]) for sample in group)),
            "errors": dict(Counter(sample["error"] for sample in group if sample["error"])),
            "latency": distribution([sample["duration_ms"] for sample in group]),
            "successful_latency": distribution([
                sample["duration_ms"] for sample in group if sample["ok"]
            ]),
        }
    failures = sum(not sample["ok"] for sample in samples)
    return {
        "users": users, "elapsed_seconds": round(seconds, 2), "requests": len(samples),
        "requests_per_second": round(len(samples) / seconds, 2) if seconds else 0,
        "http_failures": failures,
        "http_failure_percent": round(100 * failures / len(samples), 2) if samples else 0,
        "endpoints": endpoints,
        "job_outcomes": dict(Counter(job["outcome"] for job in jobs)),
        "verdicts": dict(Counter(job["verdict"] for job in jobs if job.get("verdict"))),
        "completed_job_latency": distribution([
            job["duration_ms"] for job in jobs if job["outcome"] == "completed"
        ]),
        "runner_latency": distribution([
            job["runner_duration_ms"] for job in jobs
            if isinstance(job.get("runner_duration_ms"), (int, float))
        ]),
        "unresolved_jobs": sum(bool(job["unresolved"]) for job in jobs),
    }


def distinct_identities(tokens: list[str]) -> bool:
    """Decode only to avoid duplicate load identities; the API verifies JWTs."""
    identities = []
    for token in tokens:
        try:
            segment = token.split(".")[1]
            claims = json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))
            issuer, subject = claims["iss"], claims["sub"]
            if not isinstance(issuer, str) or not isinstance(subject, str):
                return False
            identities.append((issuer, subject))
        except (ValueError, KeyError, IndexError, TypeError):
            return False
    return len(set(identities)) == len(tokens)


def write_report(report: dict, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
    lines = [
        "# SudoSolver load test", "", f"UTC start: {report['started_at']}", "",
        f"Target: {report['base_url']}", "",
        f"Scenario: {report['scenario']}; problem: {report['problem']}; mode: {report['mode']}", "",
        f"HTTP timeout: {report['request_timeout']}s; read stage: {report['duration']}s; "
        f"think time: {report['think_time']}s; job deadline: {report['job_timeout']}s; "
        f"poll interval: {report['poll_interval']}s", "",
        "| Users | Requests | Requests/s | HTTP failures | Job outcomes | Completed job p95 (ms) |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for stage in report["stages"]:
        lines.append(
            f"| {stage['users']} | {stage['requests']} | {stage['requests_per_second']} | "
            f"{stage['http_failures']} ({stage['http_failure_percent']}%) | "
            f"{json.dumps(stage['job_outcomes'])} | "
            f"{stage['completed_job_latency'].get('p95_ms', '—')} |"
        )
    for stage in report["stages"]:
        lines.extend([
            "", f"## {stage['users']} concurrent users", "",
            "| Endpoint | Requests | Failures | Success p50 (ms) | Success p95 (ms) | HTTP statuses | Errors |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ])
        for label, data in stage["endpoints"].items():
            latency = data["successful_latency"]
            lines.append(
                f"| {label} | {data['requests']} | {data['failures']} | "
                f"{latency.get('p50_ms', '—')} | {latency.get('p95_ms', '—')} | "
                f"{json.dumps(data['statuses'])} | {json.dumps(data['errors'])} |"
            )
        lines.extend(["", f"Unresolved jobs: {stage['unresolved_jobs']}. "
                      f"Verdicts: {json.dumps(stage['verdicts'])}."])
    lines.extend([
        "", "## Interpretation", "",
        "API latency includes client/network time. Execution latency includes queueing, Fargate "
        "startup, test execution, finalization, and polling delay. Runner-only timing is in JSON.",
        "", "Completed FAIL verdicts are expected for starter code; FAILED jobs indicate an "
        "execution-system failure. HTTP 409 capacity/user conflicts are reported as rejections "
        "and HTTP failures, never counted as successful jobs.",
        "", "This is a closed-loop test: slower responses reduce the offered request rate. "
        "Read workers can share one account; execution workers require distinct accounts. "
        "Each execution stage sends exactly one job per user, not sustained execution traffic.",
        "", "Percentiles use nearest rank; small execution samples do not establish a reliable "
        "tail-latency estimate. No pass threshold is imposed by this script.",
        "", "Preflight requests are excluded. No credentials, source files, test output, "
        "or raw response bodies are saved. This report does not measure browser rendering, "
        "CloudFront asset delivery, sign-in throughput, or autosave writes.",
    ])
    (destination / "report.md").write_text("\n".join(lines) + "\n")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True, help="API Gateway URL, not the frontend URL")
    parser.add_argument("--scenario", choices=["reads", "execution"], default="reads")
    parser.add_argument("--users", type=int, nargs="+", default=[1, 5, 10])
    parser.add_argument("--duration", type=float, default=30, help="Seconds per read stage")
    parser.add_argument("--think-time", type=float, default=0.5, help="Pause after each read")
    parser.add_argument("--request-timeout", type=float, default=15)
    parser.add_argument("--job-timeout", type=float, default=240)
    parser.add_argument("--poll-interval", type=float, default=2)
    parser.add_argument("--problem", default="task-store")
    parser.add_argument("--mode", choices=["run", "submit"], default="run")
    parser.add_argument("--tokens-file", type=Path, help="Private JSON array of access tokens")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if any(value <= 0 or not math.isfinite(value) for value in (
        args.duration, args.think_time, args.request_timeout, args.job_timeout, args.poll_interval
    )) or any(value < 1 or value > 100 for value in args.users):
        parser.error("Times must be finite and positive; each user count must be between 1 and 100.")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", args.problem):
        parser.error("Invalid problem ID.")
    try:
        client = Client(args.base_url, args.request_timeout)
        tokens = json.loads(args.tokens_file.read_text()) if args.tokens_file else [
            os.environ.get("SUDOSOLVER_LOAD_TOKEN") or getpass.getpass("Cognito access token: ")
        ]
        if not isinstance(tokens, list) or not tokens or any(
            not isinstance(token, str) or not token.strip() or re.search(r"\s", token)
            for token in tokens
        ):
            raise ValueError("Supply a nonempty JSON array of access tokens without whitespace.")
        if args.scenario == "execution" and (
            max(args.users) > len(tokens) or not distinct_identities(tokens)
        ):
            raise ValueError("Execution needs one distinct Cognito user/access token per worker.")
    except (ValueError, OSError) as exc:
        # Do not print parser/JSON exceptions containing token-file contents.
        parser.error("Invalid base URL or tokens. Execution needs distinct Cognito accounts. "
                     f"Check --help. ({type(exc).__name__})")
    problem_path = "/problems/" + args.problem
    files = None
    for token in tokens:
        detail = client.request(token, "GET", problem_path, "preflight")
        if detail.status != 200 or not isinstance(detail.payload.get("files"), dict):
            print(f"Preflight failed (HTTP {detail.status}). Check the URL, token, and catalog.")
            return 1
        files = detail.payload["files"]
    client.samples.clear()
    now = datetime.now(timezone.utc)
    destination = args.output or Path("backend/.local/load-tests") / now.strftime("%Y%m%dT%H%M%S%fZ")
    report = {
        "started_at": now.isoformat(), "base_url": client.base_url,
        "scenario": args.scenario, "problem": args.problem, "mode": args.mode,
        "duration": args.duration, "think_time": args.think_time,
        "request_timeout": args.request_timeout, "job_timeout": args.job_timeout,
        "poll_interval": args.poll_interval, "planned_users": args.users, "stages": [],
    }
    failed = False
    for users in args.users:
        print(f"Starting {args.scenario} stage: {users} concurrent users", flush=True)
        started = time.monotonic()
        sample_start = len(client.samples)
        with ThreadPoolExecutor(max_workers=users) as pool:
            if args.scenario == "reads":
                futures = [pool.submit(read_worker, client, tokens[index % len(tokens)],
                                       problem_path, started + args.duration, args.think_time)
                           for index in range(users)]
                for future in futures:
                    future.result()
                jobs = []
            else:
                futures = [pool.submit(execution_worker, client, tokens[index], problem_path,
                                       files, args.mode, args.job_timeout, args.poll_interval)
                           for index in range(users)]
                jobs = [future.result() for future in futures]
        stage = summarize(users, time.monotonic() - started, client.samples[sample_start:], jobs)
        report["stages"].append(stage)
        write_report(report, destination)
        print(f"{stage['requests']} requests, {stage['requests_per_second']} req/s, "
              f"{stage['http_failures']} HTTP failures; jobs: {stage['job_outcomes']}", flush=True)
        failed |= bool(stage["http_failures"] or any(job["outcome"] != "completed" for job in jobs))
        if stage["unresolved_jobs"]:
            print("Stopped further stages: jobs may still be running. Check AWS before rerunning.")
            break
    print(f"Report: {destination / 'report.md'}")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
