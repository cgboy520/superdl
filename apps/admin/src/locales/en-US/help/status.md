# Platform status

## Reading this page {#read}

The page has four blocks from top to bottom: business journeys, base components, background tasks and recent changes.

Business journeys look from the user's side: can they sign up, top up, start an instance and be billed correctly. Base components are the parts that support them.

Usually only the journeys need watching. When a journey has a problem, its cause names the component or the setting behind it, and the link at the right takes you to where it is handled.

"Recent changes" lists in time order when a state changed and why.

## What the states mean {#states}

- Healthy: available.
- Needs attention: partly affected, or an alert keeps firing.
- Unavailable: the journey does not work right now.
- Unknown: no check result for more than 3 minutes, usually because the background tasks are not running.
- Not enabled: the feature is off and is left out of the verdict.

## The six business journeys {#journeys}

- **Sign-up and sign-in**: whether the sign-in settings are complete, sign-in requests succeed and the API is online.
- **Top-up and payment**: whether the payment settings are complete and the payment jobs run on time.
- **Creating instances**: whether Dedicated, Shared and CPU each have listed specs and free resources, the registry and cluster settings are complete, and enough SSH ports are left.
- **Billing**: whether settlement finishes on time and whether there are missed periods.
- **Alerts and monitoring**: whether the metrics service is online, alerts can be delivered and the on-call phone is set.
- **Certificates and backups**: how long until the site certificate expires, and whether the database and cluster state backups finish on time.

Each journey also lists the firing alerts that concern it.

## What it means when a base component is unavailable {#components}

Click a component to see its cause and impact. What it means when each one is unavailable:

- Nodes: cards on offline or not-for-sale nodes cannot be sold, and new instances are not placed there.
- GPU driver: the platform cannot read card counts and driver versions; Shared instances may fail to create.
- GPU runtime: Shared instances do not see their cards.
- Whole-card passthrough: Dedicated instances cannot be created.
- Shared scheduling: Shared instances cannot be created.
- GPU metrics: the GPU charts of nodes and instances have no data.
- Storage: instances cannot start and data disks cannot be created or resized; running instances are unaffected.
- Instance entry: users cannot open the web entry of their instances.
- Certificates: certificates cannot be issued or renewed.
- Monitoring: the charts have no data and alerts may not be sent.
- Log collection: runtime logs and instance logs cannot be queried.

## What background tasks are {#workers}

Background tasks do the work that is not finished inside a page request: starting and stopping instances, settlement, sending notifications and so on. They run in several processes: billing and notifications, instances, nodes, images and image prewarm.

The block opens with one line: how many task processes are online, how much is queued and how many tasks failed. Expand "Details" to see each process's last heartbeat, the queue and the scheduled jobs.

When a task process is offline its operations queue up without running; a "Longest wait" that keeps growing means processing is stuck.

When a scheduled job keeps failing, its latest error is shown.

The details are open to ops, super admins and the read-only role.

## Handling failed tasks {#failed}

A failed task is an operation that still did not succeed after several retries. They are listed under "Details" of "Background tasks", each with its task, object and error. "Details" on a row shows the request ID and the raw error.

Fix the cause first, then click "Retry"; a task that no longer needs to run can be removed with "Discard", which asks once more. Both operations are written to the operation records and need ops or a super admin.

"View related logs" in the details opens the runtime logs of that operation.

## Using the diagnostics {#diag}

The details of each component hold a "Diagnostics" block, collapsed by default, with the criterion, the check result, the objects, diagnostic commands and a live probe; it is for people who log in to the servers. Day-to-day operation does not need it. Ops, super admins and the read-only role can see it.

What makes each component healthy:

- Nodes: every node has the Ready condition True and is for sale.
- GPU driver: every DaemonSet in the gpu-operator namespace has as many ready pods as desired.
- GPU runtime: the RuntimeClass `nvidia` exists.
- Whole-card passthrough: the RuntimeClass `kata-qemu-nvidia-gpu` exists; with no usable Dedicated node it shows as not enabled.
- Shared scheduling: the Deployment `hami-scheduler` has at least 1 ready replica; a device plugin that is not on every node counts as needs attention.
- GPU metrics: the DaemonSet `dcgm-exporter` has as many ready pods as desired.
- Storage: the CephFS CSI driver is registered, its plugin runs on every node, and the external Ceph cluster answers.
- Instance entry: the Gateway `superdl` in the namespace `superdl` has the Programmed condition True; each listener is judged on its own.
- Certificates: the controller, webhook and cainjector Deployments of cert-manager are ready.
- Monitoring: Prometheus has at least 1 ready replica.
- Log collection: the Loki `up` metric in Prometheus is above 0.

For what the names mean see [Names that appear in diagnostics](types.md#names).
