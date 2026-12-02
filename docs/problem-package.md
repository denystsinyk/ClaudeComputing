# Problem package v1

Each prebuilt problem lives in `examples/<id>/`. Generated problems use the same v1 manifest in a private owner-scoped repository. `examples/task-store/` is the first prebuilt package. The `manifest.json` at the package root has a `schema_version` so later package changes can be handled explicitly.

| Manifest field | Meaning |
| --- | --- |
| `id`, `title`, `language`, `difficulty`, `estimated_minutes` | Catalog metadata. |
| `instructions` | Markdown shown to the solver. |
| `starter_files` | Editable files sent to the browser; paths are relative to the package root. Their `starter/` prefix is removed in the solver workspace. |
| `visible_tests` | Pytest files the solver can see and run. |
| `hidden_tests` | Private pytest files used only for submission. |
| `reference_files` | Private mapping from a starter path to its known-good replacement. This is for fixture checks, not for solver jobs. |

The manifest is **server-side metadata**. The API constructs a client response from the instructions, starter files, and visible tests; it never returns the manifest verbatim, hidden tests, or reference files. `backend/problem_packages.py` validates package paths, file types and sizes for prebuilt and generated packages. `services/generator/package.py` applies stricter generation-specific checks before storage: restricted filenames, up to five editable files, matching reference files, 100–300 nonblank noncomment reference lines, and static import checks for standard-library/local modules and pytest. Static checks are not a security sandbox; untrusted code executes only in the runner.

Generated packages are published atomically under `backend/.local/generated/<owner-hash>/<id>/` in local development, never in the shared `examples/` catalog. The owner is derived from authenticated identity; catalog and all problem routes resolve owner-scoped packages. The generation validator runs starter and reference sources separately in the isolated runner with both visible and hidden tests. Starter code must collect tests, produce a genuine assertion failure without errors, and the reference must pass every test. The private reference files are never included in learner jobs.

To verify the fixture locally, copy the starter files into a temporary workspace, replace `task_store.py` with `reference/task_store.py`, and run both test files with pytest. Run the visible tests against the unmodified starter to check that the exercise is unsolved. This fixture check uses trusted repository code; submitted user code belongs only in the isolated runner.
