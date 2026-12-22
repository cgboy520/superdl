# Real-hardware cluster validation checklist

Checks CI cannot cover; each item is "what to do + pass criterion".

## A. Node baseline (every node)

- [ ] `nvidia-smi` works, the driver version matches the GPU Operator compatibility matrix
- [ ] `kubectl get node -o wide`: all Ready, K8s **v1.36.x**
- [ ] `kubectl get node -L node-restriction.kubernetes.io/superdl-pool`: pool labels complete, **kata and hami disjoint**
- [ ] `kubectl explain pod.spec.hostUsers` exists; run a `hostUsers: false` test Pod, `readlink /proc/self/ns/user` inside the container differs from the host
- [ ] Kernel ≥6.3: `uname -r` (`preflight.sh` and the node-join precheck enforce it)
- [ ] `kubectl -n kube-system exec ds/cilium -- cilium-dbg status` on every node: `BandwidthManager: EDT with BPF [BBR]`, `Routing: … Host: BPF`, `Masquerading: BPF`
- [ ] Installer source reachable: `curl -fsSI https://get.rke2.io` / `https://get.k3s.io` (or the mirror matching the chosen `node_install_mirror`) returns 200; hardware-related limits in [hardware-notes.md](./hardware-notes.md)
- [ ] The platform component placement label is only on control-plane nodes: `kubectl get nodes -l node-restriction.kubernetes.io/superdl-infra=true` at least one, and **none of them carries `node-restriction.kubernetes.io/superdl-pool`**; `preflight.sh` runs the same positive and negative checks. The 2 replicas of api / workers / frontends / Envoy spread by hostname with `DoNotSchedule`: **redundancy needs ≥2 infra nodes** (one node puts both replicas on the same machine); with two, `kubectl -n superdl get pods -o wide` shows every Deployment's two replicas on different nodes; after pulling one infra node the replacement replica stays Pending until the node returns, which is the expected signal
- [ ] **The three admission policies are `Deny`** (`admission/tenant-restrictions.yaml`; the admin Cluster page shows them as "Admission policies"): `bash deploy/app/tests/access.sh` passes against the cluster (dry-run only; it leaves the namespace `tenant-probe` behind)

## B. Kata whole-card passthrough

1. IOMMU group check (every multi-card node):
   ```bash
   for g in /sys/kernel/iommu_groups/*/devices/*; do echo "$g"; done | grep -i nvidia
   ```
   Criterion: every card in its own group; with several cards per group the whole-card tier cannot be sold on that node.
2. Two single-card Kata instances at once on an 8-card node (two Pods with `runtimeClassName: kata-qemu-nvidia-gpu` + `nvidia.com/pgpu: 1`):
   Criterion: `nvidia-smi` inside each container sees exactly 1 card, neither sees the other.
3. Performance baseline:
   ```bash
   python -c "import torch;print(torch.cuda.is_available())"
   ```
   Run 3 rounds of ResNet-50 training and record the throughput difference against the bare-metal baseline on the same hardware; criterion: loss <5%.
4. The Kata handler on every kata node, before the pool is sold (dedicated instances run privileged inside the guest):
   ```bash
   kubectl get runtimeclass kata-qemu-nvidia-gpu -o jsonpath='{.handler}{"\n"}'
   crictl info | jq '.config.containerd.runtimes["kata-qemu-nvidia-gpu"] | {runtimeType, privileged_without_host_devices}'
   ```
   Criterion: the handler is `kata-qemu-nvidia-gpu`, `runtimeType` is the Kata shim (`io.containerd.kata-qemu-nvidia-gpu.v2`, not runc), and `privileged_without_host_devices` is `true`. Stop on any other value: a privileged workspace would be host root or carry the host's devices into the guest.
