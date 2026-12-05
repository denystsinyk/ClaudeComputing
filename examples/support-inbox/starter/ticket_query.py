from collections.abc import Iterable

from ticket import Ticket


def select_tickets(tickets: Iterable[Ticket], *, status: str | None) -> list[Ticket]:
    matching = (ticket for ticket in tickets if status is None or ticket.status == status)
    return sorted(matching, key=lambda ticket: (-ticket.priority, ticket.id))
