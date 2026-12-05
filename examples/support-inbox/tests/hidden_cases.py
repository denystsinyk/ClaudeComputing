import pytest

from inbox import Inbox


def test_retagging_changes_which_tickets_match() -> None:
    inbox = Inbox()
    inbox.open_ticket("a", "Cannot sign in", tags=["account"])
    inbox.open_ticket("b", "Wrong invoice", tags=["billing"])

    inbox.retag_ticket("a", ["billing"])
    inbox.retag_ticket("b", [])

    assert inbox.list_tickets(required_tags=["billing"]) == [inbox.get_ticket("a")]
    assert inbox.list_tickets(required_tags=["account"]) == []


def test_tags_are_case_sensitive_and_duplicate_requirements_do_not_matter() -> None:
    inbox = Inbox()
    invoice = inbox.open_ticket("a", "Wrong invoice", tags=["Billing"])
    inbox.open_ticket("b", "Update card", tags=["billing"])

    assert inbox.list_tickets(required_tags=["Billing", "Billing"]) == [invoice]
    assert inbox.list_tickets(required_tags=[" BILLING "]) == []


def test_matching_preserves_priority_then_ticket_id_with_a_one_shot_iterable() -> None:
    inbox = Inbox()
    second = inbox.open_ticket("b", "Wrong invoice", priority=2, tags=["billing"])
    first = inbox.open_ticket("a", "Retry payment", priority=2, tags=["billing"])
    inbox.open_ticket("c", "Cannot sign in", priority=3, tags=["account"])
    last = inbox.open_ticket("d", "Update card", priority=1, tags=["billing"])
    inbox.open_ticket("e", "Update email", priority=3)

    assert inbox.list_tickets(required_tags=iter(["billing"])) == [first, second, last]


def test_empty_tags_include_untagged_tickets_and_preserve_status() -> None:
    inbox = Inbox()
    inbox.open_ticket("a", "Wrong invoice", tags=["billing"])
    inbox.open_ticket("b", "Update email")
    closed = inbox.close_ticket("b")

    assert inbox.list_tickets(status="closed", required_tags=[]) == [closed]
    assert Inbox().list_tickets(required_tags=["billing"]) == []


def test_duplicate_ticket_ids_still_reject_the_new_ticket() -> None:
    inbox = Inbox()
    original = inbox.open_ticket("a", "Wrong invoice", tags=["billing"])

    with pytest.raises(ValueError):
        inbox.open_ticket("a", "Cannot sign in", tags=["account"])

    assert inbox.get_ticket("a") == original
