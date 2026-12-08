# Alerts

## How alerts are merged and resolved {#model}

While one problem lasts it takes a single row, showing when it started and how many times it has been reported. "Open" lists only problems that are still going on.

When the problem is gone the row moves to "Recovered" by itself; nothing needs to be closed by hand. An alert that has not been reported again for more than 9 hours is moved to recovered automatically too.

Click "What to do" to see how to handle an alert; "Go and fix" takes you straight to the page for it.

"Acknowledge" says someone is handling it. It is only a mark and does not make the alert go away; several rows can be selected and acknowledged together.

An alert marked "Source text" comes from a rule the platform has no translation for and shows the monitoring system's own text.

## Critical versus warning {#level}

Critical: users are affected already or will be soon; handle it at once. The on-call person is also notified by SMS.

Warning: handle it within working hours; left alone it may escalate.

Rules at the info level do not enter the alert list.

## Runbook: node offline {#node-down}

Impact: instances on these nodes are unavailable and the sellable count of that type drops. Billing has stopped automatically.

1. Check that the machine is powered on and reachable.
2. "Diagnostics" in the node details shows the last heartbeat and troubleshooting commands.
3. The alert moves to recovered by itself afterwards; "Remove" a node that will not be used again.

While a node is offline, alerts from other components on that node are folded in and do not show up separately.

## On-call SMS {#oncall}

Critical alerts are sent by SMS to the on-call phone number, which is set under [Settings]({{console}}/settings) › Monitoring & logs; leave it empty to send nothing.

One problem sends a message only when it first appears and when it appears again after recovery.

## No alerts arrive {#delivery}

"Alerts and monitoring" on the platform status page checks that the alert channel has a heartbeat. While the channel is down no new alert appears here; handle the cause given there first.

For the GPU temperature threshold see [How hot is too hot for a GPU](monitor.md#temp).
