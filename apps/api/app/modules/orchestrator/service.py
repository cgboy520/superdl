"""Orchestration service, the surface other modules call: instance listings and views here, and
the operations of the sibling files re-exported — creation.py (admission and the row), lifecycle.py
(stop / start / restart / release and billing-mode changes), access.py (hostnames, secrets, the
access view, output). Read-only queries live in queries.py, system-side transitions in
transitions.py, mapped ports in ports.py, the Pod spec in podspec.py.
"""

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.pagination import Page, RawPage, paginate_by_id
from app.core.pricing import MARKET_SUBSCRIPTION
from app.core.sqlutil import like_escape
from app.modules.billing import service as billing_service
from app.modules.orchestrator import statemachine as sm_def
from app.modules.orchestrator.access import (
    get_access,
    instance_env,
    read_instance_logs,
    reset_jupyter_token,
    service_endpoint_host,
    strip_ssh_key_from_instances,
)
from app.modules.orchestrator.creation import (
    InstanceRequest,
    ServiceBinding,
    create_instance,
    create_instance_row,
    estimate_available_many,
    find_instance_replay,
)
from app.modules.orchestrator.lifecycle import (
    admin_force_stop,
    admin_preempt,
    check_lifecycle_rate_limit,
    convert_to_on_demand,
    release_instance,
    release_instance_row,
    renew_instance,
    restart_instance,
    set_instance_auto_renew,
    start_instance,
    start_instance_row,
    stop_instance,
    stop_instance_row,
    subscribe_instance,
)
from app.modules.orchestrator.models import Instance, InstanceEvent
from app.modules.orchestrator.ports import set_ports
from app.modules.orchestrator.queries import admin_get_instance, get_instance
from app.modules.orchestrator.schemas import InstanceEventOut, InstanceOut, InstanceSubscriptionOut
from app.modules.publicip import service as publicip_service

__all__ = [
    "InstanceRequest",
    "ServiceBinding",
    "admin_force_stop",
    "admin_get_instance",
    "admin_list_instances",
    "admin_preempt",
    "attach_instance_details",
    "check_lifecycle_rate_limit",
    "convert_to_on_demand",
    "create_instance",
    "create_instance_row",
    "estimate_available_many",
    "find_instance_replay",
    "get_access",
    "get_instance",
    "instance_env",
    "instance_view",
    "instances_of_service",
    "list_events",
    "list_events_raw",
    "list_expiring_instances",
    "list_instances",
    "list_instances_page",
    "read_instance_logs",
    "release_instance",
    "release_instance_row",
    "rename_instance",
    "renew_instance",
    "reset_jupyter_token",
    "restart_instance",
    "service_endpoint_host",
    "set_instance_auto_renew",
    "set_ports",
    "start_instance",
    "start_instance_row",
    "stop_instance",
    "stop_instance_row",
    "strip_ssh_key_from_instances",
    "subscribe_instance",
]


async def instances_of_service(session: AsyncSession, service_id: int) -> list[Instance]:
    """Every revision instance of an online service (released included), revision descending."""
    return list(
        (
            await session.execute(
                select(Instance)
                .where(Instance.service_id == service_id)
                .order_by(Instance.service_revision.desc(), Instance.id.desc())
            )
        ).scalars()
    )


async def list_instances(session: AsyncSession, user_id: int) -> list[Instance]:
    return list(
        (
            await session.execute(
                select(Instance)
                .where(Instance.user_id == user_id, Instance.status != sm_def.RELEASED)
                .order_by(Instance.id.desc())
            )
        ).scalars()
    )


async def list_instances_page(
    session: AsyncSession,
    user_id: int,
    *,
    status: str | None = None,
    name: str | None = None,
    cursor: str | None = None,
    limit: int | None = None,
    service_id: int | None = None,
    include_released: bool = False,
):
    """User instance list: cursor pagination by instance ID descending, status exact / name fuzzy
    (uuid prefix included).
    Dev boxes only by default; with service_id the revision instances of that service,
    include_released adds released ones.
    """
    stmt = select(Instance).where(Instance.user_id == user_id)
    if service_id is None:
        stmt = stmt.where(Instance.service_id.is_(None)).order_by(Instance.id.desc())
    else:
        stmt = stmt.where(Instance.service_id == service_id).order_by(Instance.id.desc())
    if not include_released:
        stmt = stmt.where(Instance.status != sm_def.RELEASED)
    if status is not None:
        stmt = stmt.where(Instance.status == status)
    name = (name or "").strip()
    if name:
        stmt = stmt.where(
            Instance.name.ilike(f"%{like_escape(name)}%", escape="\\")
            | Instance.uuid.like(f"{like_escape(name)}%", escape="\\")
        )
    page_items, next_cursor = await paginate_by_id(
        session, stmt, id_col=Instance.id, cursor=cursor, limit=limit
    )
    items = [InstanceOut.model_validate(i) for i in page_items]
    await attach_instance_details(session, items)
    return Page[InstanceOut](items=items, next_cursor=next_cursor)


