# Cluster deployment: the full and light paths

Pick a tier: **full** = RKE2 multi-machine production with every pool available (kata / mig / hami, plus an optional cpu pool);
**light** = k3s single-machine / small-scale validation and lightweight operation with the same component set as full (Cilium as CNI, the kata / mig pools usable alike); the only differences are the overrides in `values/light/`.
The distribution is detected by the platform (visible on the admin "Cluster" page); the business side declares nothing.

**The cpu pool is the pool of GPU-less machines**: it carries no GPU components and serves pure CPU instances only (`tier=cpu`); without GPU-less servers CPU specs can also sit on the hami pool, capped per node by the policy `gpu_node_cpu_instance_vcpu_cap` (0 = not allowed). Details in `docs/reference/nodes.md` and `docs/reference/catalog.md`.

Chart versions are pinned in `helmfile.yaml.gotmpl`; the K8s version is pinned to v1.36.7 (ansible `rke2_version` / `k3s_version`, inside Cilium's supported range); the real-hardware validation checklist was verified against v1.36.x; upgrades go through change review.
The Gateway API CRDs are managed in one place by `gateway-api-crds.sh`; the channel is fixed at first install, read the "North-south entry" section before installing.

## Preflight (both tiers)

helm creates no Secrets; create them first, then run `./preflight.sh <full|light>` (read-only, lists everything missing):

```bash
kubectl create ns monitoring --dry-run=client -o yaml | kubectl apply -f -
kubectl -n monitoring create secret generic superdl-alert-token --from-literal=token=<same value as SUPERDL_ALERTMANAGER_TOKEN>
kubectl -n monitoring create secret generic superdl-smtp-password --from-literal=password=<SMTP password>
kubectl -n monitoring create secret generic superdl-metrics-token --from-literal=token=<same value as SUPERDL_METRICS_TOKEN>
kubectl -n monitoring create secret generic grafana-admin \
  --from-literal=admin-user=admin --from-literal=admin-password=<password>
```

Both tiers need `superdl/superdl-caddy-acme` (the ZeroSSL external account binding of the TLS entry) and the CephFS volume `superdl-caddy`, see `runbooks/tls-entry.md`. `grafana-admin` is needed by the full tier only; light turns Grafana off.

With cnpg enabled, also pre-create `cnpg-backup-s3` in the `superdl` namespace with the keys `ACCESS_KEY_ID` and `ACCESS_SECRET_KEY`, and replace the object storage placeholders in `values/cnpg-cluster.yaml`. Feed credentials from files with restricted permissions, not on the command line.

The monitoring stack's RBAC is narrowed in two places: `values/` (alloy `rbac.rules` keeps only read on pods / pods/log / namespaces / services / endpoints / nodes; `alloy-events` reads events only; loki turns the ruler sidecar off and mounts no token; kps sets `global.rbac.create=false` and removes the secrets collector from kube-state-metrics) and `monitoring-rbac.yaml` (the hand-written RBAC of prometheus-operator / Prometheus / the admission Job; the operator's configmaps / secrets are a Role in the `monitoring` ns only; shipped by the kube-prometheus-stack release presync). ServiceMonitors / PodMonitors that reference credentials always live in the `monitoring` ns (`../app/k8s/08-monitoring.yaml`, Bearer from the `superdl-metrics-token` above). The invariant "no SA outside monitoring can read secrets" is guarded three times: the CI `monitoring-rbac` job (helm render assertion), the kind smoke's `auth can-i`, and `./preflight.sh`.

Check before storage and monitoring changes:

