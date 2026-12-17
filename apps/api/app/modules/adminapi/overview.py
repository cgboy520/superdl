"""Admin read-only aggregates: operations overview, adjustment context, SKU price-change
impact."""

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.handles import mask_handle
from app.core.logging import get_logger
from app.core.money import money_str
from app.modules.account import service as account_service
from app.modules.billing import service as billing_service
from app.modules.health import service as health_service
from app.modules.nodes import service as nodes_service
from app.modules.orchestrator import queries as orchestrator_queries
from app.modules.orchestrator.schemas import NON_TERMINAL_STATUSES

logger = get_logger(__name__)


async def overview(session: AsyncSession) -> dict[str, Any]:
    """Aggregate non-terminal instances, active tenants, tenants with positive net consumption and
    covered subscription instances.

    Nodes / GPUs include non-Ready inventory; gpu_used is the cards the allocation ledger holds,
    spot occupancy is capped by it.
    tiers carries the same inventory per node type with its sale state.
    """
    counted = await orchestrator_queries.count_instances_by_status(session)
    status_counts: dict[str, int] = {st: counted.get(st, 0) for st in NON_TERMINAL_STATUSES}

    consumed = await billing_service.consumed_by_user(session)
    active_user_ids = await account_service.list_active_user_ids(session)

    pools: dict[str, dict[str, int]] = {}
    nodes_ready = nodes_missing = 0
    specs = await nodes_service.list_node_specs(session)
    spot_by_pool = await orchestrator_queries.running_spot_gpus_by_pool(session)
    used = await orchestrator_queries.usage_by_node(session)
    for r in specs:
        if r.status == "Ready":
            nodes_ready += 1
        elif r.status == "Missing":
            nodes_missing += 1
        if not r.pool:
            continue
        pool = pools.setdefault(r.pool, {"gpu_total": 0, "gpu_used": 0, "ready": 0})
        pool["gpu_total"] += r.gpu_count
        pool["gpu_used"] += nodes_service.used_cards(r, used.get(r.node_name))
        if r.status == "Ready":
            pool["ready"] += r.gpu_count

    return {
        "instances_by_status": status_counts,
        "tenants_total": len(active_user_ids),
        "paying_tenants": sum(1 for v in consumed.values() if v > 0),
        "subscriptions_active": len(
            await billing_service.reserved_subscription_instance_ids(session)
        ),
        "nodes_total": len(specs),
        "nodes_ready": nodes_ready,
        "nodes_missing": nodes_missing,
        "pools": [
            {
                "pool": name,
                "gpu_total": p["gpu_total"],
                "gpu_used": p["gpu_used"],
                "gpu_spot_used": min(spot_by_pool.get(name, 0), p["gpu_used"]),
                "ready_gpu_total": p["ready"],
            }
            for name, p in sorted(pools.items())
        ],
        "tiers": await health_service.tier_overview(session),
    }


async def adjust_context(session: AsyncSession, user_id: int) -> dict[str, Any]:
    """Adjustment context (read-only): tenant identity + current balance + last 3 ledger rows.
    Unknown user → 404."""
    user = await account_service.get_user(session, user_id)
    balance = await billing_service.get_balance(session, user_id)
    recent = await billing_service.ledger_page(session, user_id, limit=3)
    running_by_user = await orchestrator_queries.list_running_instances_by_user(session)
    return {
        "user_id": user.id,
        "email_masked": mask_handle(user.email) if user.email else None,
        "phone_masked": mask_handle(user.phone) if user.phone else None,
        "status": user.status,
        "balance": money_str(balance),
        "running_instances": len(running_by_user.get(user_id, [])),
        "recent_ledger": recent.items,
    }


async def sku_impact(session: AsyncSession, sku_id: int) -> dict[str, Any]:
    """Price-change impact (read-only): active (creating/starting/running) instances / users / cards
    of the SKU."""
    active = []
    for st in ("creating", "starting", "running"):
        active.extend(await orchestrator_queries.list_instances_by_status(session, st))
    mine = [i for i in active if i.sku_id == sku_id]
    return {
        "sku_id": sku_id,
        "active_instances": len(mine),
        "active_users": len({i.user_id for i in mine}),
        "active_gpus": sum(i.gpu_count for i in mine),
    }
