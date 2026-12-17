"""Platform health: one worker sweep evaluates the check catalogue and stores a snapshot; the API
serves the verdict from the database and overlays process liveness live."""

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.metrics import CAPACITY_SLOTS, INSTANCES
from app.core.outbox import task_type_stats
from app.core.pagination import paginate_by_id
from app.core.platform_config import RuntimeConfig, compute_config_warnings, get_runtime_config
from app.core.timeutil import ensure_utc, now_utc
from app.core.workerstate import (
    API_COMPONENT,
    component_liveness,
    list_heartbeats,
    list_job_runs,
)
from app.modules.billing import service as billing_service
from app.modules.catalog import service as catalog_service
from app.modules.health import checks
from app.modules.health.models import HealthCheck, HealthTransition
from app.modules.health.schemas import (
    HealthCauseOut,
    HealthCheckOut,
    HealthHistoryOut,
    HealthJourneyOut,
    HealthOut,
    HealthTransitionOut,
    TierOverviewOut,
    TierStatusOut,
)
from app.modules.metering import service as metering_service
from app.modules.nodes import service as nodes_service
from app.modules.notify import service as notify_service
from app.modules.notify.schemas import JOURNEYS
from app.modules.orchestrator import (
    queries as orchestrator_queries,
    service as orchestrator_service,
)
from app.modules.orchestrator.ports import port_pool_stats
from app.modules.orchestrator.schemas import NON_TERMINAL_STATUSES

#: A snapshot older than this reads unknown (the sweep runs every 60 s).
SNAPSHOT_MAX_AGE = timedelta(seconds=180)
STALE_CAUSE = HealthCauseOut(code="health.snapshot_stale", level="unknown")
#: First observations in these states are not history: nothing changed for the operator.
QUIET_FIRST_STATES = frozenset({"ok", "disabled"})


async def _tier_sales(session: AsyncSession, cap: int) -> dict[str, checks.TierSale]:
    skus = [s for s in await catalog_service.admin_list_skus(session) if s.status == "on"]
    stock = await orchestrator_service.estimate_available_many(session, skus)
    specs = await nodes_service.list_node_specs(session)
    out: dict[str, checks.TierSale] = {}
    for tier in checks.TIERS:
        mine = [s for s in skus if s.tier == tier]
        pools = sorted({p for s in mine for p in catalog_service.placement_pools(s, cap)})
        nodes = [n for n in specs if n.pool_label in pools]
        out[tier] = checks.TierSale(
            on_sale=bool(mine),
            pools=tuple(pools),
            nodes_total=len(nodes),
            nodes_ready=sum(1 for n in nodes if n.status == "Ready"),
            nodes_offline=sum(1 for n in nodes if n.status in ("NotReady", "Missing")),
            stock=sum(stock.get(s.id, 0) for s in mine),
        )
    return out


#: Read from the settings at every sweep: the start-up finding outlives the operator's fix.
LIVE_WARNING = "cluster_config_missing"
CLUSTER_ACCESS_KEYS = ("cluster_server_url", "cluster_join_token")


async def _api_warnings(
    session: AsyncSession, cfg: RuntimeConfig, environment: str
) -> tuple[dict[str, Any], ...]:
    """Start-up findings of the most recently seen API process, with the cluster-access finding
    replaced by the current settings (prod only, as at start-up)."""
    rows = [r for r in await list_heartbeats(session) if r.component == API_COMPONENT]
    latest = max(rows, key=lambda r: ensure_utc(r.last_seen_at)) if rows else None
    found = [
        w
        for w in (latest.startup_warnings if latest else None) or ()
        if w.get("code") != LIVE_WARNING
    ]
    missing = [k for k in CLUSTER_ACCESS_KEYS if not getattr(cfg, k)]
    if environment == "prod" and missing:
        found.append({"code": LIVE_WARNING, "params": {"keys": missing}})
    return tuple(found)


async def gather_facts(session: AsyncSession) -> checks.Facts:
    """Read every fact the catalogue needs: settings, the cluster and storage snapshots, the
    database, and Prometheus (fail-soft)."""
    settings = get_settings()
    now = now_utc()
    cfg = await get_runtime_config(session)
    cluster = await nodes_service.get_cluster_status(session)
    storage = await nodes_service.storage_status(session)
    ports = await port_pool_stats(session)
    api_warnings = await _api_warnings(session, cfg, settings.environment)
    return checks.Facts(
        now=now,
        environment=settings.environment,
        config_warnings=tuple(compute_config_warnings(cfg, settings.environment)),
        payment_warnings=tuple(billing_service.payment_config_warnings(cfg, settings.environment)),
        payment_channels=len(billing_service.enabled_payment_channels(cfg)),
        gates=await nodes_service.sale_gate_reasons(session),
        probed_at=ensure_utc(cluster.probed_at) if cluster else None,
        tiers=await _tier_sales(session, cfg.gpu_node_cpu_instance_vcpu_cap),
        components={c.key: c.state for c in nodes_service.cluster_components(cluster, storage)},
        ports_total=ports.total,
        ports_free=ports.total - ports.assigned - ports.blocked,
        liveness=await component_liveness(session, now),
        queue=await task_type_stats(session),
        jobs=await list_job_runs(session),
        settlement=await billing_service.settlement_health(session),
        firing_rules=await notify_service.firing_rules(session),
        alert_last_seen=_utc(await notify_service.alert_delivery_last_seen(session)),
        alertmanager_token_set=not any(
            w.get("code") == "alertmanager_token_missing" for w in api_warnings
        ),
        prometheus_url=settings.prometheus_url,
        signals=await metering_service.platform_signals(),
        loki_url=settings.loki_url,
        api_warnings=api_warnings,
    )


