from dataclasses import dataclass


@dataclass(frozen=True)
class Ticket:
    id: str
    subject: str
    priority: int
    status: str = "open"
    tags: frozenset[str] = frozenset()
