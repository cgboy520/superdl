"""Public IPs of dedicated instances: the address pool, bindings and their monthly prepayment.

A binding change and its outbox task (publicip.apply / publicip.release) share one transaction; the
worker converges the cluster (handlers.py, patrol.py). Lock order: instance → wallet → binding.
"""

import ipaddress
from collections.abc import Iterable, Sequence
from datetime import timedelta
from typing import Any, cast
from uuid import uuid4

from sqlalchemy import ColumnElement, exists, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.errors import AppError, ErrorCode, conflict, not_found
from app.core.gpu_adapter import POOL_KATA
from app.core.idempotency import IDEMPOTENCY_WINDOW, find_replay, request_fingerprint
from app.core.k8s.base import PublicIpSpec
from app.core.locks import LockKey
from app.core.logging import get_logger
from app.core.money import as_amount, money_label
from app.core.outbox import OutboxTask, enqueue
from app.core.pagination import RawPage, paginate_by_id
from app.core.patrol import for_each
from app.core.platform_config import get_runtime_config
from app.core.pricing import period_delta
from app.core.servercopy import copy as server_copy
from app.core.timeutil import ensure_utc, now_utc
from app.modules.billing import service as billing_service
from app.modules.notify import service as notify_service
from app.modules.orchestrator import (
    queries as orchestrator_queries,
    statemachine as sm_def,
    transitions as orchestrator_transitions,
)
from app.modules.orchestrator.schemas import WORKLOAD_DEV
from app.modules.publicip.models import (
    BINDING_ACTIVE,
    BINDING_RELEASED,
    BINDING_RELEASING,
    IP_AVAILABLE,
    REASON_ADMIN,
    REASON_INSTANCE,
    REASON_UNPAID,
    REASON_USER,
    PublicIp,
    PublicIpBinding,
)
from app.modules.publicip.schemas import (
    AdminPublicIpBindingOut,
    AdminPublicIpIn,
    AdminPublicIpOut,
    AdminPublicIpPatch,
    BindingState,
    BindingStatus,
    IpStatus,
    PublicIpConfigOut,
    PublicIpOut,
    PublicIpPort,
    PublicIpPortsIn,
)

logger = get_logger(__name__)

APPLY_TASK = "publicip.apply"
RELEASE_TASK = "publicip.release"
PERIOD = "month"
ADMIN_LIST_CAP = 500


def _live() -> ColumnElement[bool]:
    return PublicIpBinding.status != BINDING_RELEASED


def _ports(body: PublicIpPortsIn) -> list[dict[str, Any]]:
    return [p.model_dump() for p in sorted(body.ports, key=lambda p: (p.protocol, p.port))]


def _bump(session: AsyncSession, binding: PublicIpBinding) -> None:
    binding.generation += 1
    enqueue(session, APPLY_TASK, {"binding_id": binding.id})


