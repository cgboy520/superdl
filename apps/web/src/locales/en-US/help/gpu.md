## Dedicated {#dedicated}

A whole GPU for you alone: all of its memory and compute, shared with no one, with stable performance. Use it for real training runs, long jobs and work that needs data isolation.

A dedicated instance cannot join the whole-subnet access of a private network connection. Use the SOCKS5 proxy or a forward instead; see [Private network](network.md#access).

## Shared {#shared}

You share one GPU with other users and get the memory and compute share listed on the spec, at a lower price.

- The memory share is a ceiling. The compute share is guaranteed on average, so your speed can vary when other jobs on the same card are busy.
- On some shared specs the share only limits usage and is not a security boundary: users on the same card carry risks such as leftover data in GPU memory. Do not process sensitive data on a shared spec, and do not use one for work that must be strictly isolated.

## Which one to pick {#choose}

- Debugging, inference, light experiments: Shared.
- Training runs, benchmarks, sensitive data: Dedicated.

## CPU instances {#cpu}

No GPU, billed per instance. Good for data preparation and other work that does not need one.

## What you can do inside an instance {#permissions}

You are `root` in every instance: install packages with `apt` or `pip`, add users, use `sudo`, run services on any port, and use tools such as `ping`, `tcpdump`, `gdb` and `numactl`.

- **Dedicated** instances run in their own virtual machine, where you have full administrator rights.
- **Shared** and **CPU** instances cannot run containers (Docker), mount file systems or change network settings.

## Reading a spec {#spec}

Each spec in the Marketplace lists the GPU model and memory, CPU cores, RAM and instance disk size. On a shared spec the GPU memory is your share, not the whole card.

The CUDA version on a spec is the highest one an image can use there. It is set by the GPU driver on the servers.

## Common GPU models {#models}

The table lists the theoretical peak compute of common GPUs, in TFLOPS, from the vendors' public specifications. Real speed depends on the workload.

The last column is filled only for models on offer: the lowest dedicated price per GPU-hour divided by the FP16 peak. Lower is better value. See the [Marketplace]({{console}}/market) for the models on offer and their prices.
