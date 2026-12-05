from collections.abc import Iterable
from dataclasses import replace

from ticket import Ticket
from ticket_query import select_tickets


class Inbox:
    def __init__(self) -> None:
        self._tickets: dict[str, Ticket] = {}

    def open_ticket(
        self,
        ticket_id: str,
        subject: str,
        *,
        priority: int = 0,
        tags: Iterable[str] = (),
    ) -> Ticket:
        if ticket_id in self._tickets:
            raise ValueError(f"ticket already exists: {ticket_id}")
        ticket = Ticket(ticket_id, subject, priority, tags=frozenset(tags))
        self._tickets[ticket_id] = ticket
        return ticket

    def get_ticket(self, ticket_id: str) -> Ticket | None:
        return self._tickets.get(ticket_id)

    def close_ticket(self, ticket_id: str) -> Ticket:
        ticket = replace(self._tickets[ticket_id], status="closed")
        self._tickets[ticket_id] = ticket
        return ticket

    def retag_ticket(self, ticket_id: str, tags: Iterable[str]) -> Ticket:
        ticket = replace(self._tickets[ticket_id], tags=frozenset(tags))
        self._tickets[ticket_id] = ticket
        return ticket

    def list_tickets(
        self, *, status: str | None = None, required_tags: Iterable[str] = ()
    ) -> list[Ticket]:
        return select_tickets(
            self._tickets.values(), status=status, required_tags=required_tags
        )