def _utc(value: datetime | None) -> datetime | None:
    return ensure_utc(value) if value is not None else None


def _causes_json(result: checks.CheckResult) -> list[dict[str, Any]]:
    return [{"code": c.code, "level": c.level, "params": c.params} for c in result.causes]


async def store_results(
    session: AsyncSession, results: list[checks.CheckResult], now: datetime
) -> int:
    """Upsert the snapshot rows and write a transition for every check whose state or primary
    cause changed; a check first seen healthy or switched off starts without one. Rows of checks
    no longer produced are deleted. No commit. Returns the number of transitions."""
    existing = {r.key: r for r in (await session.execute(select(HealthCheck))).scalars()}
    transitions = 0
    for result in results:
        causes = _causes_json(result)
        primary = causes[0] if causes else None
        row = existing.pop(result.key, None)
        previous_primary = (row.causes[0]["code"] if row and row.causes else None) if row else None
        changed = (
            row is None
            or row.state != result.state
            or previous_primary != (primary["code"] if primary else None)
        )
        if row is None:
            row = HealthCheck(key=result.key, since=now)
            session.add(row)
            from_state = None
        else:
            from_state = row.state
        if changed:
            row.since = now
        if changed and (from_state is not None or result.state not in QUIET_FIRST_STATES):
            session.add(
                HealthTransition(
                    check_key=result.key,
                    from_state=from_state,
                    to_state=result.state,
                    cause_code=primary["code"] if primary else None,
                    params=primary["params"] if primary else {},
                    at=now,
                )
            )
            transitions += 1
        row.section = result.section
        row.journeys = list(result.journeys)
        row.state = result.state
        row.causes = causes
        row.source = result.source
        row.target = result.target
        row.observed_at = result.observed_at
        row.evaluated_at = now
    if existing:
        await session.execute(delete(HealthCheck).where(HealthCheck.key.in_(list(existing))))
    return transitions


async def report_capacity_metrics(session: AsyncSession) -> None:
    """Set the per-type card gauges and the per-status instance gauges."""
    inventory = nodes_service.tier_inventory(
        await nodes_service.list_node_specs(session),
        await orchestrator_queries.usage_by_node(session),
    )
    for tier, inv in inventory.items():
        CAPACITY_SLOTS.labels(tier=tier, state="total").set(inv.gpu_total)
        CAPACITY_SLOTS.labels(tier=tier, state="ready").set(inv.gpu_ready)
        CAPACITY_SLOTS.labels(tier=tier, state="rented").set(inv.gpu_used)
    counted = await orchestrator_queries.count_instances_by_status(session)
    for status in NON_TERMINAL_STATUSES:
        INSTANCES.labels(status=status).set(counted.get(status, 0))


async def run_sweep(session: AsyncSession) -> int:
    """Evaluate, store, expire alerts Alertmanager stopped repeating, report the capacity
    gauges, and commit."""
    facts = await gather_facts(session)
    transitions = await store_results(session, checks.evaluate(facts), facts.now)
    await notify_service.expire_stale_alerts(session, facts.now)
    await report_capacity_metrics(session)
    await session.commit()
    return transitions


def _check_out(row: HealthCheck) -> HealthCheckOut:
    return HealthCheckOut(
        key=row.key,
        state=row.state,  # type: ignore[arg-type]
        since=row.since,
        observed_at=row.observed_at,
        source=row.source,
        causes=[HealthCauseOut.model_validate(c) for c in row.causes or []],
        target=row.target,
    )


async def _overlay_liveness(
    session: AsyncSession, outs: dict[str, HealthCheckOut], now: datetime
) -> None:
    """Replace the liveness checks' verdicts with the heartbeat rows as they are now, so a dead
    sweep still names the process that is gone."""
    facts = checks.Facts(now=now, liveness=await component_liveness(session, now))
    for result in checks.worker_checks(facts):
        current = outs.get(result.key)
        if current is None or result.source != checks.SOURCE_HEARTBEAT:
            continue
        outs[result.key] = current.model_copy(
            update={
                "state": result.state,
                "observed_at": now,
                "causes": [HealthCauseOut.model_validate(c) for c in _causes_json(result)],
                "since": current.since if current.state == result.state else now,
            }
        )


