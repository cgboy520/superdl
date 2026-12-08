# Logs

## What the operation records hold {#audit}

Every change a person makes is recorded: who, when, from which IP, what was done, to which object and the result. Security events such as signing in and changing a password are in there too.

Records come in three views, "Admin", "User" and "Sign-in", plus "All"; the admin view opens by default. They can be narrowed further by actor, operation, result, time and keyword.

Expand a row to see the reason that was entered, the values before and after, and the request ID.

Two kinds of calls are not recorded: calls between machines, such as token refresh, payment callbacks and node installer reports; and the console's own bookkeeping, such as the chunks of an image upload and the read marks of notifications.

Records cannot be changed or deleted.

## Exporting the operation records {#export}

"Export CSV" exports the operation records with the current filters. The export itself is recorded.

## Searching the runtime logs {#runtime}

Runtime logs are the raw logs the platform's services write while running; they answer "why did it fail". There are four sources: the API, background tasks, the gateway and cluster events.

Choose the source and the time range first, then narrow down with a keyword or a request ID. The range reaches back 24 hours at most; with a request ID entered, the last 7 days can be chosen.

The API and background tasks can be filtered by level, which shows that level only. Background tasks can also be narrowed to one process.

Lines are listed newest first, 200 at a time, and more can be loaded. Expand a line to see its fields and the raw text. The page does not refresh by itself; use the refresh control in the page header.

If nothing new shows up, look at "Log collection" under [Platform status]({{console}}/status). Runtime logs are open to ops, super admins and the read-only role.

## What a request ID is {#reqid}

Every operation has a unique request ID. It is what the page shows when a user hits an error.

Paste the request ID into the "Request ID" box of the runtime logs to see every log line of that operation.

The two tabs link to each other: an expanded operation record has "Runtime logs of this request"; an expanded log line has "Operation record of this request" and "Only this request".

## Viewing the logs of a user's instance {#tenant}

The runtime logs here cover only the platform's own services, not the output of users' instances.

An instance's output is under "Logs" in the instance details; for the rules see [Viewing instance logs](instances.md#logs).