5. Privileged canary, before the pool is sold: a Pod in `kube-system` (exempt from the global Pod policy) with `runtimeClassName: kata-qemu-nvidia-gpu`, `nvidia.com/pgpu: 1` and `securityContext.privileged: true` on a kata node.
   Criterion: `uname -r` is the guest kernel, not the node's; `lsblk` and `ls /dev` show none of the node's disks or other GPUs; `mount -t tmpfs none /mnt` succeeds.
6. A dedicated instance created through the console:
   - `capsh --print` lists the full set; `ip link add dummy0 type dummy` and a container runtime installed in the instance work.
   - Node addresses, the API server (6443), the platform database and another account's instance stay unreachable; a packet sent with a forged source address shows as `Invalid source ip` in `cilium-dbg monitor --type drop` on the node.
   - A read-only mount stays read-only: `mount -o remount,rw` on a read-only tenant storage mount or a disk in its grace period does not make it writable.
   - GPU state between rentals: change the ECC and MIG mode in one instance (`nvidia-smi -e`, `nvidia-smi -mig`), release it, and record what the next instance on that card sees. Result recorded here: \_\_\_\_ (a card that keeps the change needs a reset step before the pool is sold).
   - Multi-card instance: NCCL all-to-all test; peer-to-peer between passed-through cards needs the cards in one CDI `clique-id`.

## C. HAMi shared pool

- [ ] 2 instances on the same card (50% compute / 8G VRAM each): `nvidia-smi` in each sees only the quota VRAM
- [ ] Interference load test: one instance at full load, record the other's throughput drop (the compute limit of a share holds)
- [ ] VRAM over-limit rejected: an allocation beyond gpumem OOMs inside the container without touching the neighbour
- [ ] HAMi on k3s: `kubeScheduler.image.tag` in `values/light/hami-light.yaml` matches the cluster version, `devices.nvidia.runtimeClassName=nvidia` is effective, the RuntimeClass `nvidia` exists; the rendered hami-device-plugin DaemonSet nodeSelector is only `node-restriction.kubernetes.io/superdl-pool: hami` (the chart default `gpu: "on"` removed with null)
- [ ] Ordering the shared tier on k3s without HAMi installed: the error names the missing component, not a timeout or 500

## C-2. MIG shared pool (first MIG-capable card)

