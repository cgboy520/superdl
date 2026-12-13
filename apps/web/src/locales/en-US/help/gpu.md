## Dedicated {#dedicated}

A whole GPU for you alone: all of its memory and compute, shared with no one, with stable performance. Use it for real training runs, long jobs and work that needs data isolation.

A dedicated instance cannot join the whole-subnet access of a private network connection. Use the SOCKS5 proxy or a forward instead; see [Private network](network.md#access).

## Shared {#shared}

Also a whole GPU: one card goes to one instance, with all of its memory and compute, at a lower price. The difference from Dedicated is how it runs: a shared instance is a container on the server, not its own virtual machine.

- A shared instance shares the operating system kernel with the other instances on the same server, so it is less isolated than a dedicated virtual machine. Use Dedicated for work whose data must be strictly isolated.

## Which one to pick {#choose}

- Debugging, inference and training that need no containers inside the instance: Shared.
- Docker or mounted file systems inside the instance, or sensitive data: Dedicated.

## CPU instances {#cpu}

No GPU, billed per instance. Good for data preparation and other work that does not need one.

## What you can do inside an instance {#permissions}

You are `root` in every instance: install packages with `apt` or `pip`, add users, use `sudo`, run services on any port, and use tools such as `ping`, `tcpdump`, `gdb` and `numactl`.

- **Dedicated** instances run in their own virtual machine, where you have full administrator rights.
- **Shared** and **CPU** instances cannot run containers (Docker), mount file systems or change network settings.

## Reading a spec {#spec}

Each spec in the Marketplace lists the GPU model and memory, CPU cores, RAM and instance disk size.

The CUDA version on a spec is the highest one an image can use there. It is set by the GPU driver on the servers.

## Common GPU models {#models}

The table lists the theoretical peak compute of common GPUs, in TFLOPS, from the vendors' public specifications. Real speed depends on the workload.

The last column is filled only for models on offer: the lowest dedicated price per GPU-hour divided by the FP16 peak. Lower is better value. See the [Marketplace]({{console}}/market) for the models on offer and their prices.