async def _pool_lock(session: AsyncSession) -> None:
    """One transaction at a time hands out or withdraws addresses: the next one reads the pool
    after this one committed."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(:key)"), {"key": int(LockKey.PUBLIC_IP_POOL)}
    )


def _free_addresses() -> ColumnElement[bool]:
    return (PublicIp.status == IP_AVAILABLE) & ~exists().where(
        PublicIpBinding.public_ip_id == PublicIp.id, _live()
    )


async def public_ip_config(session: AsyncSession) -> PublicIpConfigOut:
    cfg = await get_runtime_config(session)
    total = await session.scalar(select(func.count()).select_from(PublicIp))
    free = await session.scalar(select(func.count()).select_from(PublicIp).where(_free_addresses()))
    return PublicIpConfigOut(
        enabled=bool(total),
        available=free or 0,
        price_month=as_amount(cfg.public_ip_price_month),
        max_per_user=cfg.max_public_ips_per_user,
    )


def binding_state(binding: PublicIpBinding, instance: Any) -> BindingState:
    if binding.status == BINDING_RELEASED:
        return "released"
    if binding.status == BINDING_RELEASING:
        return "releasing"
    if instance.status != sm_def.RUNNING:
        return "standby"
    applied = binding.applied_generation >= binding.generation
    return "in_effect" if applied and binding.applied_node == instance.node_name else "applying"


def _view(binding: PublicIpBinding, instance: Any) -> PublicIpOut:
    return PublicIpOut(
        uuid=binding.uuid,
        address=binding.address,
        instance_uuid=instance.uuid,
        instance_name=instance.name,
        ports=[PublicIpPort(**p) for p in binding.ports],
        state=binding_state(binding, instance),
        paid_through=binding.paid_through,
        created_at=binding.created_at,
    )


async def _instances(session: AsyncSession, bindings: Iterable[PublicIpBinding]) -> dict[int, Any]:
    rows = await orchestrator_queries.instances_by_ids(session, {b.instance_id for b in bindings})
    return {i.id: i for i in rows}


async def binding_view(session: AsyncSession, binding: PublicIpBinding) -> PublicIpOut:
    await session.refresh(binding)
    instance = await orchestrator_queries.instance_by_id(session, binding.instance_id)
    return _view(binding, instance)


async def list_bindings(session: AsyncSession, user_id: int) -> list[PublicIpOut]:
    """The user's unreleased bindings, newest first."""
    rows = list(
        await session.scalars(
            select(PublicIpBinding)
            .where(PublicIpBinding.user_id == user_id, _live())
            .order_by(PublicIpBinding.id.desc())
        )
    )
    instances = await _instances(session, rows)
    return [_view(b, instances[b.instance_id]) for b in rows]


async def by_instance(session: AsyncSession, instance_ids: Iterable[int]) -> dict[int, PublicIpOut]:
    """Instance id → its unreleased binding, for the instance list and detail."""
    ids = list(instance_ids)
    if not ids:
        return {}
    rows = list(
        await session.scalars(
            select(PublicIpBinding).where(PublicIpBinding.instance_id.in_(ids), _live())
        )
    )
    instances = await _instances(session, rows)
    return {b.instance_id: _view(b, instances[b.instance_id]) for b in rows}


async def ssh_address(session: AsyncSession, instance: Any) -> str | None:
    """The instance's public address while it is in effect with TCP 22 open."""
    binding = await _live_binding(session, instance.id)
    if binding is None or binding_state(binding, instance) != "in_effect":
        return None
    return binding.address if {"protocol": "TCP", "port": 22} in binding.ports else None


def _check_eligible(instance: Any) -> None:
    if instance.spec.get("pool_label") != POOL_KATA or instance.workload_type != WORKLOAD_DEV:
        raise AppError(ErrorCode.VALIDATION_ERROR, key="publicip.instanceNotEligible")
    if instance.status in (sm_def.RELEASING, sm_def.RELEASED):
        raise AppError(ErrorCode.VALIDATION_ERROR, key="publicip.instanceNotEligible")


