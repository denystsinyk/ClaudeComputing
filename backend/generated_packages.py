"""Local private package repository; AWS can replace this with S3 + owner metadata."""

import hashlib
import json
import tempfile
from pathlib import Path

from backend.problem_packages import PROBLEM_ID, PackageError, ProblemPackage, load_problem
from services.generator.package import GeneratedPackage


class LocalGeneratedPackages:
    def __init__(self, root: Path):
        self.root = root

    def _owner_root(self, user_id: str) -> Path:
        return self.root / hashlib.sha256(user_id.encode("utf-8")).hexdigest()

    def publish(self, user_id: str, problem_id: str, request, package: GeneratedPackage) -> None:
        if not PROBLEM_ID.fullmatch(problem_id):
            raise ValueError("invalid generated ID")
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.root.chmod(0o700)
        owner_root = self._owner_root(user_id)
        owner_root.mkdir(exist_ok=True, mode=0o700)
        # A temporary sibling ensures an incomplete package never enters the catalog.
        with tempfile.TemporaryDirectory(prefix=".pending-", dir=owner_root) as temporary:
            path = Path(temporary) / problem_id
            path.mkdir(mode=0o700)
            manifest = {
                "schema_version": 1, "id": problem_id, "title": package.title,
                "language": "python", "difficulty": request.difficulty,
                "estimated_minutes": request.duration, "instructions": "instructions.md",
                "starter_files": [f"starter/{name}" for name in package.starter_files],
                "visible_tests": [f"tests/{name}" for name in package.visible_tests],
                "hidden_tests": [f"tests/{name}" for name in package.hidden_tests],
                "reference_files": {f"starter/{name}": f"reference/{name}" for name in package.reference_files},
            }
            (path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            (path / "instructions.md").write_text(package.instructions, encoding="utf-8")
            for group, sources in (("starter", package.starter_files),
                                   ("reference", package.reference_files),
                                   ("tests", {**package.visible_tests, **package.hidden_tests})):
                folder = path / group
                folder.mkdir(mode=0o700)
                for name, source in sources.items():
                    (folder / name).write_text(source, encoding="utf-8")
            load_problem(Path(temporary), problem_id)
            path.rename(owner_root / problem_id)

    def get(self, user_id: str, problem_id: str) -> ProblemPackage | None:
        if not PROBLEM_ID.fullmatch(problem_id):
            return None
        root = self._owner_root(user_id)
        if not (root / problem_id).is_dir():
            return None
        return load_problem(root, problem_id)

    def list_for_user(self, user_id: str) -> list[ProblemPackage]:
        root = self._owner_root(user_id)
        if not root.exists():
            return []
        return [load_problem(root, path.name) for path in sorted(root.iterdir())
                if path.is_dir() and not path.name.startswith(".")]
