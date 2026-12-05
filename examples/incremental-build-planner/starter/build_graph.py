from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class BuildRecord:
    revision: str
    dependencies: tuple[str, ...] = ()


class BuildGraph:
    def __init__(self) -> None:
        self._records: dict[str, BuildRecord] = {}

    def register(
        self, name: str, *, revision: str, dependencies: Iterable[str] = ()
    ) -> None:
        """Register or replace a target. Dependencies may be registered later."""
        self._records[name] = BuildRecord(revision, tuple(dict.fromkeys(dependencies)))

    def get(self, name: str) -> BuildRecord:
        return self._records[name]

    def reachable(self, targets: Iterable[str]) -> dict[str, BuildRecord]:
        records: dict[str, BuildRecord] = {}
        pending = list(targets)
        while pending:
            name = pending.pop()
            if name not in records:
                record = self.get(name)
                records[name] = record
                pending.extend(record.dependencies)
        return records