async def bind(
    session: AsyncSession,
    user_id: int,
    instance_uuid: str,
    body: PublicIpPortsIn,
    idempotency_key: str | None,
) -> tuple[PublicIpBinding, bool]:
    """Give the instance a free address and charge the first month, in one transaction with
    publicip.apply; (binding, created). The instance row lock serialises requests for one
    instance, so a concurrent same-key request finds the winner's row."""
    found = await orchestrator_queries.get_instance(session, user_id, instance_uuid)
    instance = await orchestrator_queries.lock_instance(session, found.id)
    if instance is None:
        raise not_found(key="orchestrator.instanceNotFound")
    ports = _ports(body)
    fingerprint = request_fingerprint(user_id, instance.id, ports)
    if idempotency_key:
        existing = await find_replay(
            session,
            PublicIpBinding,
            owner_col=PublicIpBinding.user_id,
            owner_id=user_id,
            key=idempotency_key,
            window=IDEMPOTENCY_WINDOW,
            fingerprint=fingerprint,
        )
        if existing is not None:
            return existing, False
    _check_eligible(instance)
    if await _live_binding(session, instance.id) is not None:
        raise conflict(key="publicip.alreadyBound")
    cfg = await get_runtime_config(session)
    await billing_service.lock_wallet(session, user_id)
    held = await session.scalar(
        select(func.count())
        .select_from(PublicIpBinding)
        .where(PublicIpBinding.user_id == user_id, _live())
    )
    if (held or 0) >= cfg.max_public_ips_per_user:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            key="publicip.quota",
            params={"max": cfg.max_public_ips_per_user},
        )
    await _pool_lock(session)
    ip = await session.scalar(
        select(PublicIp).where(_free_addresses()).order_by(PublicIp.id).limit(1)
    )
    if ip is None:
        raise conflict(key="publicip.noneAvailable")
    now = now_utc()
    binding = PublicIpBinding(
        uuid=uuid4().hex,
        public_ip_id=ip.id,
        address=ip.address,
        bind_address=ip.bind_address,
        instance_id=instance.id,
        user_id=user_id,
        ports=ports,
        status=BINDING_ACTIVE,
        paid_through=now + period_delta(PERIOD),
        idempotency_key=idempotency_key,
        request_fingerprint=fingerprint,
    )
    session.add(binding)
    await session.flush()
    await billing_service.charge_public_ip(
        session,
        user_id=user_id,
        binding_id=binding.id,
        instance_id=instance.id,
        address=ip.address,
        period_start=now,
        period_end=binding.paid_through,
        price_month=cfg.public_ip_price_month,
        remark=server_copy("billing.remark.public_ip", address=ip.address, instance=instance.name),
    )
    enqueue(session, APPLY_TASK, {"binding_id": binding.id})
    await session.commit()
    return binding, True


async def _live_binding(
    session: AsyncSession, instance_id: int, *, lock: bool = False
) -> PublicIpBinding | None:
    stmt = select(PublicIpBinding).where(PublicIpBinding.instance_id == instance_id, _live())
    return await session.scalar(stmt.with_for_update() if lock else stmt)


async def _lock_binding_of(
    session: AsyncSession, user_id: int, instance_uuid: str
) -> PublicIpBinding:
    instance = await orchestrator_queries.get_instance(session, user_id, instance_uuid)
    binding = await _live_binding(session, instance.id, lock=True)
    if binding is None:
        raise not_found(key="publicip.notBound")
    return binding


def _start_release(session: AsyncSession, binding: PublicIpBinding, reason: str) -> bool:
    """Mark releasing and enqueue publicip.release, no commit; False when already under way."""
    if binding.status != BINDING_ACTIVE:
        return False
    binding.status = BINDING_RELEASING
    binding.release_reason = reason
    binding.generation += 1
    enqueue(session, RELEASE_TASK, {"binding_id": binding.id})
    return True


async def update_ports(
    session: AsyncSession, user_id: int, instance_uuid: str, body: PublicIpPortsIn
) -> PublicIpBinding:
    binding = await _lock_binding_of(session, user_id, instance_uuid)
    if binding.status != BINDING_ACTIVE:
        raise conflict(key="publicip.releasing")
    ports = _ports(body)
    if ports != binding.ports:
        binding.ports = ports
        _bump(session, binding)
    await session.commit()
    return binding


async def unbind(session: AsyncSession, user_id: int, instance_uuid: str) -> PublicIpBinding:
    """Release the address; the paid period is not refunded."""
    binding = await _lock_binding_of(session, user_id, instance_uuid)
    _start_release(session, binding, REASON_USER)
    await session.commit()
    return binding


# --- convergence -----------------------------------------------------------------------------


def k8s_spec(binding: PublicIpBinding, instance: Any) -> PublicIpSpec:
    return PublicIpSpec(
        namespace=instance.k8s_namespace,
        instance=instance.uuid,
        bind_address=binding.bind_address,
        ports=tuple((p["protocol"], p["port"]) for p in binding.ports),
    )


def wanted_node(instance: Any) -> str | None:
    """The node the address belongs on: that of the running instance, none otherwise."""
    return instance.node_name if instance.status == sm_def.RUNNING else None