- Tenant storage is the external Ceph cluster: fill `values/ceph-csi-cephfs.yaml` (fsid + monitors), give every node a route to the Ceph public network (monitors 3300 / 6789, OSD / MDS 6800-7300) and the `ceph` kernel module, create the platform's uploads volume and set the storage group in the admin console — `runbooks/ceph-storage.md`.
- Platform components keep TopoLVM volumes on the nodes labelled `superdl.io/infra-storage=true`, which carry the VG `superdl-infra` (`runbooks/ceph-storage.md` section 1); GPU nodes need neither.
- Before changing Prometheus storage parameters, delete the StatefulSet `prometheus-kube-prometheus-stack-prometheus` in `monitoring` with `--cascade=orphan` (keeping Pods/PVCs), then rebuild the StatefulSet through `./apply.sh <full|light>`.
- Alert routing (`values/kps.yaml`): the `Watchdog` goes to the platform webhook every 5 minutes as the delivery heartbeat; severity `none` / `info` is dropped; `critical` goes to external SMTP and on to the webhook; every other severity goes to the webhook, with resolves. A critical alert hides the warning of the same name and namespace; a node that is NotReady or unreachable hides the DaemonSet / Pod / kubelet / target alerts it causes outside the `superdl` namespace. The default kube rules leave `tenant-*` namespaces out, and `KubeCPUOvercommit` / `KubeMemoryOvercommit` are disabled. Rule list and counts: `docs/reference/observability.md`.
- Critical alerts use two channels by default: the platform webhook + external SMTP. An optional third channel is given as commented examples in `values/kps.yaml` (Slack incoming webhook / PagerDuty Events v2 / DingTalk group robot); to enable one, uncomment the matching route, receiver and `alertmanagerSpec.secrets` and create the Secret; DingTalk additionally needs the `prometheus-webhook-dingtalk` sidecar configured under `alertmanager.alertmanagerSpec.containers` with a fixed image version, profile `oncall`, and the robot credential referencing the `token` key of `monitoring/superdl-dingtalk-token`. When robot signing is on, also configure the signing parameters and Secret supported by the converter.

## Order with an application release

When one change touches both the application and this directory (alert rules, routing, the log path), release the application first (`scripts/release.sh`, see `../README.md`), then run `./preflight.sh <full|light> && ./apply.sh <full|light>`: the per-component `WorkerDown` rule reads the `component` label only the new workers export.

Between the two steps the admin status page reads:

- overall `unknown` until the first health sweep has run (about a minute after the `core` worker starts);
- `obs.alert_delivery` `unknown` until the first `Watchdog` arrives through the new route;
- runtime logs `unreachable` until `loki-access` in `monitoring-netpol.yaml` admits the API (applied by the Loki release presync; with no release diff apply it by hand: `kubectl apply -f monitoring-netpol.yaml`);
- the cluster-events source empty until the `alloy-events` release runs.

## North-south entry: the TLS entry, Envoy Gateway and the Gateway API CRDs (both tiers, read before the first install)

The only north-south entry is Caddy (`../app/k8s/05-caddy.yaml`, LoadBalancer 80/443): it terminates TLS with one certificate per hostname and hands plain HTTP to Gateway API + Envoy Gateway, which is ClusterIP and keeps the routes and policies. Prerequisites, issuance and troubleshooting of the entry are in `runbooks/tls-entry.md`. The EG control plane and the Envoy data plane share `envoy-gateway-system` (Gateway Namespace Mode is off); everywhere the entry is recognised by namespace name (NetworkPolicy sources, the exemption list in `admission/tenant-restrictions.yaml`) uses that ns.

**The CRDs are managed in one place by `./gateway-api-crds.sh`** (`crds.enabled=false` on the helmfile side); the script wraps `helm template | kubectl apply --server-side`. No manual run is needed at first install: `./apply.sh` runs it automatically through the envoy-gateway release presync hook.

> **The channel is a one-shot choice.** The Gateway API CRDs must be installed from the **experimental** channel; once installed as standard they cannot be switched (the only way out is deleting every Gateway API CRD and reinstalling, which deletes all Gateways/HTTPRoutes with them). The script carries a gate (a channel mismatch stops it), `./preflight.sh` re-checks channel=experimental and bundle-version=v1.6.1.
> k3s traefik must be **disabled at install time** (`k3s/server-config.yaml` has it), not "enabled first, disabled later".

**Upgrading Envoy Gateway**: change the version in `helmfile.yaml.gotmpl`, `gateway-api-crds.sh` and `scripts/check-gateway-manifests.py` together, then **upgrade the CRDs first with `./gateway-api-crds.sh`, the control plane second with `./apply.sh <full|light> -l name=envoy-gateway`**.

