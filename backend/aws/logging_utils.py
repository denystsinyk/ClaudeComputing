"""Structured CloudWatch logging helpers excluding code contents and secrets."""

import json
import sys
from typing import TextIO


def log_event(
    service: str,
    operation: str,
    *,
    job_id: str | None = None,
    user_id: str | None = None,
    duration_ms: int | None = None,
    error_category: str | None = None,
    stream: TextIO | None = None,
    **extra: object,
) -> None:
    """Emit a single-line JSON log record matching RFC observability fields."""
    payload: dict[str, object] = {
        "service": service,
        "operation": operation,
    }
    if job_id is not None:
        payload["jobId"] = job_id
    if user_id is not None:
        payload["userId"] = user_id
    if duration_ms is not None:
        payload["duration_ms"] = duration_ms
    if error_category is not None:
        payload["error_category"] = error_category
    for key, value in extra.items():
        if value is not None:
            payload[key] = value
    print(json.dumps(payload, separators=(",", ":")), file=stream or sys.stdout, flush=True)
