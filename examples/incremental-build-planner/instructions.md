# Plan Incremental Builds

The build tool can already plan a full build for one target, but it rebuilds
everything that target depends on. CI now needs one plan for several requested
targets that reuses artifacts from previous successful builds whenever possible.

Add `BuildPlanner.plan_incremental(targets, *, previous) -> list[str]`.
`targets` is an iterable of target names. `previous` maps target names to
`BuildRecord` values from their last successful build, each recording the target's
source revision and its direct dependencies at the time.

Consider only requested targets and their transitive dependencies in the current
graph. A target in that scope needs rebuilding if any of these are true:

- It has no previous record, or its own source revision differs from that record.
- It gained or lost a direct dependency. Changing dependency order or listing
  the same dependency twice does not count as a change.
- A current direct dependency needs rebuilding, even if the target's own record
  still matches.

Return each rebuild target once, with any of its required rebuilds before it.
Whenever several rebuild targets can run next, select the lexicographically
smallest name. Reusable artifacts are available from the start and do not delay
the targets that depend on them. For example, if `web` depends on `shared` and
`styles`, only `styles` has changed, and all three have previous records,
requesting `web` and `styles` returns `["styles", "web"]`.

Validate the whole current graph in scope, including reusable targets: raise
`KeyError` for an unknown requested target or a missing dependency, and
`ValueError` for a dependency cycle. Ignore unrelated parts of the graph and
older records outside the requested scope. An empty request or a fully
up-to-date valid graph yields `[]`.

A plan must not change the graph or `previous`. Keep the existing full-build
method working. Repositories can have thousands of reachable targets and deep
dependency chains; planning should handle that without relying on the Python
recursion limit or repeatedly scanning the entire graph for each target. Use
only the standard library.
