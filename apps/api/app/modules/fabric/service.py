"""R9 high-speed fabric: an account's VLAN and /24, its instances' addresses, the fabric
attachment of an instance's next Pod (one SR-IOV VF in the account's VLAN, R9 in
docs/decisions.md), and what the patrol gives back."""

import ipaddress
from typing import Any

from sqlalchemy import delete, exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.allocation import lowest_free
from app.core.config import get_settings
from app.core.k8s.base import FabricAttach, FabricNetwork
from app.core.locks import LockKey, xact_lock
from app.core.logging import get_logger
from app.modules.fabric.models import FabricAccount, FabricAddress
from app.modules.orchestrator.queries import unreleased_instance_ids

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


async def _account(session: AsyncSession, user_id: int) -> FabricAccount:
    """The account's slot, allocated on first use: the lowest free VLAN and the /24 it names."""
    row = await session.get(FabricAccount, user_id)
    if row is not None:
        return row
    s = get_settings()
    vlan = await lowest_free(
        session,
        LockKey.FABRIC_VLAN,
        0,
        range(s.fabric_vlan_min, s.fabric_vlan_max + 1),
        select(FabricAccount.vlan),
    )
    if vlan is None:
        raise RuntimeError("fabric VLAN range exhausted")
    row = FabricAccount(user_id=user_id, vlan=vlan, subnet=str(account_subnet(vlan)))
    session.add(row)
    await session.flush()
    logger.info("fabric_account_allocated", user_id=user_id, vlan=vlan, subnet=row.subnet)
    return row


async def _address(session: AsyncSession, instance: Any, account: FabricAccount) -> str:
    """The instance's address in CIDR form: the one it already has, else the lowest free host of
    the account's /24."""
    net = ipaddress.IPv4Network(account.subnet)
    row = await session.get(FabricAddress, instance.id)
    if row is None:
        host = await lowest_free(
            session,
            LockKey.FABRIC_ACCOUNT,
            instance.user_id,
            (str(h) for h in net.hosts()),
            select(FabricAddress.address).where(FabricAddress.user_id == instance.user_id),
        )
        if host is None:
            raise RuntimeError(f"fabric subnet {net} of user {instance.user_id} is full")
        row = FabricAddress(instance_id=instance.id, user_id=instance.user_id, address=host)
        session.add(row)
        await session.flush()
    return f"{row.address}/{net.prefixlen}"


async def free_released(session: AsyncSession) -> int:
    """Delete the addresses of released instances (no commit); returns how many."""
    held = set((await session.scalars(select(FabricAddress.instance_id))).all())
    gone = held - await unreleased_instance_ids(session, held)
    if gone:
        await session.execute(delete(FabricAddress).where(FabricAddress.instance_id.in_(gone)))
    return len(gone)


async def idle_accounts(session: AsyncSession) -> list[int]:
    """Accounts that hold a slot and no address."""
    rows = await session.scalars(
        select(FabricAccount.user_id)
        .where(~exists().where(FabricAddress.user_id == FabricAccount.user_id))
        .order_by(FabricAccount.user_id)
    )
    return list(rows)


async def lock_idle_account(session: AsyncSession, user_id: int) -> FabricAccount | None:
    """The account's slot when it still holds no address, read under the account's lock: no Pod
    of the account can be given the fabric until the transaction ends."""
    await xact_lock(session, LockKey.FABRIC_ACCOUNT, user_id)
    if await session.scalar(
        select(FabricAddress.instance_id).where(FabricAddress.user_id == user_id).limit(1)
    ):
        return None
    return await session.get(FabricAccount, user_id)


async def instance_attach(session: AsyncSession, instance: Any) -> FabricAttach | None:
    """Fabric side of the instance's next Pod: None when it does not qualify; otherwise the
    account slot and the instance address are allocated under the account's lock. The caller
    ensures FabricAttach.network in the namespace and creates the Pod in the same transaction."""
    if not eligible(instance):
        return None
    s = get_settings()
    vm = (instance.spec or {}).get("pool_label") == VM_POOL
    await xact_lock(session, LockKey.FABRIC_ACCOUNT, instance.user_id)
    account = await _account(session, instance.user_id)
    address = await _address(session, instance, account)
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