The MIG chain is verified on the fake cluster only; run this list when the first card with a MIG profile table (A30, A100, H100, H200, B200, GB200) joins. Rules in [`../README.md`](../README.md#mig-layout).

- [ ] A shared join of the card lands in the `mig` pool; the node shows "not cut yet" in the admin console and sells nothing
- [ ] Listing a shared SKU of the model writes `nvidia.com/mig.config=all-<profile>` on the node; record how long `nvidia.com/mig.config.state` takes to read `success`, and whether mig-manager needed a node reboot (host-installed driver)
- [ ] mig-manager accepts every layout name of the model's table (`all-<profile>` for each row of `core/gpu_models.MIG_PROFILES`); a rejected name is removed from the table before the SKU form offers it
- [ ] With `mig.strategy: mixed` the node's allocatable lists `nvidia.com/mig-<profile>` with cards × slices per card and no whole `nvidia.com/gpu`; the admin node row shows the same slice count
- [ ] An instance requesting 2 slices starts in a user-namespaced runc container (`hostUsers: false`), `nvidia-smi` inside shows 2 MIG devices of the slice's size, and the stock drops by 2 after one patrol round
- [ ] DCGM exports per-slice utilisation and memory for the instance (`GPU_I_PROFILE` / `GPU_I_ID` labels); the instance monitoring page shows data
- [ ] On k3s the MIG Pod gets `runtimeClassName: nvidia` and sees its devices
- [ ] Changing the slice: with instances on the node the layout stays and the log shows `node_mig_layout_blocked`; after releasing them and listing the other slice the layout changes and the old resource name disappears from allocatable
- [ ] Shared → dedicated on the MIG node: `all-disabled` first, the pool labels only after `success`, the cards then bind to `vfio-pci`
- [ ] Failure path: label an unsupported layout by hand as cluster-admin (`nvidia.com/mig.config=all-bogus`) → the state reads `failed`, the node sells nothing, `NodeMigConfigFailed` fires after 10 minutes; the platform rewrites the label to the model's layout and the alert clears

## D. Storage

- [ ] External Ceph: Admin › Cluster › Storage green (CSI driver, node plugin on every node, Ceph reachable, group usage / quota shown); a new instance's `df -T /root /data` reports `ceph` with the instance disk size and the data disk size; two instances of the same user on different nodes (both `hostUsers: false`) read and write the same data disk consistently; fio sequential write baseline on `/data` recorded here: ____
- [ ] Volume lifecycle: releasing an instance leaves no `u<id>-sys-<uuid>` subvolume (`ceph fs subvolume ls <fs> --group_name <group>` with the admin key) and no PV / PVC / `ceph-*` Secret in the tenant namespace; deleting a data disk while an instance mounts it is refused with the instance names, after stopping that instance it succeeds and the subvolume and its `cloud.*`-style key are gone (`fs subvolume authorized_list`)
- [ ] Tenant storage mount: a tenant mount with a read-only key appears read-only at `/mnt/org/<name>` in every member's instance after restart; a wrong key or path shows `failed` with the reason and never reaches an instance
- [ ] Platform volumes: the `superdl-infra` VG exists only on the infra-storage nodes, TopoLVM's lvmd runs only there, Prometheus / Loki PVCs are bound to `topolvm-provisioner`
- [ ] Data disk hard quota: create a 1GB test disk, mount it on an instance and write beyond 1GB (`dd if=/dev/zero of=/data/fill bs=1M count=1200`), which must be refused (No space); the admin task page shows no disk.provision task still retrying, Prometheus `superdl_outbox_stalled_total{task_type="disk.provision"}` is 0; after deleting the disk `kubectl -n tenant-<id> get pvc,pv` shows no leftover; expanding it to 2GB lets the same write succeed without restarting the instance

## E. Monitoring and alerts

- [ ] kube-prometheus-stack: DCGM metrics queryable; import the grafana.com dashboard **24450**
- [ ] Fire each of the 8 alerts of the `superdl.gpu` rule group once (trigger GPUHighTemperature by hand or inject with amtool); stop dcgm-exporter for 30 minutes → `GpuTelemetryMissing` appears in the alert stream
- [ ] **The monitoring stack cannot read platform Secrets**: `kubectl auth can-i --as=system:serviceaccount:monitoring:alloy get secrets -n superdl` and the same for alloy-events / operator / prometheus / loki all answer `no`; `kubectl -n superdl get servicemonitor,podmonitor` is empty, the two monitors live in the `monitoring` ns (`08-monitoring.yaml`), Prometheus `up{namespace="superdl"}` shows both scrape pools (Bearer from `monitoring/superdl-metrics-token`); the `preflight.sh` "monitoring SAs must not read Secrets" section all green
- [ ] node-exporter targets all `up`: the `cpufreq` collector hangs scrape threads on GB10, so `values/kps.yaml` sets `--no-collector.cpufreq`. Recurrence signs: `promhttp_metric_handler_requests_in_flight` only rises, `curl <node>:9100/metrics` returns 503 `Limit of concurrent requests reached`, and every textfile metric (PG / k3s backups) goes absent as a false alarm
- [ ] Alertmanager → platform webhook: `POST /api/v1/webhooks/alertmanager` (with Bearer token) appears in the admin alert stream
- [ ] Stop the HAMi scheduler → HamiSchedulerDown reaches the admin alert stream within 5 minutes
- [ ] `kubectl -n kube-system get svc hami-scheduler -o yaml`: a port named `monitor` exists (the additionalScrapeConfigs in `values/kps.yaml` keep targets by **port name**); fix the values when the name differs
- [ ] Query `hami_container_device_utilization_ratio` / `hami_vgpu_memory_used_bytes` in Prometheus (container-level labels `namespace`/`pod`/`container`): on mismatch change only the constants at the top of `apps/api/app/modules/metering/prom.py` and HAMI_QUERIES; the vGPUmonitor container declares no port, kps scrapes by container name + podIP:9394 (`values/kps.yaml`)
- [ ] The node label of `DCGM_FI_DEV_GPU_UTIL` is lowercase `hostname` (dcgm-exporter 4.x; 3.x uses `Hostname`) and its value equals the K8s node name; on mismatch change DCGM_NODE_LABEL in prom.py. DCGM produces no `DCGM_FI_DEV_XID_ERRORS` for unsupported models (e.g. the CMP series)
- [ ] A shared-tier instance under load: the user console detail page's GPU utilisation curve shows data matching `nvidia-smi`
- [ ] The admin nodes page heat grid shows real util / VRAM / temperature; it falls back within 60 s after removing the load
- [ ] After `helmfile -e light apply` every Pod in the monitoring namespace is Running; record the measured footprint (target Prometheus RSS < 1Gi)
- [ ] Prometheus down (scale 0): the user list shows "monitoring temporarily unavailable", the detail shows the 503 copy, the admin heat grid falls back to the two-state view, no errors anywhere on the site

## F. One-shot node join

- [ ] Run the full flow once for each type (dedicated, shared, CPU); the node ends Ready in the pool the platform resolved for its card model (dedicated → kata; shared → mig on a model with a MIG table, hami otherwise)
- [ ] A dedicated join on a card that cannot be passed through (or that the platform does not recognise) fails at the first step with the reason shown under the pending node
- [ ] **Type switch (no node-side action)**: move an empty node shared → dedicated and back through the admin console without logging in or rebooting; both times check that the pool label and the operand label set converge (leftover keys of the old pool deleted), the components land correctly, the cards bind to `vfio-pci` on the kata side and back to `nvidia` after the return, and an instance of the target tier really starts; steps and checklist in [node-type-switch.md](./node-type-switch.md)
- [ ] kata pool reboot checkpoint: after the reboot the systemd oneshot resumes automatically to completion
- [ ] `registries.yaml` landed in `/etc/rancher/<rke2|k3s>/` and is effective (with a self-signed Harbor `harbor-ca.crt` in the same directory, 0644, `configs.tls.ca_file` pointing at it)
- [ ] Admin cordon/uncordon reaches the real node (patch_node)
- [ ] The bootstrap path of entering the server-side agent token (not node-token) into the admin console works
- [ ] Install order: gpu-operator before the nodes join (re-apply the labels once when reversed)
- [ ] GPU Operator workload labels in place (applied by the platform during join reconciliation, contract in [node-type-switch.md](./node-type-switch.md) "Verification"): kata pool `nvidia.com/gpu.workload.config=vm-passthrough`, hami pool `nvidia.com/gpu.deploy.device-plugin=false`; in the kata pool `nvidia.com/gpu` is registered by kata-sandbox-device-plugin
- [ ] **GPU visibility forgery defences**: ① application layer: creating a service instance through the admin / API with an explicit `NVIDIA_*` env must answer 422; ② admission layer: `kubectl -n tenant-<uuid> apply` of a Pod with `env: [{name: NVIDIA_VISIBLE_DEVICES, value: all}]` must be refused by `superdl-tenant-pod-baseline` (the only admitted value is `void`, which the platform sets on Pods without GPUs); a CPU instance from a custom image built with `ENV NVIDIA_VISIBLE_DEVICES=all` on a GPU node must show no card (`nvidia-smi` absent or empty); ③ runtime depth (production only after CDI injection is verified effective on a test cluster): add `ACCEPT_NVIDIA_VISIBLE_DEVICES_ENVVAR_WHEN_UNPRIVILEGED=false` to the toolkit section of `values/gpu-operator.yaml`. Verification matrix: one instance in each of the kata / mig / hami pools, `nvidia-smi` inside the container sees only the allocated cards, the hami pool VRAM over-limit is still refused inside the container

## G. Image cache and prewarm

- [ ] Spegel P2P: after node-A `crictl pull`s a pinned image, node-B pulls the same image within seconds
- [ ] Harbor: admin "Platform configuration · Image registry" test connection green; a Pod referencing `superdl-registry-pull` (prewarm Job / tenant instance) pulls from the private project, an anonymous node-side `crictl pull harbor.<domain>/superdl/<image>` is refused; the public proxy cache project serves `crictl pull docker.io/library/alpine:3.20` through the mirror from Harbor
- [ ] Rotation: save the new robot Secret in the configuration centre → a new instance Pod pulls successfully → after revoking the old Secret in Harbor another instance still pulls
- [ ] The prewarm Job lands in each of the kata/hami/mig pools (tolerations Exists)
- [ ] After kubelet image GC the re-check per `prewarm_recheck_hours` re-pulls automatically
- [ ] A 20GB-class image finishes pulling within `activeDeadlineSeconds=1800`

## H. Scheduling and SKUs

- [ ] The `superdl.io/gpu-model` nodeSelector really matches in each of the kata / mig / hami pools (mixed pools included)
- [ ] With `use-gputype` on, matching by the injected raw model string behaves as expected
- [ ] Ledger data source priority: raw model via nvidia-smi > GFD label > existing value; driver / CUDA versions prefer the GFD labels (`nvidia.com/cuda.{driver,runtime}-version.full`), the install snapshot is the fallback only

## I. Both tier paths

- [ ] Walk each of the full / light paths once end to end from the single page `../README.md`
- [ ] **Light tier gpu-operator (k3s)**: with `toolkit.enabled=false` every operand is Running, and `nvidia.com/gpu.count` and `nvidia.com/cuda.driver-version.full` are still in `kubectl get node -o json | jq '.items[].metadata.labels'`
- [ ] **Light tier kata-deploy (k3s)**: `kubectl get runtimeclass kata-qemu-nvidia-gpu` exists; with kata pool nodes the `kata-deploy` DaemonSet is Ready, the node has the kata drop-in under `/var/lib/rancher/k3s/agent/etc/containerd/`, and a Pod with `runtimeClassName: kata-qemu` really runs
- [ ] All cluster-related environment variables left empty, nodes join only through admin "Platform configuration · Cluster access"
- [ ] The light tier Cilium NetworkPolicy enforces the tenant egress deny-list (the same policy as the full tier)
- [ ] The RKE2 / k3s cn mirror works
- [ ] The RBAC needed by the cluster capability probe suffices on both RKE2 and k3s

## J. North-south entry (TLS entry + Gateway API + Envoy Gateway)

The TLS entry's own acceptance list (certificates per hostname, refused names, issuers) is in [tls-entry.md](./tls-entry.md#acceptance).

- [ ] `kubectl get crd gateways.gateway.networking.k8s.io -o jsonpath='{.metadata.annotations}'`: `gateway.networking.k8s.io/channel` = **experimental**, `bundle-version` = **v1.6.1**. Stop on mismatch (the channel cannot be switched afterwards); `preflight.sh` runs the same check
- [ ] `kubectl -n superdl get gateway superdl -o yaml`: `Programmed=True`, the 5 listeners (`api` / `console` / `admin` / `app` / `svc`) each `Programmed=True`, `attachedRoutes` matching the expected counts (the admin "Cluster" page "Instance entry (gateway)" uses the same criterion)
- [ ] **Policies attached**: `kubectl -n superdl describe securitypolicy superdl-admin-allowlist` / `securitypolicy superdl-svc-extauth` / `backendtrafficpolicy superdl-api-ratelimit` / `backendtrafficpolicy superdl-api-webhooks` / `backendtrafficpolicy superdl-image-chunks` / `backendtrafficpolicy superdl-admin-ratelimit` / `backendtrafficpolicy superdl-svc-ratelimit` / `backendtrafficpolicy superdl-app-ratelimit` / `clienttrafficpolicy superdl-gateway`, all nine with `status.ancestors[].conditions` `Accepted=True` (a wrong `sectionName` raises no error and is visible only here)
- [ ] **The console domain's `/api/v1` reaches the API through Envoy**: `curl -sI https://console.<domain>/api/v1/catalog/skus` answers with an `x-request-id` header and the `superdl-web` nginx access log has no such line; `curl -sI https://console.<domain>/docs` and `/api/admin/v1/…` answer 404 (`superdl-edge-deny`); more than 100 requests in one second to the console domain's `/api/v1` from one client produce a 429, more than 20 to `/api/v1/webhooks/…` and more than 120 to the admin domain likewise
- [ ] **Every layer in front of the entry is registered**: after calling `/api/v1/…` over the real public chain, `audit_log.ip` and the API log `client_ip` are the user's real egress IP, not a proxy or NAT address; otherwise register the layer in the Caddyfile (`trusted_proxies` or the PROXY protocol listener wrapper) and check that `numTrustedHops` in the `ClientTrafficPolicy` is 1 and the ConfigMap `FORWARDED_ALLOW_IPS` is the Pod range
- [ ] `curl -I https://<domain>` on each platform domain shows a certificate for exactly that hostname; `curl -I http://<domain>` returns 308
- [ ] **The source IP reaches the gateway**: a machine outside the allow-list range hitting `admin.<domain>` gets 403, inside the range works. On failure check whether `kubectl -n superdl get svc superdl-caddy -o jsonpath='{.spec.externalTrafficPolicy}'` is still `Local` and whether a layer in front of the entry is unregistered
- [ ] **The gateway accepts the entry only**: from a Pod outside `superdl-caddy` (for example `kubectl -n monitoring run probe --rm -it --image=curlimages/curl --restart=Never -- curl -m 5 -sI -H 'Host: admin.<domain>' -H 'X-Forwarded-For: <an allow-listed address>' http://superdl-gateway.envoy-gateway-system:8080/`) the connection times out (`CiliumClusterwideNetworkPolicy superdl-gateway-from-entry`)
- [ ] Per-source-IP rate limiting works: from one client `for i in $(seq 30); do curl -s -o /dev/null -w '%{http_code} ' https://<api domain>/readyz; done` shows 429; **a second machine hitting at the same time is unaffected**. Local rate limiting counts per Envoy instance; with 2 replicas the global cap is about the configured value × replicas
- [ ] **Jupyter long connections survive 5 minutes**: open an instance's JupyterLab, run a cell with >6 minutes of no output without touching the page, the kernel must not disconnect (without `streamIdleTimeout` EG cuts WebSocket/SSE after 5 minutes by default)
- [ ] Tenant routes attach across namespaces: `kubectl -n tenant-<uuid> get httproute <instance uuid> -o yaml` shows `status.parents[].conditions` `Accepted=True`; the route disappears with the instance (`kubectl get httproute -A -l superdl.io/managed=true` has no orphans)
- [ ] **Route scale and memory**: create as many HTTPRoutes as the target instances per machine, record the RSS of the Envoy data plane and the envoy-gateway control plane, and size the `EnvoyProxy` memory limit or the hard cap of instances per machine from it. Measurement recorded here: ____
- [ ] Data plane rolls without dropping traffic: restart the EG-generated Envoy Deployment under `envoy-gateway-system`, then the Deployment `superdl-caddy`; external `/readyz` polling shows no 5xx meanwhile (2 replicas each + `minAvailable: 1`, Envoy `shutdown.drainTimeout: 60s`, the entry's `grace_period`)
- [ ] Envoy Pods land on nodes with `node-restriction.kubernetes.io/superdl-infra=true` and are not blocked by the admission policies (the exemption list in `admission/tenant-restrictions.yaml` includes `envoy-gateway-system`; the denial message appears only in the EG controller log)

### J-1. Service instance endpoints (`svc` listener)

- [ ] **The endpoint has its own certificate**: `openssl s_client -connect svc-<slug>.<instance suffix>:443 -servername svc-<slug>.<instance suffix> </dev/null 2>/dev/null | openssl x509 -noout -ext subjectAltName` names exactly that hostname. A failing handshake: [tls-entry.md](./tls-entry.md#issue)
- [ ] **A valid key passes**: `curl -H 'Authorization: Bearer <plaintext key>' https://svc-<slug>.<instance suffix>/<the container's own path>` returns the container's real response; `-H 'X-API-Key: <plaintext key>'` must pass as well (only Bearer passing means `headersToExtAuth` is missing `x-api-key`)
- [ ] **Invalid / revoked / another user's keys all answer 401** with the platform's unified error body; the auth service's 4xx responses pass through to the public network as-is, confirm the response has no stack trace, internal hostname or `Set-Cookie`
- [ ] **No key must answer 401**; an endpoint with `require_api_key=false` answers 200 without a key (create one endpoint of each kind and hit each once)
- [ ] **A dead control plane answers 503, not 403**: temporarily `kubectl -n superdl scale deploy/superdl-api --replicas=0` (restore right after the check); hitting the endpoint must answer **503**; a 403 means `statusOnError` is missing
- [ ] **The auth callback is not blocked by the edge guard**: after restoring the previous item the endpoint answers 200 at once; a lingering 503 means checking the `superdl-api` log for a 404 on `/api/internal/v1/endpoint-auth` (`headersToExtAuth` containing `x-forwarded-for` triggers the 404 guard in `app/core/edge_guard.py`)
- [ ] **Platform-injected headers cannot be forged**: a client sending `-H 'x-superdl-endpoint: forged' -H 'x-superdl-key-id: 999'` to the endpoint; the container must receive the real values from the auth service (`headersToBackend` override semantics)
- [ ] **Endpoint-level rate limiting works and endpoints are independent**: on one endpoint `for i in $(seq 40); do curl -s -o /dev/null -w '%{http_code} ' -H 'Authorization: Bearer <key>' https://svc-<slug>.<instance suffix>/; done` shows 429; **hitting another endpoint at the same time is unaffected**. Local rate limiting counts per Envoy instance; with 2 replicas the per-endpoint cap is about 20/s × 2
- [ ] **Instances are not caught by the auth**: instance Jupyter on `app` still works by token (`superdl-svc-extauth` attached to `app` by mistake, or an entry that sends instance hostnames to port 8081, makes every Jupyter 401/503); a service endpoint sent to 8080 by mistake answers without its key
- [ ] Service endpoint routes attach across namespaces: in `kubectl -n tenant-<uuid> get httproute -o yaml` the service endpoint route shows `status.parents[].conditions` `Accepted=True`

## I-1. Instance rights and tenant network (shared and CPU pools)

Two instances of one account and one of another account; commands run inside an instance.

- [ ] Rights: `apt update && apt install -y sudo iputils-ping numactl libcap2-bin` and `chown nobody /tmp` succeed; `capsh --print` shows the sixteen capabilities of `TENANT_CAPABILITIES` and no `cap_sys_admin` / `cap_net_admin`; `numactl --membind=0 true` succeeds; `py-spy dump --pid <pid>` (or `gdb -p`) attaches to another process of the instance
- [ ] Still refused: `mount -t tmpfs none /mnt`, `ip link add dummy0 type dummy`, `unshare -U true`
- [ ] Ceilings: `df -h /dev/shm` shows the instance memory; `cat /sys/fs/cgroup/pids.max` is 32768; `ulimit -l` is `unlimited` (nodes joined earlier get both drop-ins rewritten and their agent restarted first)
- [ ] Same account: the two instances reach each other on the internal address shown in the console, SSH and an arbitrary TCP and UDP port, across two nodes; the other account's instance is unreachable on every port
- [ ] Outbound: `ping 1.1.1.1`, a UDP service on a high port, and TCP 3306 / 5432 / 587 to a public host connect; TCP 25 does not
- [ ] Closed: every node address (`nc -zv <node> 10250`, 6443, the node's public address included), the platform database, 169.254.169.254 and private ranges; `kubectl -n kube-system exec ds/cilium -- hubble observe --verdict DROPPED --from-pod <ns>/<pod>` names `Policy denied by denylist` for the node attempts
- [ ] Forged source: a raw packet with another source address (`scapy`, `hping3 -a`) shows as `Invalid source ip` in `cilium-dbg monitor --type drop` and never leaves the node
- [ ] Node-opened connections still work with the node deny in place: SSH through the NodePort from outside, startup and readiness probes of a service instance

## L. Public IPs (dedicated pool)

One bind address mapped to a public address by the site, one dedicated instance with the address bound and restarted since; `<node>` is the instance's node.

- [ ] Pool: `kubectl get ciliumpodippools` lists `default` and `pubip-<a-b-c-d>`; `kubectl get ciliumnode <node> -o jsonpath='{.spec.ipam.pools.allocated}'` names the `/32` under the pool of the address
- [ ] Pod: `kubectl -n <tenant ns> get pod <instance> -o wide` shows the bind address as the Pod's address; inside the instance (a Kata guest) `ip -4 addr` shows the same address
- [ ] Agent: `kubectl -n superdl-pubip get pods -o wide` shows one Running agent per dedicated-pool node; `kubectl -n superdl-pubip get configmap desired -o yaml` lists the bind address under `<node>`; on the node `ip neigh show proxy` holds it on the uplink
- [ ] ARP: on the gateway or another host of the node network the neighbour entry of the bind address is `<node>`'s hardware address
- [ ] In, from the Internet: `ssh root@<public address>` logs in to the instance and `who` shows the client's own address; a UDP service on a high port answers; a listener on each blocked port (53, 80, 443, 445, 8080, 8443 by default) times out
- [ ] Out, inside the instance: `curl -s https://ifconfig.me` prints the public address; a UDP exchange with a public host (`dig @1.1.1.1 example.com`) answers
- [ ] The node is not exposed: from the Internet `nc -zv <public address> 10250` and the node's sshd port time out (unless the instance listens there itself) while `ping <public address>` answers
- [ ] The account's other instances reach the instance on the bind address; the instance's port mappings and its SSH node port still work
- [ ] Stop and start the instance: after it runs again (on any node of the pool) both directions work without operator action, `desired` names the node it runs on and the old node's `ip neigh show proxy` no longer lists the address
- [ ] Release by an operator: the instance restarts, comes back with an ordinary Pod address and leaves with its node's address; the address is `released` in the admin console and the policy `pubip-<instance>` is gone
- [ ] Agent away: `kubectl -n superdl-pubip rollout restart daemonset/superdl-pubip-agent` interrupts neither an open SSH session on the public address nor a running download

## K. Release checklist (every release)

- [ ] **CSP and third-party SDK domains**: with the configured `captcha_provider` (turnstile or aliyun) walk the full register / login / password reset chain with no CSP violation in the browser console; new domains first go through `Content-Security-Policy-Report-Only` until clean, then enforce (see `deploy/app/security-headers-web-csp.conf`)
- [ ] The admin site's response headers contain `X-Robots-Tag: noindex, nofollow`; the web site's CSP contains `challenges.cloudflare.com` as well as `o.alicdn.com` and `*.captcha-open.aliyuncs.com`
- [ ] Billing database PITR: managed PG confirmed on (set `SUPERDL_MANAGED_PG_PITR_ACK`), or the cnpg tier enabled with preflight all green (see `preflight.sh`)
- [ ] **No certificate Secret is left in the namespace**: `kubectl -n superdl get secret -o name | grep -- '-tls$'` prints nothing (certificates live on the entry's volume)
