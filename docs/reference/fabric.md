# High-speed fabric

One SR-IOV VF of the storage NIC for each GPU instance of an enabled pool, in its account's VLAN; RDMA (RoCE) runs on the VF. The design and its constraints are R9 in [decisions.md](../decisions.md); the node, switch and cluster prerequisites are in the [fabric runbook](../../deploy/cluster/runbooks/r9-fabric.md). The module has no endpoints: the fabric is a deployment setting, and an instance that qualifies gets its VF when its Pod is built.

## Data model

- `fabric_accounts`: `user_id` (PK), `vlan` unique, `subnet` unique (the /24 at index `vlan - fabric_vlan_min` of `fabric_subnet_pool`). The account's slot, held while one of its instances has an address
- `fabric_addresses`: `instance_id` (PK), `user_id`, `address`, UNIQUE(user_id, address). Kept across stop / start, freed once the instance is released

## Contract

| Setting (env)                                                                      | Default                                                | Meaning                                                                 |
| ---------------------------------------------------------------------------------- | ------------------------------------------------------ | ----------------------------------------------------------------------- |
| `SUPERDL_FABRIC_ENABLED`                                                           | `false`                                                | The switch of the feature                                               |
| `SUPERDL_FABRIC_POOLS`                                                             | `hami`                                                 | Pools whose GPU instances get a VF; `kata` needs `SUPERDL_NETGW_IMAGE`  |
| `SUPERDL_FABRIC_USER_IDS`                                                          | empty                                                  | Accounts allowed on the fabric; empty = every account                   |
| `SUPERDL_FABRIC_NODE_LABEL` / `SUPERDL_FABRIC_VM_NODE_LABEL`                       | `superdl.io/fabric=roce` / `superdl.io/fabric=roce-vm` | Fabric nodes of the shared tier / of the Kata tier                      |
| `SUPERDL_FABRIC_VF_RESOURCE` / `SUPERDL_FABRIC_VM_VF_RESOURCE`                     | `nvidia.com/roce_vf` / `superdl.io/net-pci`            | The extended resource a Pod requests for its VF                         |
| `SUPERDL_FABRIC_VLAN_MIN` / `SUPERDL_FABRIC_VLAN_MAX`                              | 2001 / 3000                                            | VLANs handed to accounts                                                |
| `SUPERDL_FABRIC_SUBNET_POOL`                                                       | `172.24.0.0/14`                                        | One /24 per VLAN; must hold as many /24 as the VLAN range               |
| `SUPERDL_FABRIC_VF_MAX_TX_MBPS` / `SUPERDL_FABRIC_VLAN_QOS` / `SUPERDL_FABRIC_MTU` | 50000 / 3 / 9000                                       | Transmit cap, VLAN priority and MTU of a VF                             |
| `SUPERDL_FABRIC_NCCL_IB_TC` / `SUPERDL_FABRIC_NCCL_GID_INDEX`                      | 106 / 3                                                | NCCL settings given to the instance (`NCCL_IB_TC`, `NCCL_IB_GID_INDEX`) |

## Rules and invariants

- **Eligibility** (`service.eligible_for`): the feature is on, the instance has a GPU, its pool is in `SUPERDL_FABRIC_POOLS`, and its account is listed (or the list is empty). An instance that does not qualify is built without a VF.
- **A VF is capacity.** Fabric nodes report their VFs with the node pass, and the allocation ledger counts one per instance on the fabric (`node_allocations.fabric_vf`, [orchestrator.md](./orchestrator.md)): an instance is placed only on a fabric node with a free VF.
- **Allocation** (`service.instance_attach`, called while the instance's Pod is provisioned, in that transaction): under the account's lock (`LockKey.FABRIC_ACCOUNT`, scope = user id) the account gets the lowest free VLAN (`LockKey.FABRIC_VLAN`) with its /24 on first use, and the instance the lowest free host of that /24 on its first Pod; both go through `core/allocation.lowest_free`. An exhausted VLAN range or a full /24 fails the provisioning task, which retries.
- **The cluster side follows in the same transaction**: provisioning writes the account's NetworkAttachmentDefinition into the tenant namespace before the Pod (`fabric`: sriov → tuning → rdma with static IPAM; `fabric-vm` for the Kata tier: sriov alone, the VF is passed into the guest and `fabric-setup` sets address and MTU there), then the Pod with the network annotation, the VF resource, the fabric node label and the NCCL environment.
- **Reclaim** (`fabric_patrol`, 5 min, cluster worker, only while the feature is on): addresses of released instances are deleted; an account left with no address gives up its slot: under the account's lock the patrol reads again that it holds no address, deletes both network definitions from its namespace, then the row. A Pod being provisioned for the account holds the same lock, so it never loses its network; the account's next instance takes the lowest free VLAN again, which need not be the one it had.
- VLANs carry no address or route on the fabric: a VF reaches only the VFs of its own account.

## Objects

| Object                                                   | Where            | Written                       | Removed                            |
| -------------------------------------------------------- | ---------------- | ----------------------------- | ---------------------------------- |
| NetworkAttachmentDefinition `fabric` / `fabric-vm`       | tenant namespace | at every provisioning (apply) | when the account gives up its slot |
| Pod annotation `k8s.v1.cni.cncf.io/networks`, VF request | instance Pod     | with the Pod                  | with the Pod                       |

The cluster worker's access to network definitions is get / create / patch / delete through the tenant binding (`deploy/app/k8s/01-rbac.yaml`).

## Limits

- One VF and one address per instance; 254 addresses per account; as many accounts on the fabric at one time as the VLAN range holds.
- The fabric is not reachable from the tenant network or the Internet, and carries no route to storage, nodes or other accounts.
