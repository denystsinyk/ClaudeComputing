# Problem package v1

Each team-authored problem lives in `examples/<id>/`. Start from `examples/task-store/` and set the manifest `id` to match the new directory name. The API discovers packages from this directory; adding a problem does not require an API or UI change. The `manifest.json` at the package root has a `schema_version` so later package changes can be handled explicitly.

| Manifest field | Meaning |
| --- | --- |
| `id`, `title`, `language`, `difficulty`, `estimated_minutes` | Catalog metadata. |
| `instructions` | Markdown shown to the solver. |
| `starter_files` | Editable files sent to the browser; paths are relative to the package root. Their `starter/` prefix is removed in the solver workspace. |
| `visible_tests` | Pytest files the solver can see and run. |
| `hidden_tests` | Private pytest files used only for submission. |
| `reference_files` | Private mapping from a starter path to its known-good replacement. Files without replacements are copied from the starter when checking the reference. |

The manifest is **server-side metadata**. The API constructs a client response from the instructions, starter files, and visible tests; it never returns the manifest verbatim, hidden tests, or reference files. `backend/problem_packages.py` validates package paths, file types, and sizes before loading a package.

## Verify a package

Run `make validate-problem PROBLEM=task-store` from the repo root with Docker running, replacing `task-store` with the new problem ID. The check runs starter and reference sources separately against both visible and hidden tests. The starter must fail at least one test without test errors; the reference must pass every test. The command exits nonzero for a broken package or an unavailable runner. Private reference files are used only for validation, never for learner jobs.