def _journey_out(key: str, members: list[HealthCheckOut], stale: bool) -> HealthJourneyOut:
    state = checks.worst([c.state for c in members])
    troubled = [c.since for c in members if c.state == state and state != "ok"]
    return HealthJourneyOut(
        key=key,
        state="unknown" if stale else state,
        since=min(troubled) if troubled else None,
        checks=sorted(members, key=lambda c: (-checks.rank(c.state), c.key)),
    )


async def read_health(session: AsyncSession) -> HealthOut:
    """The stored verdict. No snapshot or one older than SNAPSHOT_MAX_AGE reads unknown."""
    rows = list((await session.execute(select(HealthCheck))).scalars())
    now = now_utc()
    if not rows:
        return HealthOut(state="unknown", stale=True)
    evaluated_at = max(ensure_utc(r.evaluated_at) for r in rows)
    stale = now - evaluated_at > SNAPSHOT_MAX_AGE
    outs = {r.key: _check_out(r) for r in rows}
    await _overlay_liveness(session, outs, now)
    by_journey: dict[str, list[HealthCheckOut]] = {j: [] for j in JOURNEYS}
    for row in rows:
        for journey in row.journeys or []:
            if journey in by_journey:
                by_journey[journey].append(outs[row.key])
    journeys = [_journey_out(j, members, stale) for j, members in by_journey.items()]
    section = {r.key: r.section for r in rows}
    overall = checks.worst([c.state for c in outs.values()])
    return HealthOut(
        state="unknown" if stale else overall,
        evaluated_at=evaluated_at,
        stale=stale,
        attention=sum(1 for j in journeys if j.state not in ("ok", "disabled")),
        journeys=journeys,
        components=sorted(
            (c for k, c in outs.items() if section[k] == "component"), key=lambda c: c.key
        ),
        background=sorted(
            (c for k, c in outs.items() if section[k] == "background"), key=lambda c: c.key
        ),
    )


async def read_history(
    session: AsyncSession,
    *,
    check: str | None = None,
    journey: str | None = None,
    since: datetime | None = None,
    cursor: str | None = None,
    limit: int | None = None,
) -> HealthHistoryOut:
    """State changes, newest first; journey filters by the checks that belong to it now."""
    journeys = {
        r.key: list(r.journeys or [])
        for r in (await session.execute(select(HealthCheck))).scalars()
    }
    stmt = select(HealthTransition).order_by(HealthTransition.id.desc())
    if check:
        stmt = stmt.where(HealthTransition.check_key == check)
    if journey:
        keys = [k for k, js in journeys.items() if journey in js]
        stmt = stmt.where(HealthTransition.check_key.in_(keys))
    if since is not None:
        stmt = stmt.where(HealthTransition.at >= since)
    items, next_cursor = await paginate_by_id(
        session, stmt, id_col=HealthTransition.id, cursor=cursor, limit=limit
    )
    return HealthHistoryOut(
        items=[
            HealthTransitionOut(
                id=t.id,
                check_key=t.check_key,
                journeys=journeys.get(t.check_key, []),
                from_state=t.from_state,
                to_state=t.to_state,
                cause=(
                    HealthCauseOut(
                        code=t.cause_code, level=_level(t.to_state), params=t.params or {}
                    )
                    if t.cause_code
                    else None
                ),
                at=t.at,
            )
            for t in items
        ],
        next_cursor=next_cursor,
    )


def _level(state: str) -> Any:
    return state if state in ("down", "degraded", "unknown") else "info"


async def tier_status(session: AsyncSession) -> list[TierStatusOut]:
    """Sale state per type from the stored sell.<tier> checks; unknown without a snapshot."""
    rows = {
        r.key: r
        for r in (
            await session.execute(
                select(HealthCheck).where(HealthCheck.key.in_([f"sell.{t}" for t in checks.TIERS]))
            )
        ).scalars()
    }
    out: list[TierStatusOut] = []
    for tier in checks.TIERS:
        row = rows.get(f"sell.{tier}")
        if row is None:
            out.append(TierStatusOut(tier=tier, state="unknown"))
            continue
        check = _check_out(row)
        out.append(
            TierStatusOut(tier=tier, state=check.state, blocker=next(iter(check.causes), None))
        )
    return out


async def tier_overview(session: AsyncSession) -> list[TierOverviewOut]:
    """Inventory and sale state per type for the admin overview."""
    inventory = nodes_service.tier_inventory(
        await nodes_service.list_node_specs(session),
        await orchestrator_queries.usage_by_node(session),
    )
    return [
        TierOverviewOut(
            tier=status.tier,
            state=status.state,
            blocker=status.blocker,
            nodes_total=inventory[status.tier].nodes_total,
            nodes_ready=inventory[status.tier].nodes_ready,
            gpu_total=inventory[status.tier].gpu_total,
            gpu_ready=inventory[status.tier].gpu_ready,
            gpu_used=inventory[status.tier].gpu_used,
        )
        for status in await tier_status(session)
    ]