async def address_table(session: AsyncSession) -> dict[str, list[str]]:
    """Node → bind addresses of the active bindings whose instance runs there."""
    rows = list(
        await session.scalars(
            select(PublicIpBinding).where(PublicIpBinding.status == BINDING_ACTIVE)
        )
    )
    instances = await _instances(session, rows)
    table: dict[str, list[str]] = {}
    for binding in rows:
        node = wanted_node(instances[binding.instance_id])
        if node:
            table.setdefault(node, []).append(binding.bind_address)
    return table


async def record_applied(
    session: AsyncSession, binding_id: int, generation: int, node: str | None
) -> None:
    """A later generation is applied by its own task, so max(applied, rendered) is enough."""
    binding = await session.get(
        PublicIpBinding, binding_id, with_for_update=True, populate_existing=True
    )
    if binding is not None and binding.status == BINDING_ACTIVE:
        binding.applied_generation = max(binding.applied_generation, generation)
        binding.applied_node = node
    await session.commit()


async def record_released(session: AsyncSession, binding_id: int) -> None:
    """The address returns to the pool; a binding released with its instance had no reason yet."""
    binding = await session.get(
        PublicIpBinding, binding_id, with_for_update=True, populate_existing=True
    )
    if binding is not None and binding.status != BINDING_RELEASED:
        binding.status = BINDING_RELEASED
        binding.release_reason = binding.release_reason or REASON_INSTANCE
        binding.applied_generation = binding.generation
        binding.applied_node = None
        binding.released_at = now_utc()
    await session.commit()


async def _on_transition(session: AsyncSession, instance: Any, event: Any) -> None:
    """The address follows the instance: onto its node when it runs, off it when it stops, back
    to the pool when it is released. Only enqueues, so the transition's transaction never waits
    for a binding row."""
    moved = sm_def.RUNNING in (event.from_status, event.to_status)
    if not moved and event.to_status not in (sm_def.RELEASING, sm_def.RELEASED):
        return
    if instance.spec.get("pool_label") != POOL_KATA:
        return
    binding_id = await session.scalar(
        select(PublicIpBinding.id).where(PublicIpBinding.instance_id == instance.id, _live())
    )
    if binding_id is not None:
        enqueue(session, APPLY_TASK, {"binding_id": binding_id})


def register_listeners() -> None:
    """Called from wiring."""
    orchestrator_transitions.register_transition_listener(_on_transition)


async def in_use(session: AsyncSession) -> bool:
    """Whether this deployment has a pool or bindings to look after."""
    return bool(
        await session.scalar(select(exists().where(PublicIp.id.is_not(None))))
        or await session.scalar(select(exists().where(_live())))
    )


async def tasks_in_flight(session: AsyncSession) -> set[int]:
    """Binding ids with a pending or running apply / release task."""
    rows = await session.scalars(
        select(OutboxTask.payload["binding_id"].as_integer()).where(
            OutboxTask.type.in_((APPLY_TASK, RELEASE_TASK)),
            OutboxTask.status.in_(("pending", "running")),
        )
    )
    return set(rows)


# --- renewal ---------------------------------------------------------------------------------


async def _notify(session: AsyncSession, binding: PublicIpBinding, key: str, **params: Any) -> None:
    instance = await orchestrator_queries.instance_by_id(session, binding.instance_id)
    await notify_service.notify(
        session,
        binding.user_id,
        type_="instance",
        title=server_copy(f"publicip.{key}.title"),
        content=server_copy(
            f"publicip.{key}.content", address=binding.address, name=instance.name, **params
        ),
        severity="warning",
        target_id=instance.uuid,
    )


