from collections.abc import Iterable

from ticket import Ticket


def select_tickets(
    tickets: Iterable[Ticket],
    *,
    status: str | None,
    required_tags: Iterable[str] = (),
) -> list[Ticket]:
    required = frozenset(required_tags)
    matching = (
        ticket
        for ticket in tickets
        if (status is None or ticket.status == status) and required <= ticket.tags
    )
    return sorted(matching, key=lambda ticket: (-ticket.priority, ticket.id))
