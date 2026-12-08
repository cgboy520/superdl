# GPU types

## The two types {#model}

**Dedicated**: one instance has a whole card to itself and runs in its own virtual machine.

**Shared**: a card is split into shares with a fixed amount of VRAM each, and several instances use one share each.

Users see the same two words in the market. CPU specs, which carry no GPU, have no type.

## How the platform picks the isolation mechanism {#auto}

Nodes and specs only choose a type; the platform decides the mechanism from the GPU model:

- Dedicated: the whole card is passed through to the instance's virtual machine.
- Shared, on a card that supports hardware slicing: hardware slicing, with the VRAM and compute of each share isolated from the others.
- Shared, on any other card: software sharing, with VRAM and compute limits; instances on one card affect each other's performance.

The result shows as "Isolation" under "Diagnostics" in the node details and cannot be changed by hand.

## Which cards support what {#cards}

Dedicated needs a card that can be passed through whole: A10, A16, A30, A40, A100, A800, B200, H20, H100, H200, H800, L4, L20, L40, L40S, T4, V100 and the RTX series. GA100, GPUs integrated on the board, and cards whose model the platform cannot recognise can only be Shared.

Hardware slicing is supported on A30, A100 (40G / 80G), H100 (80G / 94G), H200, B200 and GB200. Other cards use software sharing when Shared.

One model uses a single slicing across the platform. For changing it see [Sizing the shares of a Shared spec](skus.md#share).

## Where CPU specs run {#cpu}

Instances of a CPU spec run on nodes without a GPU; small specs may also run on Shared nodes that use software sharing. Dedicated nodes and hardware-sliced nodes take no CPU instances.

## Names that appear in diagnostics {#names}

When troubleshooting, these names show up in the diagnostic details, the runtime logs and the cluster:

- `kata`: the implementation of Dedicated, with the RuntimeClass `kata-qemu-nvidia-gpu`.
- `hami`: the software-sharing implementation of Shared, scheduled by `hami-scheduler`.
- `mig`: the hardware-slicing implementation of Shared, that is NVIDIA MIG.
- `nvidia`: the RuntimeClass Shared instances use.

Day-to-day operation does not need them.
