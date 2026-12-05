from inbox import Inbox


def test_existing_status_filter_and_priority_order() -> None:
    inbox = Inbox()
    later = inbox.open_ticket("b", "Invoice link", priority=2)
    first = inbox.open_ticket("a", "Address change", priority=2)
    inbox.open_ticket("c", "Refund approved", priority=3)
    closed = inbox.close_ticket("c")

    assert inbox.list_tickets() == [closed, first, later]
    assert inbox.list_tickets(status="open") == [first, later]


def test_returns_only_open_tickets_with_all_requested_tags() -> None:
    inbox = Inbox()
    inbox.open_ticket("closed", "Refund approved", tags=["billing", "refund"])
    inbox.close_ticket("closed")
    inbox.open_ticket("partial", "Invoice request", tags=["billing"])
    match = inbox.open_ticket(
        "match", "Duplicate charge", tags=["billing", "refund", "priority"]
    )

    assert inbox.list_tickets(status="open", required_tags=["billing", "refund"]) == [
        match
    ]