The entry's **configuration** is `../app/k8s/04-gateway.yaml` (GatewayClass / 5 listeners / 7 routes / 9 policies; the data-plane Envoy replicas and resources are in its `EnvoyProxy`); `values/envoy-gateway.yaml` here manages the **control plane** only. Users reach the console domain, where `/api/v1` goes to the API directly through the HTTPRoute `superdl-console-api`; the client address is the single `X-Forwarded-For` value the TLS entry sets (`ClientTrafficPolicy` `numTrustedHops: 1`, ConfigMap `FORWARDED_ALLOW_IPS` = the Pod range), and a layer in front of the entry is registered in its Caddyfile, see `docs/architecture.md` "The real public path".

**Light tier single machine**: tenant Jupyter is one HTTPRoute per instance; give the `EnvoyProxy` enough memory limit or set a hard cap on instances per machine, sized after a real load test.

**Light tier monitoring** is sized for a server with a few nodes: Prometheus 1Gi (`values/light/kps-light.yaml`), Loki 512Mi (`values/light/loki-light.yaml`), 256Mi per log collector (`values/alloy.yaml`). Series and log volume grow with nodes and Pods; a cluster of tens of nodes raises these limits, or the three are killed for memory and instance logs and metrics go missing.

## Path A: full (RKE2 production)

1. **server nodes** (install baseline in `../ansible/`):
   ```bash
   curl -sfL https://get.rke2.io | INSTALL_RKE2_VERSION=v1.36.7+rke2r1 sh -
   # Mainland China: curl -sfL https://rancher-mirror.rancher.cn/rke2/install.sh | INSTALL_RKE2_MIRROR=cn INSTALL_RKE2_VERSION=v1.36.7+rke2r1 sh -
   cp rke2/audit-policy.yaml /etc/rancher/rke2/audit-policy.yaml
   cp rke2/server-config.yaml /etc/rancher/rke2/config.yaml
   systemctl enable --now rke2-server
   ```
   **Control-plane HA (mandatory for public production)**: 3 servers with stacked etcd + a control-plane VIP (kube-vip / keepalived / cloud SLB, any one). When ansible has `api_vip` + `server_ips` (odd count ≥3) in `group_vars/servers.yml` it appends `tls-san` automatically. For manual deployment add the same `tls-san` list to every server's config.yaml, containing the VIP, every server IP and any server hostname used to reach the API; a single server may omit it.
   Joining servers 2/3: config.yaml is the same rendered artifact as the first, plus `rke2/server-join-config.yaml` at `/etc/rancher/rke2/config.yaml.d/50-join.yaml` (server pointing at VIP:9345 + server token; never on the first server).
   A single server can go live before the VIP is ready; before growing to 3: complete tls-san → rolling restart of every server → switch agents / cilium / netpol to the VIP together.
