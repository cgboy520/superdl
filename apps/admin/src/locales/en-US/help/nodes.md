# Nodes

## Choosing between Dedicated and Shared {#types}

Dedicated: a whole card is rented to one user. It gives the strongest isolation and suits training and users with high performance or security requirements.

Shared: a card is split into several shares rented to several users. The unit price is low; it suits inference, debugging and teaching.

Once the type is chosen, the platform decides the isolation mechanism from the GPU model; it does not need to be set by hand and cannot be. Some cards do not support Dedicated, and the form says so when you choose. See [GPU types](types.md#auto).

A node has exactly one type.

## Steps to add a node {#add}

1. Click "Add node", choose its use, enter the hostname and generate the install command.
2. Run the command as root on the new machine. Within its validity period the command works once.
3. The machine reports its GPU model and finishes the installation by itself, usually in 10 to 20 minutes. Progress shows in the notice above the node list (for example "1 node is joining"); when it is done the node appears in the list as "Online".

If Dedicated was chosen and the card does not support it, the installation stops at the first step and says why; generate a new command with Shared.

If no command can be generated, check that [cluster access](settings.md#cluster) is filled in.

## The install command failed {#install}

A Dedicated node reboots once during installation and continues by itself afterwards; there is no need to log in again.

If the command fails midway, fix the problem and run the same command again; finished steps are skipped. Progress and the failure reason show in the notice above the node list; open it to see each machine. A failed join stays listed for 7 days; "Dismiss" clears it sooner.

When a command has expired or is lost, click "Regenerate" in the notice; click "Revoke" for one that is no longer needed. For another hostname, add the node again.

## What to do when a node is offline {#offline}

Offline means the platform has not heard from the machine for a while. Its instances become "Failed", and billing for them stops.

First check that the machine is powered on and reachable. "Diagnostics" in the node details shows the last heartbeat and troubleshooting commands.

Once recovered the node returns to "Online" by itself; it does not need to be added again. "Remove" nodes that will stay unused.

The status "Missing" means the platform has a record of the node but cannot find it in the cluster. "Remove" it if it is no longer used.

## Before switching the type {#switch}

The node must hold no instances; otherwise the type cannot be switched.

Click "Switch type" in the node's "More" menu. Once submitted, the node stops selling and shows "Switching" while its GPU components are redeployed for the new type, which takes about 10 minutes and needs no login to the node. When it is done, click "Resume" to sell it again.

A card that does not support Dedicated cannot be switched to Dedicated; the option says why.

After the switch, specs that sold this node no longer include it; check the sellable count of those specs.

## Stop selling versus remove {#cordon}

Stop selling: the node takes no new instances and running ones are unaffected. Click "Resume" at any time to sell it again.

Remove: the node is deleted from the platform and the cluster after one confirmation. When the node still holds instances, the confirmation offers a forced removal: the instances are stopped and their billing stops. The machine cannot come back by itself; to use it again, go through "Add node" once more. A node that runs the platform itself cannot be removed.

## After removing a node {#remove}

Usually nothing. Removing deletes the node from the cluster and voids every install command of that machine, and the cluster refuses that hostname from then on.

A machine that is on uninstalls its node software and wipes its join credentials by itself within about 10 minutes; one that is off does so after its next boot. The GPU driver stays.

To use the machine again, generate a new install command under "Add node" with the same hostname and run it on the machine.

Nodes added by earlier versions do not clean themselves: after removing one, run `curl -fsSL https://<platform API host>/api/v1/node-enroll/script | sudo bash -s -- --uninstall` on the machine. The cluster refuses it either way.

If the join credential may have leaked, rotate the token in the cluster and update it under [cluster access](settings.md#cluster).
