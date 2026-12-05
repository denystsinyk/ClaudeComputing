# Recover Abandoned Job Claims

Workers claim jobs from an in-memory queue, then either acknowledge completion
or schedule a retry. When a worker disappears, its job stays claimed forever.
Make the job available to another worker after a configurable interval, even if
the original worker later comes back and tries to finish it.

Add an optional keyword argument `lease_seconds` to `JobQueue`. `None` (the
default) preserves the existing behavior; other values must be positive
integers, with zero or negative integers raising `ValueError`.

- A claim made at time `t` expires at `t + lease_seconds`. At that exact time,
  the job is available to claim again. Recovered jobs become available at their
  expiry timestamp, even if nobody checks the queue until later.
- Keep the existing dispatch order: of the jobs available at `now`, claim the
  one with the earliest availability timestamp. Break ties by original enqueue
  order. This applies to fresh, retried, and recovered jobs.
- Only an active, unexpired token may acknowledge or retry a job. Both
  operations return `False` for an expired token, even if no other worker has
  called `claim` yet. A new claim always gets a fresh token and starts a new
  lease. The old token must never affect a newer claim.
- Acknowledged jobs stay complete. Manually retried jobs become available at
  `now + delay`, as before; the previous claim's expiry must not change that.

For example, with a five-second lease, a job claimed at `10` cannot be
acknowledged with that token at `15`. Another worker can claim it at `15`
and acknowledge the new token at `16`.

The caller supplies all times as nonnegative integer seconds, with `now` never
decreasing within one queue. Assume calls are sequential; no timers, threads,
or external packages are needed. Keep the existing public methods working.
