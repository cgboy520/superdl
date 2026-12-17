# High-speed fabric (R9): SOP

Design: R9 in `docs/decisions.md`. Each GPU instance of an enabled account gets one SR-IOV VF of
the storage NIC in its account's VLAN; RDMA runs on the VF only. Shared tier (containers): the VF
netdev and its RDMA device move into the Pod. Kata tier (VMs): the VF stays on vfio-pci and is
cold-plugged into the VM with the GPUs (section "Kata fabric nodes").

## Prerequisites per fabric node

1. NIC firmware: `SRIOV_EN=1`, `NUM_OF_VFS=8` (`mstconfig -d <bdf> set ...`). A warm reboot does
   not reload the NIC firmware on these ConnectX-4 cards: activate it with `mstfwreset -d <bdf> -l 3
   reset` (NIC reset, storage link down for seconds: idle, cordoned nodes only), then
   `sriov_totalvfs` exists. One pilot host per NIC type first. NIC trust state set before the VFs
   exist (DSCP trust on the PF, done by the host's RoCE setup at boot).
2. `ib_core netns_mode=0` in `/etc/modprobe.d/` **and in the initramfs** (`update-initramfs -u`:
   ib_core loads from the initramfs, a file only on the root disk is ignored). The mode cannot be
   switched at run time while other network namespaces exist (every Kubernetes node), so it takes a
   reboot; `rdma system` then shows `netns exclusive`.
3. PFC stall prevention on the PF (driver default 8000 ms): `ethtool --set-tunable <pf>
   pfc-prevention-tout 100` from a oneshot unit after the RoCE setup and before the Kubernetes agent,
   plus a udev rule on the PF's `add` event (a NIC reset or driver reload drops the value).
4. The VFs are created by the SR-IOV Network Operator at every boot (SriovNetworkNodePolicy with
   `externallyManaged: false`; its `mellanox` plugin stays disabled in SriovOperatorConfig, so it never
   writes NIC firmware, and `disableDrain: true`). A node reboot therefore brings everything back
   without manual steps; verified by rebooting a fabric node.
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

The storage VLAN stays untagged. Leaf uplinks (`interface port-channel 1 switchport mode hybrid` +
`allowed-vlan add`) and the spine port-channels to those leaves must carry the tenant VLANs, so an
account spans leaves; never the trunks towards the management network. Order per node: switch port
first, then the node label (a labelled node whose port drops tagged frames breaks RoCE for the
instances placed there). With `qos trust L2` the switch classifies tenant traffic by its VLAN
priority, which the NIC (PF on DSCP trust) derives from the packet's DSCP: the platform's NCCL
settings (traffic class 106 = DSCP 26 = priority 3) put RDMA in the lossless class; measured
12-16, traffic class 0 went out with priority 0 into the lossy class.

## Cluster side

The release is off by default: set `networkOperator: {enabled: true}` in the environment file
(`../environments/`), put the PF name into `../fabric/roce-vf.yaml` (`CHANGE_ME_FABRIC_PF`) and run
`./apply.sh <full|light> -l name=network-operator`. Its postsync step applies `../fabric/`.

1. NVIDIA Network Operator (release `network-operator`, values `../values/network-operator.yaml`):
   the cluster's own NFD, the SR-IOV Network Operator with its controllers on the control plane,
   the config daemon only on `superdl.io/fabric=roce`, `disableDrain: true` and
   `disablePlugins: [mellanox]` (the operator never writes NIC firmware or drains a node).
2. `../fabric/nic-cluster-policy.yaml`: node agents only on `superdl.io/fabric In [roce, roce-vm]`;
   Multus (thin) delegating to Cilium with `"namespaceIsolation": true` and a `globalNamespaces`
   value naming a namespace that never exists; the CNI plugins (static IPAM and tuning come from
   there).
3. `../fabric/roce-vf.yaml` (SriovNetworkNodePolicy `roce-vf`): `externallyManaged: false`,
   `numVfs: 8`, `isRdma: true`, `deviceType: netdevice`, PF by name, `resourceName: roce_vf`
   (resource `nvidia.com/roce_vf`, the default of `SUPERDL_FABRIC_VF_RESOURCE`), node selector =
   the fabric node label.
4. `../fabric/kata-vf.yaml`: the device plugin of the Kata fabric nodes (next section); it runs
   only where `superdl.io/fabric=roce-vm` is set.

## Kata fabric nodes

The SR-IOV Network Operator stays off these nodes (it would advertise the VFs a second time).

1. NIC firmware as above (`SRIOV_EN=1`, `NUM_OF_VFS=8`, `mstfwreset`; after a live NIC reset run the
   host's RoCE setup again: the reset drops the DSCP trust and PFC settings). No `ib_core` netns mode
   (the VF goes into the VM). IOMMU on; each VF needs its own IOMMU group (a NIC that shares its
   group with the GPUs, as behind some PCIe switches, cannot be used).
2. Host units, made by the site's node script: at boot, before the Kubernetes agent, create 8 VFs
   with `sriov_drivers_autoprobe=0`, give each a fixed admin MAC (the guest's GID table needs the
   netdev MAC to equal the HCA MAC), spoof check on, trust off and a quarantine VLAN that no switch
   port carries (sriov-cni restores this state when a Pod ends), and bind them to vfio-pci; a path
   unit on `/var/run/cdi` that rewrites the Kata VF device plugin's CDI spec
   (`sriov-dp-superdl.io-net-pci-*.yaml`) from the legacy `/dev/vfio/<group>` nodes to the iommufd
   cdev `/dev/vfio/devices/vfioN` each time the plugin writes it; PFC stall prevention as above.
3. Switch port as above (hybrid, tenant VLANs, `qos trust L2`, `pfc-wd`); for a leaf behind another
   leaf, both ends of the link between them carry the tenant VLANs.
4. Cluster: `NicClusterPolicy` node affinity `superdl.io/fabric In [roce, roce-vm]` (Multus and the
   CNI plugins there too) and `../fabric/kata-vf.yaml`: the SR-IOV device plugin in CDI
   mode advertising the vfio-pci VFs as `superdl.io/net-pci` (Kata cold plug looks a device up as
   the CDI id `<resource>=<device id>`, and the plugin's CDI kind is `<prefix>/net-pci`) and the
   sriov-cni binary.
5. Node label `superdl.io/fabric=roce-vm` (switch port first).

## Platform side

- `SUPERDL_FABRIC_ENABLED=true`, optionally `SUPERDL_FABRIC_USER_IDS` (pilot accounts). Other
  `SUPERDL_FABRIC_*` settings: pools (default `hami`), node label, VLAN range (default 2001-3000),
  subnet pool (default 172.24.0.0/14, one /24 per account), VF transmit cap (default 50000 Mbit/s),
  VLAN priority 3, MTU 9000, NCCL traffic class 106 and GID index 3.
- The platform allocates the account's VLAN and /24 with its first instance on the fabric and the
  instance's address on its first Pod build (kept across stop / start), writes the `fabric`
  NetworkAttachmentDefinition in the tenant namespace and pins the Pod to fabric nodes. The
  address is freed once the instance is released; an account with no address left gives up its
  VLAN and its network definitions are deleted ([fabric.md](../../../docs/reference/fabric.md)).
- Kata tier: `kata` in `SUPERDL_FABRIC_POOLS` (needs `SUPERDL_NETGW_IMAGE`). Same account VLAN and
  address pool; the `fabric-vm` NetworkAttachmentDefinition (sriov only: VLAN, priority, spoof
  check, trust and cap on the PF), resource `SUPERDL_FABRIC_VM_VF_RESOURCE` (`superdl.io/net-pci`),
  node label `SUPERDL_FABRIC_VM_NODE_LABEL` (`superdl.io/fabric=roce-vm`), the `fabric-setup` init
  container inside the guest (renames the guest's mlx5 VF `net1`, sets address and MTU) and
  `NCCL_NET_GDR_LEVEL=SYS`. The tenant Pod baseline admits exactly that init container.

## Acceptance

- Inside an instance: `ls /sys/class/infiniband` shows one device, `net1` has the account
  address and MTU 9000, GID index 3 is RoCE v2.
- On the node: `ip link show <pf>` lists the VF with the account VLAN, `qos 3`, `spoof checking
  on`, `trust off` and the cap.
- Two instances of one account on two nodes: NCCL logs `NET/IB : Using [0]mlx5_N:1/RoCE` and
  runs `via NET/IB`; an instance of another account cannot reach their `net1` addresses.
- Kata: the `fabric-setup` log reads `fabric-setup: ethN -> net1 <address> mtu 9000`; in the guest
  `mlx5_0` is ACTIVE and GID 3 is `::ffff:<address>`; on the node the VF of the instance shows the
  account VLAN instead of the quarantine VLAN.
