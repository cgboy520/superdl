## Instance disk {#instance-disk}

Every instance comes with one, mounted at `/root` and included in the instance price.

- Kept while the instance is stopped; your files are there when you start again.
- Deleted for good when the instance is released.
- Also erased when a frozen instance passes its deadline or a long-stopped instance is reclaimed; see [Billing](billing.md#arrears).

## Data disk {#data-disk}

Bought separately and independent of any instance, mounted at `/data` by default. Size: {{diskMinGb}}–{{diskMaxGb}} GB.

- Every data disk mounts on all of your instances. A running instance picks up a new disk at its next start.
- Releasing an instance does not delete data disks. Delete a disk on the [Storage]({{console}}/storage) page when you no longer need it; its data cannot be recovered.
- Stop the instances that use a disk before deleting it.
- A disk can be expanded, effective at once, but never shrunk.
- When the balance runs out, a data disk turns read-only, is then frozen and finally erased; see [Billing](billing.md#arrears).
- The mount path can be changed to `/data`, `/data2`…, `/workspace`… or `/mnt/<name>`. Instances use the new path from their next start.

Data disks are billed per day, also while instances are stopped; see [Billing](billing.md#disk).

## What goes where {#where}

- Code, environments and scratch files: the instance disk.
- Datasets, model weights and results: a data disk, so they follow you to another instance.
- Keep your own copy of anything important.

Neither kind of disk depends on one particular server: your data is still there if the instance comes back up on a different one.

## Tenant storage {#org-storage}

Once you join a tenant, the shared storage its admins set up is mounted at `/mnt/org/<name>` for all members, possibly read-only. See [Tenants and members](org.md#storage).