async def _renew(session: AsyncSession, binding_id: int, counts: dict[str, int]) -> None:
    """One binding, one transaction, no commit: charge the period that starts at paid_through,
    or release the address when the balance does not cover it. Ahead of that, one warning per
    period when the balance would not cover it. The amount is the price at that moment."""
    user_id = await session.scalar(
        select(PublicIpBinding.user_id).where(PublicIpBinding.id == binding_id)
    )
    if user_id is None:
        return
    await billing_service.lock_wallet(session, user_id)
    binding = await session.get(
        PublicIpBinding, binding_id, with_for_update=True, populate_existing=True
    )
    if binding is None or binding.status != BINDING_ACTIVE:
        return
    cfg = await get_runtime_config(session)
    amount = as_amount(cfg.public_ip_price_month)
    paid_through = ensure_utc(binding.paid_through)
    short = await billing_service.get_available_balance(session, user_id) < amount
    if paid_through > now_utc():
        warned = binding.warned_for is not None and ensure_utc(binding.warned_for) == paid_through
        if short and not warned:
            binding.warned_for = paid_through
            await _notify(
                session,
                binding,
                "low_balance",
                date=f"{paid_through:%Y-%m-%d %H:%M} UTC",
                amount=money_label(amount),
            )
            counts["warned"] += 1
        return
    if short:
        _start_release(session, binding, REASON_UNPAID)
        await _notify(session, binding, "released_unpaid", amount=money_label(amount))
        counts["released"] += 1
        return
    instance = await orchestrator_queries.instance_by_id(session, binding.instance_id)
    period_end = paid_through + period_delta(PERIOD)
    await billing_service.charge_public_ip(
        session,
        user_id=user_id,
        binding_id=binding.id,
        instance_id=binding.instance_id,
        address=binding.address,
        period_start=paid_through,
        period_end=period_end,
        price_month=cfg.public_ip_price_month,
        remark=server_copy(
            "billing.remark.public_ip_renewal", address=binding.address, instance=instance.name
        ),
    )
    binding.paid_through = period_end
    counts["renewed"] += 1


