# High-speed fabric (R9): SOP

Design: R9 in `docs/decisions.md`. Each GPU instance of an enabled account gets one SR-IOV VF of
the storage NIC in its account's VLAN; RDMA runs on the VF only. Shared-tier (container) Pods
only for now; the Kata tier needs the VF cold-plug described in R9.

## Prerequisites per fabric node

1. NIC firmware: `SRIOV_EN=1`, `NUM_OF_VFS=8` (mstconfig; takes effect after a cold boot or
   `mstfwreset`). NIC trust state set before the VFs exist (DSCP trust on the PF).
2. `ib_core netns_mode=0` (RDMA devices exclusive per network namespace; `rdma system` shows
   `netns exclusive`).
3. VFs created on the PF (`echo 8 > /sys/class/net/<pf>/device/sriov_numvfs`). The VFs are
   externally managed: nothing in the cluster creates them, a reboot removes them.
4. PFC stall prevention on the PF: `ethtool --set-tunable <pf> pfc-prevention-tout 100`
   (driver default 8000 ms).
5. Node labels: `superdl.io/fabric=roce` and `network.nvidia.com/operator.mofed.wait=false`.

## Leaf switch ports of fabric nodes (Onyx)

```
vlan <first>-<last>
interface ethernet 1/X switchport mode hybrid
interface ethernet 1/X switchport hybrid allowed-vlan add <first>-<last>
interface ethernet 1/X qos trust L2
interface ethernet 1/X pfc-wd
configuration write
```

The storage VLAN stays untagged. Leaf uplinks and the spine must carry the tenant VLANs before an
account spans leaves. `qos trust L2` puts every tenant packet in the lossless class by its VLAN
priority, whatever DSCP the tenant writes.

## Cluster side

1. `nvidia-network-operator` is exempt from `superdl-global-pod-guard`
   (`admission/tenant-restrictions.yaml`; apply it before the operator).
2. NVIDIA Network Operator (helm chart `nvidia/network-operator`) with: the cluster's own NFD
   (`nfd.enabled=false`), `sriovNetworkOperator.enabled=true`, controllers on the control plane,
   SR-IOV config daemon only on `superdl.io/fabric=roce`, `disableDrain: true`,
   `disablePlugins: [mellanox]` (the operator never writes NIC firmware or drains a node).
3. `NicClusterPolicy`: node agents only on `superdl.io/fabric=roce`; Multus (thin) with
   `"namespaceIsolation": true` and a `globalNamespaces` value naming a namespace that never
   exists; the CNI plugins (static IPAM and tuning come from there).
4. `SriovNetworkNodePolicy`: `externallyManaged: true`, `isRdma: true`, `deviceType: netdevice`,
   PF by name, `resourceName: roce_vf` (resource `nvidia.com/roce_vf`, the default of
   `SUPERDL_FABRIC_VF_RESOURCE`).

## Platform side

- `SUPERDL_FABRIC_ENABLED=true`, optionally `SUPERDL_FABRIC_USER_IDS` (pilot accounts). Other
  `SUPERDL_FABRIC_*` settings: pools (default `hami`), node label, VLAN range (default 2001-3000),
  subnet pool (default 172.24.0.0/14, one /24 per account), VF transmit cap (default 50000 Mbit/s),
  VLAN priority 3, MTU 9000, NCCL traffic class 106 and GID index 3.
- The platform allocates the account's VLAN and /24 on first use, the instance's address on each
  Pod build (kept across stop / start, reclaimed after release), writes the `fabric`
  NetworkAttachmentDefinition in the tenant namespace and pins the Pod to fabric nodes.

## Acceptance

- Inside an instance: `ls /sys/class/infiniband` shows one device, `net1` has the account
  address and MTU 9000, GID index 3 is RoCE v2.
- On the node: `ip link show <pf>` lists the VF with the account VLAN, `qos 3`, `spoof checking
  on`, `trust off` and the cap.
- Two instances of one account on two nodes: NCCL logs `NET/IB : Using [0]mlx5_N:1/RoCE` and
  runs `via NET/IB`; an instance of another account cannot reach their `net1` addresses.
