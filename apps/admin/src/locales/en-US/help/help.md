# Getting started

## Getting-started checklist {#start}

Before you begin, a super admin fills in cluster access, the image registry and storage under [Settings]({{console}}/settings) › Infrastructure.

1. Add a node: [Resources › Nodes]({{console}}/nodes) › Add node, choose its use and run the install command on the machine.
2. Create a spec: [Resources › Specs and pricing]({{console}}/skus), choose the GPU and the type, set the price and list it.
3. Enter integration credentials: [Settings]({{console}}/settings) › Integrations. Fill in CAPTCHA, email, SMS, identity verification and payments as needed and save; email and SMS can be checked with "Send test" after saving.
4. Check the platform status: [Operations › Platform status]({{console}}/status). When every item is healthy the platform can open to users.

## Admin roles {#roles}

- **Super admin**: everything. Specs and pricing, settings, legal documents, admin accounts and rejecting account deletions are for super admins only.
- **Ops**: nodes, images, users, instances, private networks, tickets, announcements, alerts and failed tasks.
- **Finance**: adjustments, refunds, invoices, payment issues and missed periods.
- **Read-only**: can only view, and sees neither full names nor instance logs.

For creating and disabling accounts see [Admins and security](admins.md#new).

## Which operations are recorded {#record}

Every change a person makes goes into the operation records. Viewing a full name, viewing or exporting unmasked invoices and viewing instance logs are each recorded too.

Most operations need no reason. Adjustments, backfills, handling a channel reversal, refund reviews, rejecting an invoice and rejecting a deletion do, because that text goes into the accounts or to the user.

Only operations that cannot be undone ask once more, such as removing a node or freezing a user.

For what the records cover see [What the operation records hold](logs.md#audit).