async def renew_due(sm: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    """Renew, warn about or release every active binding whose period ends within the warning
    window; one transaction per binding."""
    counts = {"warned": 0, "renewed": 0, "released": 0}
    async with sm() as session:
        cfg = await get_runtime_config(session)
        horizon = now_utc() + timedelta(days=cfg.period_expire_warn_days)
        due = list(
            await session.scalars(
                select(PublicIpBinding.id).where(
                    PublicIpBinding.status == BINDING_ACTIVE,
                    PublicIpBinding.paid_through <= horizon,
                )
            )
        )

    async def handle(binding_id: int) -> None:
        async with sm() as session:
            await _renew(session, binding_id, counts)
            await session.commit()

    await for_each(due, handle, stage="public_ip_renewal", ident=lambda bid: {"binding_id": bid})
    return counts


# --- administration --------------------------------------------------------------------------


def _host(value: str) -> str:
    """A unicast IPv4 host, by the node agent's own rule: it refuses a table holding anything
    else as a whole."""
    try:
        ip = ipaddress.IPv4Address(value.strip())
    except ValueError:
        ip = None
    if ip is None or (
        ip.is_unspecified or ip.is_loopback or ip.is_multicast or ip.is_link_local or ip.is_reserved
    ):
        raise AppError(
            ErrorCode.VALIDATION_ERROR, key="publicip.addressInvalid", params={"address": value}
        )
    return str(ip)


def _admin_binding(binding: PublicIpBinding, instance: Any) -> AdminPublicIpBindingOut:
    return AdminPublicIpBindingOut(
        uuid=binding.uuid,
        address=binding.address,
        bind_address=binding.bind_address,
        user_id=binding.user_id,
        instance_uuid=instance.uuid,
        instance_name=instance.name,
        ports=[PublicIpPort(**p) for p in binding.ports],
        status=cast(BindingStatus, binding.status),
        state=binding_state(binding, instance),
        applied_node=binding.applied_node,
        paid_through=binding.paid_through,
        release_reason=binding.release_reason,
        created_at=binding.created_at,
        released_at=binding.released_at,
    )


async def admin_binding_views(
    session: AsyncSession, bindings: Sequence[PublicIpBinding]
) -> list[AdminPublicIpBindingOut]:
    instances = await _instances(session, bindings)
    return [_admin_binding(b, instances[b.instance_id]) for b in bindings]


async def admin_ip_views(session: AsyncSession, ips: Sequence[PublicIp]) -> list[AdminPublicIpOut]:
    live = list(
        await session.scalars(
            select(PublicIpBinding).where(
                PublicIpBinding.public_ip_id.in_([ip.id for ip in ips]), _live()
            )
        )
    )
    by_ip = {
        b.public_ip_id: view
        for b, view in zip(live, await admin_binding_views(session, live), strict=True)
    }
    return [
        AdminPublicIpOut(
            id=ip.id,
            address=ip.address,
            bind_address=ip.bind_address,
            status=cast(IpStatus, ip.status),
            note=ip.note,
            binding=by_ip.get(ip.id),
            created_at=ip.created_at,
        )
        for ip in ips
    ]


async def admin_list_ips(session: AsyncSession) -> list[AdminPublicIpOut]:
    """The whole pool in address order (at most 500)."""
    ips = list(await session.scalars(select(PublicIp).limit(ADMIN_LIST_CAP)))
    ips.sort(key=lambda ip: ipaddress.IPv4Address(ip.address))
    return await admin_ip_views(session, ips)


async def admin_add_ip(session: AsyncSession, body: AdminPublicIpIn) -> PublicIp:
    address = _host(body.address)
    bind_address = _host(body.bind_address) if body.bind_address else address
    await _pool_lock(session)
    taken = await session.scalar(
        select(PublicIp.id).where(
            PublicIp.address.in_((address, bind_address))
            | PublicIp.bind_address.in_((address, bind_address))
        )
    )
    if taken is not None:
        raise conflict(key="publicip.addressTaken")
    ip = PublicIp(address=address, bind_address=bind_address, note=body.note or None)
    session.add(ip)
    await session.commit()
    return ip


async def _admin_ip(session: AsyncSession, ip_id: int) -> PublicIp:
    await _pool_lock(session)
    ip = await session.get(PublicIp, ip_id)
    if ip is None:
        raise not_found(key="publicip.addressNotFound")
    return ip


async def admin_update_ip(session: AsyncSession, ip_id: int, body: AdminPublicIpPatch) -> PublicIp:
    ip = await _admin_ip(session, ip_id)
    if body.status is not None:
        ip.status = body.status
    if "note" in body.model_fields_set:
        ip.note = body.note or None
    await session.commit()
    return ip


async def admin_delete_ip(session: AsyncSession, ip_id: int) -> PublicIp:
    """Only an address nothing is bound to; past bindings keep their copy of it."""
    ip = await _admin_ip(session, ip_id)
    bound = await session.scalar(
        select(PublicIpBinding.id).where(PublicIpBinding.public_ip_id == ip.id, _live())
    )
    if bound is not None:
        raise conflict(key="publicip.addressInUse")
    await session.delete(ip)
    await session.commit()
    return ip


async def admin_list_bindings(
    session: AsyncSession,
    *,
    address: str | None = None,
    user_id: int | None = None,
    status: str | None = None,
    cursor: str | None = None,
    limit: int | None = None,
) -> RawPage[PublicIpBinding]:
    """Bindings live and past, newest first: who held an address when."""
    stmt = select(PublicIpBinding).order_by(PublicIpBinding.id.desc())
    if address:
        stmt = stmt.where(PublicIpBinding.address == address.strip())
    if user_id is not None:
        stmt = stmt.where(PublicIpBinding.user_id == user_id)
    if status:
        stmt = stmt.where(PublicIpBinding.status == status)
    items, next_cursor = await paginate_by_id(
        session, stmt, id_col=PublicIpBinding.id, cursor=cursor, limit=limit
    )
    return RawPage(items=items, next_cursor=next_cursor)


async def admin_release(session: AsyncSession, binding_uuid: str) -> PublicIpBinding:
    """Take the address back from its instance and tell the owner; no refund."""
    binding = await session.scalar(
        select(PublicIpBinding).where(PublicIpBinding.uuid == binding_uuid).with_for_update()
    )
    if binding is None:
        raise not_found(key="publicip.notBound")
    if _start_release(session, binding, REASON_ADMIN):
        await _notify(session, binding, "released_admin")
    await session.commit()
    return binding
