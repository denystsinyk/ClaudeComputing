"""Validate provider data before writing any generated artifact."""

import re
from dataclasses import dataclass

from backend.problem_packages import MAX_INSTRUCTIONS_BYTES, MAX_SOURCE_BYTES, PackageError


NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\.py\Z")


@dataclass(frozen=True)
class GeneratedPackage:
    title: str
    instructions: str
    starter_files: dict[str, str]
    visible_tests: dict[str, str]
    hidden_tests: dict[str, str]
    reference_files: dict[str, str]

    @classmethod
    def parse(cls, data: dict) -> "GeneratedPackage":
        if not isinstance(data, dict) or set(data) != {
            "title", "instructions", "starter_files", "visible_tests", "hidden_tests", "reference_files"
        }:
            raise PackageError("invalid package fields")
        title, instructions = data["title"], data["instructions"]
        if (not isinstance(title, str) or not title.strip() or len(title) > 120
            or not isinstance(instructions, str) or not instructions.strip()
            or len(instructions.encode("utf-8")) > MAX_INSTRUCTIONS_BYTES):
            raise PackageError("invalid instructions or title")
        groups = [data[name] for name in ("starter_files", "visible_tests", "hidden_tests", "reference_files")]
        for group in groups:
            if not isinstance(group, dict) or not 1 <= len(group) <= 20:
                raise PackageError("invalid files")
            for name, source in group.items():
                if (not isinstance(name, str) or not NAME.fullmatch(name)
                    or not isinstance(source, str) or "\0" in source
                    or len(source.encode("utf-8")) > MAX_SOURCE_BYTES):
                    raise PackageError("invalid file")
        starter, visible, hidden, reference = groups
        if (len(starter) > 5 or set(starter) != set(reference)
            or set(visible) & set(hidden)
            or not all(name.startswith("test_") for name in (*visible, *hidden))):
            raise PackageError("invalid package file layout")
        lines = sum(sum(bool(line.strip()) for line in source.splitlines()) for source in reference.values())
        if not 100 <= lines <= 300:
            raise PackageError("invalid reference size")
        return cls(title, instructions, starter, visible, hidden, reference)
