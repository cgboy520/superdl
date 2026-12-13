# Public IP address agent

A public IP bound to a dedicated instance reaches the cluster as a **bind address**: an address of the node network that the site maps one-to-one to the public one (or the public address itself where the site routes it to the nodes). The node running the instance must hold that address, because Cilium's egress gateway only uses addresses present on a node device. This directory is the node agent that holds them, its manifest and its tests; the platform side is in [docs/reference/publicip.md](../../docs/reference/publicip.md).

```
Dockerfile                 Alpine + iproute2 / nftables / python3
agent/pubip_agent/         the agent (stdlib only): desired state, node network, API calls, loop
agent.yaml                 namespace, ConfigMaps, RBAC and the DaemonSet (dedicated-pool nodes)
tests/test_*.py            unit tests (unittest)
tests/admission.sh         RBAC and admission surface by server-side dry-run (runs in CI)
tests/integration.sh       local end-to-end run on kind with Cilium
tests/egress-policy-crd.yaml  stand-in CRD for clusters without Cilium (CI)
```

## Runtime contract

| Item          | Value                                                                                                                                                                                                 |
| ------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Desired state | ConfigMap `desired` of the agent's namespace: key = node name, value = comma-separated IPv4 addresses. Read every 2 s. An unreadable ConfigMap or a damaged value keeps the last good state          |
| Addresses     | `/32` on the dummy device `sdl-pubip`, exactly the desired set; a node without a key holds none. An address the node already has on another device is skipped and logged, never guarded           |
| Guard         | nftables table `inet superdl_pubip`, replaced atomically: on the input hook everything addressed to a bind address is dropped except ICMP echo requests. Loaded before an address is added, re-checked every 30 s |
| Announcement  | gratuitous ARP (request and reply form) on the device of the default route: three times for a new address, every 60 s for all                                                                         |
| Report        | ConfigMap `applied`: key = node name, value = `<boot id>=<addresses>`, patched on change and every 60 s. The boot id is the node's `status.nodeInfo.bootID`; a value from an earlier boot is stale    |
| Process       | `tini` → `python3 -m pubip_agent`, uid 0, host network. SIGTERM exits and **leaves addresses and guard in place**: traffic does not depend on a running agent                                         |
| Capabilities  | `drop: [ALL]`, add `NET_ADMIN`, `NET_RAW`; `allowPrivilegeEscalation: false`, read-only root, seccomp `RuntimeDefault`; writable `emptyDir` on `/run/pubip`                                           |
| API access    | `get` on ConfigMap `desired`, `patch` on ConfigMap `applied`; nothing else                                                                                                                            |
| Liveness      | `python3 -m pubip_agent alive`: the loop completed a round within 60 s                                                                                                                                |
| Environment   | `NODE_NAME`, `POD_NAMESPACE` (downward API)                                                                                                                                                           |
| Logs          | stdout, prefixed `pubip:`; a failure is logged when it starts or changes and when it ends                                                                                                             |

Service ports of a bound address and replies to the instance's outbound connections are translated by Cilium before the input hook, so the guard only meets traffic for ports the tenant did not open; without it that traffic would reach the node's own listeners.

Nodes need the `dummy` and `nf_tables` modules.

## Gates

```bash
python3 -m unittest discover -s deploy/pubip/tests -p 'test_*.py'
apps/api/.venv/bin/ruff format --check deploy/pubip && apps/api/.venv/bin/ruff check deploy/pubip
shellcheck deploy/pubip/tests/admission.sh deploy/pubip/tests/integration.sh
docker build -t superdl-pubip:dev deploy/pubip && bash deploy/pubip/tests/integration.sh
```

The integration run creates a three-node kind cluster with Cilium (chart version from `deploy/cluster/helmfile.yaml.gotmpl`, values from `deploy/cluster/values/cilium.yaml`), applies the RBAC, the admission policies, `cilium-policies.yaml` and `agent.yaml`, and writes one binding's objects as `superdl-tenant-mgr` for an instance under a tenant-shaped NetworkPolicy. It checks: inbound TCP / UDP keep the client address, outbound TCP / UDP leave with the bind address, the node's own listeners answer on it neither to the outside nor to the instance, ping does, the uplink learns the right node; then the same after the instance moved to the other node, and with the agent removed and its guard table flushed. Run it after changing the agent, `agent.yaml`, the Cilium chart version or its values.

`tests/admission.sh` runs against the current kubectl context (a cluster carrying `deploy/app/k8s/01-rbac.yaml` and the admission policies) and is part of the CI kind job.

## Build and install

```bash
docker build -t <registry>/<project>/superdl-pubip:<tag> deploy/pubip
docker push <registry>/<project>/superdl-pubip:<tag>
```

Put the pushed digest into the `image:` line of `agent.yaml` (`<registry>/<project>/superdl-pubip@sha256:…`; admission refuses anything else in `superdl-pubip`) and `kubectl apply -f deploy/pubip/agent.yaml`. A private registry project needs the pull Secret `superdl-registry-pull` in `superdl-pubip`. The two ConfigMaps ship without data, so re-applying the file on an image change leaves the addresses alone.

Order on a cluster: admission policies and `deploy/app/k8s/01-rbac.yaml` → Cilium with `egressGateway.enabled` → this manifest.
