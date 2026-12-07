"""Load and validate prebuilt Python problem packages."""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


PROBLEM_ID = re.compile(r"[a-z][a-z0-9-]{0,63}\Z")
PYTHON_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
MAX_SOURCE_BYTES = 64_000
MAX_INSTRUCTIONS_BYTES = 32_000
MAX_MANIFEST_BYTES = 64_000
MAX_FILE_GROUP_SIZE = 20


class PackageError(Exception):
    pass


@dataclass(frozen=True)
class ProblemPackage:
    id: str
    title: str
    difficulty: str
    estimated_minutes: int
    instructions: str
    starter_files: dict[str, str]
    visible_tests: dict[str, bytes]
    hidden_tests: dict[str, bytes]
    reference_files: dict[str, str]

    def catalog_entry(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "difficulty": self.difficulty,
            "estimatedMinutes": self.estimated_minutes,
            "language": "python",
        }

    def public_detail(self) -> dict:
        return {
            **self.catalog_entry(),
            "instructions": self.instructions,
            "files": self.starter_files.copy(),
            "visibleTests": {
                path.removeprefix("tests/"): content.decode("utf-8")
                for path, content in self.visible_tests.items()
            },
        }


class ProblemCatalog(Protocol):
    def list(self) -> list[ProblemPackage]: ...
    def get(self, problem_id: str) -> ProblemPackage | None: ...


def _file_path(raw: object, prefix: str, suffix: str) -> str:
    if not isinstance(raw, str):
        raise PackageError("invalid package path")
    parts = raw.split("/")
    if len(parts) < 2 or len(parts) > 7 or parts[0] != prefix:
        raise PackageError("invalid package path")
    if any(not PYTHON_NAME.fullmatch(part) for part in parts[1:-1]):
        raise PackageError("invalid package path")
    if not parts[-1].endswith(suffix):
        raise PackageError("invalid package path")
    if not PYTHON_NAME.fullmatch(parts[-1][: -len(suffix)]):
        raise PackageError("invalid package path")
    return raw


def _paths(manifest: dict, key: str) -> list[str]:
    value = manifest.get(key)
    if not isinstance(value, list) or not value or len(value) > MAX_FILE_GROUP_SIZE:
        raise PackageError(f"invalid {key}")
    if any(not isinstance(path, str) for path in value) or len(set(value)) != len(value):
        raise PackageError(f"invalid {key}")
    return value


def decode_package_text(data: bytes, limit: int) -> str:
    if len(data) > limit:
        raise PackageError("package file too large")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PackageError("package file is not UTF-8") from exc


def parse_problem(problem_id: str, read_text: Callable[[str, int], str]) -> ProblemPackage:
    if not PROBLEM_ID.fullmatch(problem_id):
        raise PackageError("unknown problem")
    try:
        manifest = json.loads(read_text("manifest.json", MAX_MANIFEST_BYTES))
    except (PackageError, json.JSONDecodeError) as exc:
        raise PackageError("invalid manifest") from exc
    if not isinstance(manifest, dict) or manifest.get("schema_version") != 1:
        raise PackageError("unsupported package schema")
    if manifest.get("id") != problem_id or manifest.get("language") != "python":
        raise PackageError("invalid package identity")
    title = manifest.get("title")
    difficulty = manifest.get("difficulty")
    minutes = manifest.get("estimated_minutes")
    if not isinstance(title, str) or not title.strip() or len(title) > 120:
        raise PackageError("invalid package title")
    if difficulty not in {"easy", "medium", "hard"}:
        raise PackageError("invalid package difficulty")
    if type(minutes) is not int or not 1 <= minutes <= 240:
        raise PackageError("invalid estimated duration")

    instructions_name = manifest.get("instructions")
    if instructions_name != "instructions.md":
        raise PackageError("invalid instructions path")
    instructions = read_text(instructions_name, MAX_INSTRUCTIONS_BYTES)

    starter_paths = _paths(manifest, "starter_files")
    visible_paths = _paths(manifest, "visible_tests")
    hidden_paths = _paths(manifest, "hidden_tests")
    starter_files: dict[str, str] = {}
    visible_tests: dict[str, bytes] = {}
    hidden_tests: dict[str, bytes] = {}
    for raw in starter_paths:
        path = _file_path(raw, "starter", ".py")
        workspace_name = raw.removeprefix("starter/")
        starter_files[workspace_name] = read_text(path, MAX_SOURCE_BYTES)
    for raw in visible_paths:
        path = _file_path(raw, "tests", ".py")
        visible_tests[raw] = read_text(path, MAX_SOURCE_BYTES).encode("utf-8")
    for raw in hidden_paths:
        path = _file_path(raw, "tests", ".py")
        hidden_tests[raw] = read_text(path, MAX_SOURCE_BYTES).encode("utf-8")
    if set(visible_paths) & set(hidden_paths):
        raise PackageError("visible and hidden tests overlap")

    references = manifest.get("reference_files")
    if not isinstance(references, dict) or not set(references).issubset(starter_paths):
        raise PackageError("invalid reference files")
    reference_files = {
        starter_path.removeprefix("starter/"): read_text(
            _file_path(raw, "reference", ".py"), MAX_SOURCE_BYTES
        )
        for starter_path, raw in references.items()
    }

    return ProblemPackage(
        id=problem_id,
        title=title,
        difficulty=difficulty,
        estimated_minutes=minutes,
        instructions=instructions,
        starter_files=starter_files,
        visible_tests=visible_tests,
        hidden_tests=hidden_tests,
        reference_files=reference_files,
    )


def load_problem(examples_root: Path, problem_id: str) -> ProblemPackage:
    if not PROBLEM_ID.fullmatch(problem_id):
        raise PackageError("unknown problem")
    root = examples_root / problem_id
    if not root.is_dir() or root.is_symlink():
        raise PackageError("unknown problem")

    def read_text(name: str, limit: int) -> str:
        path = root / name
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
            raise PackageError("missing or unsafe package file")
        try:
            with path.open("rb") as source:
                return decode_package_text(source.read(limit + 1), limit)
        except OSError as exc:
            raise PackageError("unreadable package file") from exc

    return parse_problem(problem_id, read_text)


def list_problems(examples_root: Path) -> list[ProblemPackage]:
    return [
        load_problem(examples_root, path.name)
        for path in sorted(examples_root.iterdir())
        if path.is_dir() and not path.name.startswith(".")
    ]


class FileProblemCatalog:
    def __init__(self, root: Path) -> None:
        self._root = root

    def list(self) -> list[ProblemPackage]:
        return list_problems(self._root)

    def get(self, problem_id: str) -> ProblemPackage | None:
        if not PROBLEM_ID.fullmatch(problem_id) or not (self._root / problem_id).is_dir():
            return None
        return load_problem(self._root, problem_id)
