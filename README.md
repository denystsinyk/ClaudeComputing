# CS 1660 | Cloud Computing

## Claude Computing

### SudoSolver repository structure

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

Some infrastructure directories still contain `.gitkeep` placeholders. The first
prebuilt exercise is in [`examples/task-store/`](examples/task-store/), with its
package layout described in [`docs/problem-package.md`](docs/problem-package.md).
Run `make help` to see the available development commands.

The [runner guide](services/runner/README.md) shows how to build and execute the
task-store exercise locally in Docker using the same job format planned for AWS.
The [local API guide](backend/README.md) describes the problem catalog, workspace save/load, run, and submit. Add team-authored packages under `examples/<id>/` and check them with `make validate-problem PROBLEM=<id>`.
The [frontend guide](frontend/README.md) describes the local React and Monaco UI.
The [infrastructure guide](infra/README.md) documents Terraform state bootstrapping, AWS deployment, and credit-saving teardown.
