# Overview

## How to read the platform status {#read}

"Platform status" at the top of the overview answers "is the platform working right now". It looks at six business journeys: sign-up and sign-in, top-up and payment, creating instances, billing, alerts and monitoring, certificates and backups.

A journey that needs attention gets its own row with the cause, and the link at the right takes you straight to where it is handled; healthy journeys share one row. "Unavailable" means the journey does not work right now, "Needs attention" means it is partly affected.

"View all" opens [Platform status]({{console}}/status). For what each journey checks see [The six business journeys](status.md#journeys).

## What is in the to-do list {#todo}

"To do" gathers what needs a person: unacknowledged alerts, tickets awaiting a reply, refunds pending review, invoices to issue and failed tasks.

Click an item to open its list. Items at 0 need nothing. Only the items your role can read are shown.

## How GPU usage is counted {#usage}

"GPU usage" counts cards by type, written as rented / sellable. Only cards on online nodes count as sellable; cards on offline nodes and on nodes not for sale are shown next to it.

When a type cannot be sold for now, the cause is shown next to it.

The chart below is the GPU utilisation of each type over the last 24 hours.
