# Tickets

## Replying to a ticket {#reply}

Ops and super admins can reply. After a reply the ticket becomes "Awaiting user", and the user is notified.

When the problem is solved, click "Mark resolved"; a resolved ticket can then be closed with "Close ticket". A closed ticket takes no more replies.

The reply is visible to the user; do not write internal information in it.

## Investigating an error a user reports {#lookup}

When a user hits an error the page shows a request ID; ask the user to send it along.

Paste the request ID into the search box of [Logs]({{console}}/logs) › Runtime logs to see every log line of that operation, see [What a request ID is](logs.md#reqid).

For problems inside a running instance you can [view the instance logs](instances.md#logs).
