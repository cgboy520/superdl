# Instances

## Where to look first when an instance has a problem {#check}

"Events" in the instance details records every status change, who caused it and the reason.

When creation fails, also look at the "Creating instances" journey under [Platform status]({{console}}/status); the failed tasks carry the specific reason, see [Handling failed tasks](status.md#failed).

## Force stop {#stop}

An instance that has a problem or breaks the rules can be stopped with "Force stop". The instance shuts down at once, the fees are settled and billing stops, the data is kept, and the user is notified. Only a running instance can be stopped.

You may add a note to the user, which the user can see.

## Reclaiming a spot instance {#reclaim}

The platform reclaims spot instances automatically when resources run short. You can also "Reclaim" a running spot instance by hand: the user is notified first, and after the grace period the instance shuts down and the data is kept.

For the grace time see [What the billing parameters mean](settings.md#policy).

## Viewing instance logs {#logs}

Ops and super admins can view an instance's output under "Logs" in the instance details, to investigate problems users report. Pick a time range (the last 24 hours at most), add a keyword if you like, and click "View logs".

Each view writes an operation record, and each admin can view at most 30 times an hour.

The log is the user's own content and is shown as it is; only access tokens and private keys in it are hidden. Do not use it for anything other than troubleshooting.
