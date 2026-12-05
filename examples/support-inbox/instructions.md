# Filter a Support Inbox by Tags

Support agents already tag tickets and filter the inbox by status. They want to
see tickets that have all the tags they selected, without losing their current
status filter or the inbox's priority ordering.

Extend `Inbox.list_tickets()` with an optional keyword argument `required_tags`,
an iterable of tag strings. For example,
`inbox.list_tickets(status="open", required_tags=["billing", "refund"])` returns
only open tickets that have both tags. Tickets may have additional tags.

- Tag matching is exact and case-sensitive. Repeating a requested tag makes no
  difference. Omitting `required_tags` or passing an empty iterable leaves the
  existing behavior intact.
- Apply the tag and status filters together. As before, omitting `status`
  includes tickets of any status.
- Preserve the existing result order: highest numeric priority first, then
  ticket ID ascending. Return an empty list when nothing matches.
- Use the ticket's current tags. If an agent retags a ticket, the next query
  should reflect that change.

Keep the existing public methods working. Use only the Python standard library
in your implementation.
