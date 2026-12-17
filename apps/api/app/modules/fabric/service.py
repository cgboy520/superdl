"""R9 high-speed fabric: an account's VLAN and /24, its instances' addresses, and the fabric
attachment of an instance's next Pod (one SR-IOV VF in the account's VLAN, R9 in
docs/decisions.md)."""

import ipaddress
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.k8s.base import FabricAttach, FabricNetwork
from app.core.logging import get_logger
from app.modules.fabric.models import FabricAccount, FabricAddress
from app.modules.orchestrator.queries import unreleased_instance_ids_of_user

logger = get_logger(__name__)

#: The pool whose instances are Kata VMs: their VF is passed into the guest (FabricNetwork.vm).
VM_POOL = "kata"


def eligible_for(user_id: int, pool_label: str | None, gpu_count: int) -> bool:
    """A GPU instance of an enabled pool whose account may use the fabric."""
    s = get_settings()
    if not s.fabric_enabled or gpu_count <= 0:
        return False
    if pool_label not in s.parsed_fabric_pools():
        return False
    users = s.parsed_fabric_user_ids()
    return not users or user_id in users


def eligible(instance: Any) -> bool:
    return eligible_for(
        instance.user_id, (instance.spec or {}).get("pool_label"), instance.gpu_count
    )


def account_subnet(vlan: int) -> ipaddress.IPv4Network:
    """The /24 that belongs to `vlan`: index vlan - fabric_vlan_min in fabric_subnet_pool."""
    s = get_settings()
    pool = ipaddress.IPv4Network(s.fabric_subnet_pool)
    index = vlan - s.fabric_vlan_min
    if not 0 <= index < 2 ** (24 - pool.prefixlen):
        raise ValueError(f"vlan {vlan} lies outside the fabric VLAN range")
    return ipaddress.IPv4Network((int(pool.network_address) + index * 256, 24))


async def ensure_account(session: AsyncSession, user_id: int) -> FabricAccount:
    """The account's slot, allocated on first use (lowest free VLAN). A concurrent allocation of
    the same VLAN fails on its unique key and the caller's outbox task retries."""
    row = await session.get(FabricAccount, user_id)
    if row is not None:
        return row
    s = get_settings()
    taken = set((await session.execute(select(FabricAccount.vlan))).scalars())
    vlan = next(
        (v for v in range(s.fabric_vlan_min, s.fabric_vlan_max + 1) if v not in taken), None
    )
    if vlan is None:
        raise RuntimeError("fabric VLAN range exhausted")
    row = FabricAccount(user_id=user_id, vlan=vlan, subnet=str(account_subnet(vlan)))
    session.add(row)
    await session.flush()
    logger.info("fabric_account_allocated", user_id=user_id, vlan=vlan, subnet=row.subnet)
    return row


async def instance_address(session: AsyncSession, instance: Any, account: FabricAccount) -> str:
    """The instance's address in CIDR form: kept from an earlier Pod, else the lowest free host of
    the account's /24 (rows of the account's released instances are reclaimed first)."""
    rows = list(
        (
            await session.execute(
                select(FabricAddress).where(FabricAddress.user_id == instance.user_id)
            )
        ).scalars()
    )
    net = ipaddress.IPv4Network(account.subnet)
    mine = next((r for r in rows if r.instance_id == instance.id), None)
    if mine is not None:
        return f"{mine.address}/{net.prefixlen}"
    live = await unreleased_instance_ids_of_user(session, instance.user_id)
    stale = [r for r in rows if r.instance_id not in live]
    for r in stale:
        await session.delete(r)
    if stale:
        await session.flush()
    used = {r.address for r in rows if r.instance_id in live}
    host = next((h for h in net.hosts() if str(h) not in used), None)
    if host is None:
        raise RuntimeError(f"fabric subnet {net} of user {instance.user_id} is full")
    session.add(FabricAddress(instance_id=instance.id, user_id=instance.user_id, address=str(host)))
    await session.flush()
    return f"{host}/{net.prefixlen}"


async def instance_attach(session: AsyncSession, instance: Any) -> FabricAttach | None:
    """Fabric side of the instance's next Pod: None when it does not qualify; otherwise the
    account slot and the instance address are allocated. The caller ensures
    FabricAttach.network in the namespace before it creates the Pod."""
    if not eligible(instance):
        return None
    s = get_settings()
    vm = (instance.spec or {}).get("pool_label") == VM_POOL
    account = await ensure_account(session, instance.user_id)
    address = await instance_address(session, instance, account)
    network = FabricNetwork(
        namespace=instance.k8s_namespace,
        vlan=account.vlan,
        vlan_qos=s.fabric_vlan_qos,
        max_tx_mbps=s.fabric_vf_max_tx_mbps,
        mtu=s.fabric_mtu,
        vf_resource=s.fabric_vm_vf_resource if vm else s.fabric_vf_resource,
        vm=vm,
    )
    return FabricAttach(
        network=network,
        address=address,
        node_label=s.parsed_fabric_vm_node_label() if vm else s.parsed_fabric_node_label(),
        env={
            "NCCL_IB_HCA": "mlx5",
            "NCCL_IB_GID_INDEX": str(s.fabric_nccl_gid_index),
            "NCCL_IB_TC": str(s.fabric_nccl_ib_tc),
            # the guest hides how far the GPU is from the VF: the NCCL default never uses
            # GPUDirect RDMA there, while in the guest it beats the host-memory path (R9)
            **({"NCCL_NET_GDR_LEVEL": "SYS"} if vm else {}),
        },
        setup_image=s.netgw_image if vm else None,
    )