async def attach_instance_details(session: AsyncSession, items: "Sequence[InstanceOut]") -> None:
    """Back-fill subscription summaries and public IPs in batch."""
    await _attach_subscriptions(session, items)
    bound = await publicip_service.by_instance(session, [i.id for i in items])
    for item in items:
        item.public_ip = bound.get(item.id)


async def list_expiring_instances(
    session: AsyncSession, user_id: int, *, within_days: int
) -> "list[InstanceOut]":
    """Expiring subscription instances: active subscription with expires_at ≤ now+within_days, by
    expiry ascending, no pagination."""
    subs = await billing_service.list_expiring_subscriptions(
        session, user_id, within_days=within_days
    )
    if not subs:
        return []
    instances = list(
        (
            await session.execute(
                select(Instance).where(Instance.id.in_([s.instance_id for s in subs]))
            )
        ).scalars()
    )
    by_id = {i.id: i for i in instances}
    items = [
        InstanceOut.model_validate(by_id[s.instance_id]) for s in subs if s.instance_id in by_id
    ]
    await attach_instance_details(session, items)
    return items


async def instance_view(session: AsyncSession, instance: Instance) -> "InstanceOut":
    """Single-instance output, same shape as a list item."""
    items = [InstanceOut.model_validate(instance)]
    await attach_instance_details(session, items)
    return items[0]


async def _attach_subscriptions(session: AsyncSession, items: "Sequence[InstanceOut]") -> None:
    """Back-fill the subscription summary of list items: one query."""
    ids = [i.id for i in items if i.market == MARKET_SUBSCRIPTION]
    if not ids:
        return
    rows = await billing_service.subscriptions_by_instance(session, ids)
    for item in items:
        row = rows.get(item.id)
        if row is not None:
            item.subscription = InstanceSubscriptionOut.model_validate(row)


async def list_events_raw(
    session: AsyncSession,
    instance_ids: Sequence[int],
    *,
    cursor: str | None = None,
    limit: int | None = None,
) -> RawPage[InstanceEvent]:
    """Union of several instances' events: descending cursor-paginated ORM rows (for the
    service-level timeline)."""
    if not instance_ids:
        return RawPage(items=[], next_cursor=None)
    stmt = (
        select(InstanceEvent)
        .where(InstanceEvent.instance_id.in_(list(instance_ids)))
        .order_by(InstanceEvent.id.desc())
    )
    page_items, next_cursor = await paginate_by_id(
        session, stmt, id_col=InstanceEvent.id, cursor=cursor, limit=limit
    )
    return RawPage(items=page_items, next_cursor=next_cursor)


async def list_events(
    session: AsyncSession,
    instance_id: int,
    *,
    cursor: str | None = None,
    limit: int | None = None,
    operator: bool = False,
):
    """Instance event timeline: descending cursor pagination. The tenant's view leaves out the
    metadata only operators read."""
    raw = await list_events_raw(session, [instance_id], cursor=cursor, limit=limit)
    items = [InstanceEventOut.model_validate(e) for e in raw.items]
    if not operator:
        items = [item.for_tenant() for item in items]
    return Page[InstanceEventOut](items=items, next_cursor=raw.next_cursor)


async def rename_instance(
    session: AsyncSession, user_id: int, uuid: str, new_name: str
) -> Instance:
    instance = await get_instance(session, user_id, uuid)
    instance.name = new_name
    await session.commit()
    return instance


async def admin_list_instances(
    session: AsyncSession,
    *,
    status_filter: str | None = None,
    user_id: int | None = None,
    q: str | None = None,
    node_name: str | None = None,
    cursor: str | None = None,
    limit: int | None = None,
) -> RawPage[Instance]:
    """Admin instance list (cursor pagination, descending): q by instance name or uuid prefix,
    node_name the instances whose Pod is on that node."""
    stmt = select(Instance).order_by(Instance.id.desc())
    if status_filter:
        stmt = stmt.where(Instance.status == status_filter)
    if user_id:
        stmt = stmt.where(Instance.user_id == user_id)
    if node_name:
        stmt = stmt.where(Instance.node_name == node_name, Instance.status.in_(sm_def.POD_STATUSES))
    q = (q or "").strip()
    if q:
        stmt = stmt.where(
            Instance.uuid.like(f"{like_escape(q)}%", escape="\\")
            | Instance.name.ilike(f"%{like_escape(q)}%", escape="\\")
        )
    page_items, next_cursor = await paginate_by_id(
        session, stmt, id_col=Instance.id, cursor=cursor, limit=limit
    )
    return RawPage(items=page_items, next_cursor=next_cursor)