2. **Platform access**: enter under admin "Platform configuration · Cluster access" the server address (HA: `https://<VIP>:9345`, single server: that machine's IP) and the **agent token** (the `agent-token` value in server-config.yaml); **never** enter `/var/lib/rancher/rke2/server/node-token` (see "Server token and agent token").
   The GPU nodes' registries.yaml is generated by the platform from "Platform configuration · Image registry"; server nodes receive `rke2/registries.yaml` from ansible.
3. **Components**: `./preflight.sh full && ./apply.sh full` (includes Loki/Alloy, see `runbooks/loki-logging.md`; the presync runs `./gateway-api-crds.sh` first).
   The admission policies need no manual apply: the three policies in `admission/tenant-restrictions.yaml` are applied and read back by `apply.sh` before helmfile, all `Deny` with no Audit observation period; `apply.sh` also deletes every other policy and binding named `superdl-*`, since one the file no longer ships keeps denying what the platform writes; `preflight.sh` and `scripts/release.sh` each assert once more that the three Bindings exist and `validationActions` contains Deny. `deploy/app/tests/access.sh` checks against a live cluster what each platform service account may do and what the policies admit and refuse (dry-run only). The policies are changed by `kubectl apply` in place and never deleted: an API server that sees `superdl-node-registration` deleted and created again keeps reading the removed-node list as it stood at the deletion, admitting nodes removed later, until it is restarted (observed on Kubernetes v1.36); after such a deletion restart every API server.
4. **Image registry (Harbor)**: the authoritative source of platform images and tenant instance images; image references are always Harbor fully qualified names.
   Harbor side: create the platform project (default `superdl`), a robot account with Pull + List Repository only, and optionally proxy cache projects for Docker Hub etc. (set public). Enter address / project / robot / self-signed CA / proxy mappings under admin "Platform configuration · Image registry" and "Test connection". Pull credentials never land on nodes: at first install create `superdl-registry-pull` by hand per `../README.md` "Production release flow"; once the robot is entered in the configuration centre the worker overwrites the Secret of that name by fingerprint and manages it in every tenant ns; the server nodes' `registries.yaml` comes from ansible. Image release and credential rotation SOP: `runbooks/image-prewarm.md`.
5. **GPU nodes**: admin "Nodes · Add" generates a one-shot command; running it on the node installs the driver and registries and joins the cluster; the platform then applies the pool label and the GPU Operator placement labels.
   **Install gpu-operator before adding nodes**; if the order is reversed, apply the labels once more.
   No label is applied by hand: MIG partitioning is set by the platform too, see [MIG layout](#mig-layout).
6. Validate: `runbooks/cluster-validation.md`.

`apply.sh` is the only apply entry of this directory, in two steps: first `kubectl apply -f admission/tenant-restrictions.yaml` and read back the three Policies and Bindings (cluster-scoped, not in `../app/k8s/kustomization.yaml`), then `helmfile apply` with two switches always on: `HELM_DIFF_USE_UPGRADE_DRY_RUN=true` (helm-diff uses a server-side dry run) and `--skip-diff-on-install`. Do not bypass it with a bare helmfile. A single release: `./apply.sh light -l name=gpu-operator`.

## MIG layout

A shared node whose card model has a MIG profile table joins the `mig` pool. Every card of one model is cut into the same slice across the platform; the slice is chosen when a shared SKU of that model is listed in the admin console (`mig_layouts`, one row per model). The platform then writes `nvidia.com/mig.config=all-<profile>` on each node of the model, gpu-operator's mig-manager applies it and reports through `nvidia.com/mig.config.state`. Rules and invariants are in [`docs/reference/nodes.md`](../../docs/reference/nodes.md).

- The label is written only on nodes without instances. A node still running instances on another layout keeps it until they are released.
- A node sells slices once its state is `success`; until then it shows "pending" in the admin console and its stock is 0.
- Changing a model's slice: unlist the model's shared SKUs, release their instances, then list a SKU with the new slice.

**Alert `NodeMigConfigFailed`** (`nvidia.com/mig.config.state=failed` for 10 minutes). The node sells nothing and the platform does not retry.

```bash
kubectl get node <node> -L nvidia.com/mig.config -L nvidia.com/mig.config.state -L nvidia.com/mig.capable
kubectl -n gpu-operator logs ds/nvidia-mig-manager --tail=100 | grep -i -E "error|fail|<node>"
kubectl get node <node> -o jsonpath='{.status.allocatable}' | tr ',' '\n' | grep nvidia
```

1. Layout name not accepted (`Selected MIG configuration not present in config file` or similar): the profile is not in mig-manager's config for this card. Unlist the SKU, list one whose slice the card supports, and report the model so its row in `core/gpu_models.MIG_PROFILES` is corrected.
2. GPU busy or reset failed: a process outside the platform holds the card. Stop it, or reboot the node; some driver / model combinations need a full reboot to change MIG mode.
3. After the cause is removed, make mig-manager run again by clearing its state: `kubectl label node <node> nvidia.com/mig.config.state-`. This key is outside the platform's allow-list on purpose and needs cluster-admin. The alert clears once the state reads `success`.

## High-speed fabric (optional)

The release `network-operator` (NVIDIA Network Operator: Multus, the CNI plugins, the SR-IOV Network Operator) and the manifests in `fabric/` are off unless the environment file sets `networkOperator: {enabled: true}`; node, switch and platform steps are in [`runbooks/r9-fabric.md`](./runbooks/r9-fabric.md), the platform side in [`docs/reference/fabric.md`](../../docs/reference/fabric.md).

## Platform component placement label

The `nodeSelector` anchor of every platform component (api / 3 workers / frontends / Envoy data plane) is `node-restriction.kubernetes.io/superdl-infra=true`, **applied to the control-plane nodes by `../ansible/site.yml` with admin credentials after install**, not through the distribution's `node-label`. The `node-restriction.kubernetes.io/` prefix is blocked by the NodeRestriction admission plugin (pinned explicitly in the `kube-apiserver-arg` of `rke2/server-config.yaml` and `k3s/server-config.yaml`), so kubelets can neither set nor change it. The platform never writes it: on Node labels it writes only `superdl.io/*`, the pool label key `node-restriction.kubernetes.io/superdl-pool` (same prefix, kubelets cannot set it; the hami / kata-deploy nodeSelectors use it) and the named GPU operand keys (`nvidia.com/gpu.workload.config`, `nvidia.com/gpu.deploy.device-plugin`, which the admin pool switch converges together with the pool label, see [`runbooks/node-type-switch.md`](./runbooks/node-type-switch.md)).

**Redundancy needs ≥2 infra placement nodes**: api / workers (core, cluster) / web / admin / Envoy data plane each run 2 replicas with a `kubernetes.io/hostname` topologySpread of `DoNotSchedule` (the zone dimension stays `ScheduleAnyway`, nodes may have no zone label). With a single infra node both replicas share the machine: schedulable but without redundancy; with two they must split; when one is lost the replacement replica stays Pending until the node returns or is deleted. Pending is the visible signal (`kubectl -n superdl get pods | grep Pending`); do not relax the constraint for it. The single-replica image-ops worker is unaffected.

`preflight.sh` checks three things: NodeRestriction is enabled, at least one node carries the label, and **GPU pool nodes must not carry it**. Manual labelling:

```bash
kubectl label nodes -l node-role.kubernetes.io/control-plane \
  node-restriction.kubernetes.io/superdl-infra=true --overwrite
```

## Server token and agent token: rotation and snapshot custody

- **Separation of duties**: the server token (`/var/lib/rancher/<rke2|k3s>/server/node-token`) stays on the server nodes and in the vault; the agent token (the `agent-token` value of the server config) is entered into the platform database (AES-GCM encrypted) and delivered to the GPU nodes' agent config (0600 root).
- **In both server-config templates `agent-token` is an uncommented `CHANGE_ME_AGENT_TOKEN` placeholder line**, rendered by ansible (the value comes from `group_vars/servers.yml` or `-e`). **Never comment it back out** (commenting it out silently falls back to server token authentication).
- `preflight.sh` checks twice: on the template side the line exists as-is with the value still `CHANGE_ME`; on the cluster side `agent-token` ≠ `/var/lib/rancher/<distro>/server/node-token` and its length is ≥32. Both files exist only on server nodes; when preflight runs elsewhere, verify by hand and record it with `SUPERDL_AGENT_TOKEN_ACK=yes` (same pattern as `SUPERDL_MANAGED_PG_PITR_ACK` / `SUPERDL_LIGHT_INTERNAL_ACK`; the script never echoes token values).
- **Agent token rotation**: change the config on every server → restart the servers one by one (wait for etcd health before the next) → update the platform "Cluster access" configuration. Enrolled nodes are unaffected (after joining they authenticate with client certificates).
- **Server token rotation**: only when a leak is suspected; with many nodes use the two-phase "add the new token, then revoke the old" method from the distribution's documentation.
- **etcd snapshot custody**: `secrets-encryption: true` is on, yet snapshots still contain the whole cluster state and token material: store them encrypted off-site, never only in the server's local `/var/lib/rancher`; snapshot access is audited.

## Path B: light (k3s single machine / small scale)

> **Positioning**: the light tier's control plane is a single point of failure (one server, etcd and workloads on the same machine) and suits internal pilots / demos / development integration only; **it must not be exposed as public production**, which takes path A. The admin "Cluster" page shows a permanent "lightweight cluster" yellow bar on the light tier.

1. **server (may also run workloads)**:
   ```bash
   mkdir -p /etc/rancher/k3s && cp k3s/server-config.yaml /etc/rancher/k3s/config.yaml
   cp rke2/audit-policy.yaml /etc/rancher/k3s/audit-policy.yaml
   curl -sfL https://get.k3s.io | INSTALL_K3S_VERSION=v1.36.7+k3s1 sh -s - server
   # Mainland China: curl -sfL https://rancher-mirror.rancher.cn/k3s/k3s-install.sh | INSTALL_K3S_MIRROR=cn INSTALL_K3S_VERSION=v1.36.7+k3s1 sh -s - server
   ```
   (The config already contains `disable: traefik`, `embedded-registry: true` = Spegel, and `flannel-backend: none` / `disable-network-policy: true` / `disable-kube-proxy: true`: CNI, NetworkPolicy and kube-proxy all belong to Cilium.
   All of these must be **set at install time**: changing them later restarts k3s cluster-wide and recreates every Pod, see "Switching an existing cluster's CNI" below.)
   Then replace `CHANGE_ME_K3S_SERVER_IP` in `values/light/cilium-light.yaml` with the server's own IP (`preflight.sh` catches the placeholder).
2. **Platform access**: as full step 2 (k3s also configures `agent-token`, see k3s/server-config.yaml; never `/var/lib/rancher/k3s/server/node-token`; server address `https://<ip>:6443`).
3. **Components**: `./preflight.sh light && ./apply.sh light` (the presync installs the Gateway API CRDs first; admission policies as in full step 3).

   light installs the same component set as full; the differences are only the overrides in `values/light/`:

   - HAMi pins the k3s scheduler image (key `kubeScheduler.image.tag`, change it when upgrading k3s) + `devices.nvidia.runtimeClassName=nvidia`; the chart default `nvidiaNodeSelector: {gpu: "on"}` is removed with `null`.
   - gpu-operator turns the toolkit off (the host toolkit is installed by node-join, k3s detects it and generates the RuntimeClass nvidia itself). `nvidia.com/gpu.count` is provided by the GFD bundled with gpu-operator.
   - kps / Loki trimmed (Prometheus keeps 15 days capped at 4GB; the kube-scheduler, kube-controller-manager, etcd and kube-proxy monitors are off; with tight disks the log stack can be turned off in `environments/light.yaml`, which also takes the admin runtime-log page offline); releases with ServiceMonitors enabled must `needs: [monitoring/kube-prometheus-stack]`.
   - Envoy Gateway control plane down to 1 replica with the PDB off.
   - Cilium installs alike and takes over kube-proxy; `values/light/cilium-light.yaml` overrides only `k8sServiceHost` (the server's real IP) and turns `l2announcements` off; the north-south LoadBalancer still belongs to k3s ServiceLB, pinned to the server by the node label `svccontroller.k3s.cattle.io/enablelb=true` (applied by `../ansible/site.yml`; without it every agent that joins also runs a svclb Pod for 80/443). An existing server gets it by hand: `kubectl label nodes -l node-role.kubernetes.io/control-plane svccontroller.k3s.cattle.io/enablelb=true --overwrite`.
   - **TopoLVM must be on** for the platform components (the server carries the VG `superdl-infra` and the label `superdl.io/infra-storage=true`); **ceph-csi must be on** (tenant disks on the external Ceph cluster, `values/ceph-csi-cephfs.yaml`).

### Cilium notes

Pod addresses come from Cilium's multi-pool IPAM (`ipam.mode: multi-pool` in `values/cilium.yaml`, both tiers): every node draws `/24` blocks from the pool `default`, which the operator creates with the range of `cluster-cidr` in the rke2 / k3s `server-config.yaml` (10.42.0.0/16); change both together. A public IP is a single-address pool the platform writes and the bound instance's Pod names (`docs/reference/publicip.md`); none ships here.

**Switching an installed cluster to multi-pool IPAM.** The operator's cluster-pool migration (`enable-cluster-pool-to-multi-pool-migration`) also converts a cluster of `ipam.mode: kubernetes`: every node keeps its Pod range as its block of the pool `default`, Pods keep their addresses and stay connected. Do it before the release that needs it:

1. Switch the configuration and restart the operator only (the chart and values as the `cilium` release of `helmfile.yaml.gotmpl` names them, `--version` its version):

   ```bash
   helm upgrade cilium cilium/cilium -n kube-system --version <version> \
     -f values/cilium.yaml [-f values/light/cilium-light.yaml] \
     --set-string extraConfig.enable-cluster-pool-to-multi-pool-migration=true \
     --set operator.rollOutPods=true --set rollOutCiliumPods=false
   kubectl -n kube-system rollout status deployment/cilium-operator
   ```

2. `kubectl get ciliumpodippools` lists `default`; `kubectl get ciliumnodes -o custom-columns=NODE:.metadata.name,ALLOCATED:.spec.ipam.pools.allocated` shows for every node the range `kubectl get nodes -o custom-columns=NODE:.metadata.name,RANGE:.spec.podCIDR` shows. Go on only when all match.
3. Restart the agents, a node at a time or all at once: `kubectl -n kube-system rollout restart daemonset/cilium`, wait for the rollout.
4. `helmfile -e <full|light> -l name=cilium apply` (drops the migration flag, which only the operator reads), then `kubectl -n kube-system rollout restart deployment/cilium-operator`.
5. Check Pod-to-Pod and Service traffic across nodes, and that a new Pod gets an address inside its node's block.

A node whose block differs from its old range after step 3 cannot reach its old Pods: re-create that node's Pods that are not on the host network (`kubectl delete pod`, their controllers bring them back); a running instance whose Pod is deleted is marked failed (`pod_lost`), so stop instances on such a node first.

**Two Cilium policy semantics must be supplied by `cilium-policies.yaml`** (shipped by the cilium release postsync); when it is missing the symptom is "every component Running but the platform cannot reach the database". The policies of tenant namespaces are written by the platform (`docs/reference/security.md`), none ships here.

- **`ipBlock` does not select nodes.** In Cilium a node is the reserved identity `host` / `remote-node`, independent of its IP. `policyCIDRMatchMode: [nodes]` in `values/cilium.yaml` only lets CIDR selectors cover `remote-node`; the local `host` (the platform database runs on the node host) still has to be allowed by identity.
- **Third-party providers are allowed by FQDN, not CIDR.** `superdl-platform-provider-egress` lets `superdl-api` / `superdl-worker` reach on 443 every fixed host the backend calls: SMS (`dysmsapi.aliyuncs.com`, `api.twilio.com`), email by API (`dm.aliyuncs.com`), CAPTCHA (`challenges.cloudflare.com`, `captcha.cn-shanghai.aliyuncs.com`), identity verification (`cloudauth.cn-shanghai.aliyuncs.com`, `cloudauth.cn-beijing.aliyuncs.com`) the payment channels (`openapi.alipay.com`, `api.mch.weixin.qq.com`, `api.stripe.com`) and the e-invoice services (`sdk.nuonuo.com`, `open.nuonuo.com`, `openapi.baiwang.com`, plus the invoice file domains `*.jss.com.cn`, `*.nuonuo.com`, `*.baiwang.com` by pattern, since each answer names its file host), with the DNS rule that feeds Cilium's DNS proxy (`toFQDNs`). `apps/api/tests/test_egress_allowlist.py` fails when the code calls a host the list lacks. **The mail relay is operator-chosen**: `superdl-platform-smtp-egress` ships with the placeholder `smtp-relay.invalid` (no mail leaves the cluster); replace it with the `smtp_host` platform setting, and the ports when `smtp_port` is neither 465 nor 587, before switching `email_provider` to `smtp` or turning `email_notify_enabled` on. Object storage, the registry and the database stay CIDR rules in `../app/k8s/09-networkpolicy.yaml`.

The node port range is 20000–32767: `service-node-port-range` in the rke2 / k3s `server-config.yaml` and `nodePort.range` in `values/cilium.yaml` carry the same range (SSH and the ports instance owners map; the address the instance wildcard domain resolves to forwards the whole range).

After installing or changing Cilium, test for real: the three platform domains, tenant Jupyter, and a tenant SSH node port **from at least two different nodes**.

4. **GPU nodes**: as full step 5. On a single machine the server host runs the node-join command generated by the admin console directly: the script detects the running local `k3s.service` and takes the server path (no agent install, no server config change; one k3s restart after the first toolkit install; the platform applies the pool label once the node is Ready). The server's `superdl-infra` VG and `superdl.io/infra-storage=true` label come before `./apply.sh light` (runbooks/ceph-storage.md section 1); node-join creates no volume group.
5. Capability boundary: the component surface is not cut down (the kata / mig pools work alike); tier availability depends on **whether the pool has Ready nodes**; a single machine carries a single pool label, so choosing hami leaves no kata/mig pool and listing dedicated whole-card and shared·standard SKUs is blocked by hard validation. Pure CPU specs on the hami pool can be sold on that machine. The admin "Cluster" page keeps the "lightweight cluster" yellow bar and the component health checks.

## Cluster state backup and restore (light / k3s)

`cluster-init: true` in `k3s/server-config.yaml` gives even a single server embedded etcd (a server with an existing SQLite datastore migrates automatically when restarted with this option; run `superdl-k3s-state-backup` once by hand before migrating), and an etcd snapshot lands in `/var/lib/rancher/k3s/server/db/snapshots` every 6 hours (28 kept, local only). Off-host copies are the job of `k3s/state-backup.sh` (installed by `../ansible/site.yml` as `/usr/local/sbin/superdl-k3s-state-backup`, cron `/etc/cron.d/superdl-k3s-state-backup` every 6 hours; a manual install uses the same two paths):

- Packs `server/token`, `server/agent-token`, `server/cred` (including the secrets-encryption key), `server/tls` (CA) and the latest etcd snapshot; while still on SQLite (`server/db/state.db` exists and `server/db/etcd/` does not) it takes an online consistent copy with `sqlite3 .backup` (needs `sqlite3`, exits with an error when missing) and tightens `state.db` to 0600 on the way.
- gpg AES256 (passphrase `/etc/superdl/pg/backup-passphrase`) → `/var/lib/superdl/k3s-state/k3s-state-<host>-<ts>.tar.gz.gpg` (kept locally 14 days) → rsync to the PG mirror host's `k3s/` (`SUPERDL_PG_MIRROR` from `/etc/superdl/pg/backup.env`, key `backup-ssh-key`; the `k3s/` directory must exist under the mirror host's `rrsync -wo` directory). **The mirror host must not be a node that carries tenant workloads.**
- On success writes `superdl_k3s_state_backup_last_success_timestamp_seconds` to `/var/lib/node_exporter/textfile/superdl_k3s_state_backup.prom`; the quarterly drill checklist is in `runbooks/pg-backup-restore.md`.

Without this backup, losing the server machine = losing every Secret (including the configuration master key in `superdl-crypto`: the ciphertexts and KYC digests in the platform database become useless with it), the CA and the tokens; agents cannot re-join, the cluster must be rebuilt and the Secrets reloaded from `../app/secrets.example.yaml`, and every tenant instance and data disk object is recreated.

Restore to a new server (same k3s version, the same `/etc/rancher/k3s/config.yaml` and audit-policy, keeping the original IP; a new IP also requires changing `server:` in the agent configs, `k8sServiceHost` in `values/light/cilium-light.yaml`, DNS and `/etc/hosts`):

```bash
mkdir -p /tmp/k3s-state && gpg --batch --decrypt --passphrase-file /etc/superdl/pg/backup-passphrase k3s-state-<host>-<ts>.tar.gz.gpg | tar -xzf - -C /tmp/k3s-state
curl -sfL https://get.k3s.io | INSTALL_K3S_VERSION=<version from the backup, e.g. v1.36.7+k3s1> INSTALL_K3S_SKIP_START=true sh -s - server   # the exact k3s version the snapshot was taken with; mainland China: rancher-mirror.rancher.cn/k3s/k3s-install.sh with INSTALL_K3S_MIRROR=cn
mkdir -p /var/lib/rancher/k3s/server/db && cp -a /tmp/k3s-state/server/{token,agent-token,cred,tls} /var/lib/rancher/k3s/server/
# etcd: reset from the snapshot (the token must be the one from the backup; the bootstrap data inside the snapshot is decrypted with it); start only after the command finishes
k3s server --cluster-reset --cluster-reset-restore-path=/tmp/k3s-state/server/db/snapshots/<snapshot file>
# SQLite (the backup holds state.db instead of a snapshot): put the database file back
cp -a /tmp/k3s-state/server/db/state.db /var/lib/rancher/k3s/server/db/
systemctl start k3s
rm -rf /tmp/k3s-state
```

Once up: agents reconnect automatically in `kubectl get nodes` (certificates and tokens unchanged); `kubectl delete node <old server name>` (only when the hostname changed); `./preflight.sh light` all green; tenant instances are bare Pods without ownerReference, recreate the lost ones one by one from the admin instance details.
