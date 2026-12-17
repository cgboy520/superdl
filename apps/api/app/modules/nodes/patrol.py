"""Node pass: read every node once and converge everything that follows from it.

Inventory: one row per node, the model from the first source that canonicalises (enrollment
nvidia-smi, GFD label, the row itself); a mig node counts cards from its advertised slices.
Pool: a node without one takes the pool of the install under way on it, else the pool of the
label it carries; installs on known nodes and type switches set it through the service. Labels
follow the pool (nodes/labels.py), an install is joined once its Ready node carries the label.
Unenrolled isolation: non-infra nodes without an enrollment and without a pool get a cordon
request. A pool the type would resolve to differently today is only reported (drift).
The pass runs on every node change the worker watches and inside the 60 s patrol, which also
probes the cluster components and converges the refusal list of removed nodes.
"""

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.gpu_adapter import MIG_STATE_FAILED, POOL_HAMI, POOL_MIG, POOLS
from app.core.gpu_models import canonical_gpu_model, default_vram_gb, mig_profile, qualify_gpu_model
from app.core.k8s import Orchestrator, get_orchestrator, health
from app.core.k8s.base import ClusterProbe, NodeInfo
from app.core.logging import get_logger
from app.core.metrics import (
    LIGHT_DISTRO_IN_PROD,
    NODE_MIG_CONFIG_FAILED,
    NODE_POOL_DRIFT,
    NODE_UNENROLLED,
)
from app.core.timeutil import now_utc
from app.modules.metering import service as metering_service
from app.modules.nodes import service
from app.modules.nodes.labels import LabelStep, apply_label_step, plan_label_steps
from app.modules.nodes.models import NodeEnrollment, NodeSpec

logger = get_logger(__name__)

MISSING_RETENTION = timedelta(days=7)
REMOVAL_GRACE = timedelta(minutes=10)
#: Enrollment statuses whose machine is being installed: its node joins when it turns Ready.
JOINING_STATUSES = ("installing", "rebooting", "joining")

UNENROLLED_CORDON_REASON = (
    "unenrolled node joined the cluster; scheduling stopped automatically pending review"
)

_pass_lock = asyncio.Lock()


async def _enrollment_specs(session: AsyncSession) -> dict[str, dict[str, Any]]:
    """Spec snapshot from the enrollment (model / VRAM / driver / CUDA), joined rows only."""
    rows = (
        await session.execute(select(NodeEnrollment).where(NodeEnrollment.status == "joined"))
    ).scalars()
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        if not r.node_name:
            continue
        gpu_info = r.gpu_info or []
        os_info = r.os_info or {}
        out[r.node_name] = {
            "raw": service.reported_gpu_model(gpu_info)[1],
            "vram_gb": max((service.gpu_entry_vram_gb(e) for e in gpu_info), default=0),
            "driver_version": str(os_info.get("driver_version") or "") or None,
            "cuda_version": str(os_info.get("cuda_version") or "") or None,
        }
    return out


async def _install_pools(session: AsyncSession) -> dict[str, str]:
    """Node name → the pool resolved by the install under way on it (the newest when several)."""
    rows = (
        await session.execute(
            select(NodeEnrollment)
            .where(NodeEnrollment.status.in_(JOINING_STATUSES))
            .order_by(NodeEnrollment.id)
        )
    ).scalars()
    return {r.node_name: r.pool for r in rows if r.node_name and r.pool}


async def _enrolled_node_names(session: AsyncSession) -> set[str]:
    """Node names with an enrollment row in any status; bootstrap already stores node_name, so nodes
    still installing are included."""
    rows = (
        await session.execute(
            select(NodeEnrollment.node_name).where(NodeEnrollment.node_name.is_not(None))
        )
    ).scalars()
    return {name for name in rows if name}


async def node_spec_patrol(sm: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    """One patrol round, returns action counts: the cluster probe, the node pass and the refusal
    list of removed nodes."""
    orch = get_orchestrator()
    probe = await orch.probe_cluster()
    if probe.api_reachable:
        probe = await _merge_prometheus_facts(probe)
        _report_light_distro(probe)
    async with sm() as session:
        await service.save_cluster_probe(session, probe)
        await session.commit()
    if not probe.api_reachable:
        logger.warning("cluster_probe_unreachable", error=probe.error)
        return {"probe_ok": 0}
    counts = {"probe_ok": 1, **await node_pass(sm)}
    await _converge_bars(sm, orch, counts)
    return counts


async def node_pass(sm: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    """Read the cluster's nodes once and converge inventory, pools, labels, joins, isolation and
    cordon from that one view; returns action counts. One pass at a time in a process."""
    counts = {
        "upserted": 0,
        "missing": 0,
        "removed": 0,
        "adopted": 0,
        "labels_written": 0,
        "label_failed": 0,
        "joined": 0,
        "cordon_converged": 0,
        "unenrolled_cordoned": 0,
        "mig_failed": 0,
        "pool_drift": 0,
    }
    async with _pass_lock:
        orch = get_orchestrator()
        nodes = await orch.list_nodes(capacity=True)
        steps = await _converge_inventory(sm, nodes, counts)
        await _quarantine_unenrolled(sm, nodes, counts)
        labelled = await _apply_labels(orch, steps, counts)
        await _mark_joined(sm, nodes, labelled, counts)
        await _converge_cordon(sm, orch, nodes, counts)
    return counts


async def _converge_bars(
    sm: async_sessionmaker[AsyncSession], orch: Orchestrator, counts: dict[str, int]
) -> None:
    """Level-triggered copy of node_removals into the cluster's refusal list: repairs a list that
    was lost or edited, and a bar written out of order by replayed tasks."""
    async with sm() as session:
        wanted = await service.removed_node_names(session)
    try:
        current = await orch.barred_nodes()
        for name in wanted - current:
            await orch.set_node_barred(name, True)
        for name in current - wanted:
            await orch.set_node_barred(name, False)
    except Exception as exc:
        logger.error(
            "node_bar_converge_failed",
            error=repr(exc),
            hint="removed nodes are not refused at registration until the refusal list"
            " (ConfigMap superdl-removed-nodes and its Role) is in place",
        )
        return
    counts["bar_converged"] = len(wanted ^ current)


async def _merge_prometheus_facts(probe: ClusterProbe) -> ClusterProbe:
    """Merge Prometheus scrape health, DCGM freshness and firing count; component states are
    unchanged."""
    extra = await metering_service.cluster_component_metrics()
    if not extra:
        return probe
    facts = dict(probe.component_facts)
    for comp, keys in (("dcgm", ("dcgm",)), ("monitoring", ("monitoring", "monitoring_alerts"))):
        target = facts.get(comp)
        if target is None:
            continue
        added = [extra[k] for k in keys if k in extra]
        facts[comp] = health.merge_facts(target, added)
    return replace(probe, component_facts=facts)


def _report_light_distro(probe: ClusterProbe) -> None:
    """prod must not run on the light (k3s) tier; standing metric + log."""
    light_violation = get_settings().environment == "prod" and probe.distro == "k3s"
    LIGHT_DISTRO_IN_PROD.set(1 if light_violation else 0)
    if light_violation:
        logger.error(
            "light_distro_in_prod",
            hint="prod must not run on the k3s (light) tier: tenants share the host with the"
            " control plane, migrate to full (rke2)",
        )


async def _converge_inventory(
    sm: async_sessionmaker[AsyncSession], nodes: list[NodeInfo], counts: dict[str, int]
) -> list[LabelStep]:
    """Converge the inventory in one transaction and return the label work of every node;
    vanished nodes become Missing or are deleted past retention, removed ones are deleted at once.
    A removed node still in the cluster after the grace, or installed again, is listed again."""
    now = now_utc()
    async with sm() as session:
        enroll = await _enrollment_specs(session)
        install_pools = await _install_pools(session)
        rows = {r.node_name: r for r in (await session.execute(select(NodeSpec))).scalars()}
        seen: set[str] = set()
        for n in nodes:
            seen.add(n.name)
            row = rows.get(n.name)
            if row is None:
                row = NodeSpec(node_name=n.name, status=n.status, last_seen=now)
                session.add(row)
                rows[n.name] = row
            _upsert_node_spec(row, n, enroll.get(n.name, {}), now)
            counts["upserted"] += 1
            if row.removed_at and (n.name in enroll or now - row.removed_at > REMOVAL_GRACE):
                row.removed_at = None
            counts["adopted"] += _settle_pool(row, n, install_pools.get(n.name))
        for name, row in list(rows.items()):
            if name in seen:
                continue
            expired = row.last_seen and now - row.last_seen > MISSING_RETENTION
            if row.removed_at or expired:
                await session.delete(row)
                counts["removed"] += 1
            elif row.status != "Missing":
                row.status = "Missing"
                counts["missing"] += 1
        await session.flush()
        steps = await plan_label_steps(session, nodes)
        for step in steps:
            rows[step.node].labels_applied = step.applied
        _report_node_conditions([rows[name] for name in seen], counts)
        await session.commit()
    return steps


def _settle_pool(row: NodeSpec, n: NodeInfo, install_pool: str | None) -> int:
    """Give a node without a pool the one that is due: the pool the install under way on it
    resolved, else the pool of the label it carries (the label's prefix is writable by the
    platform and cluster admins only). Returns 1 for the latter."""
    if row.pool is not None:
        return 0
    if install_pool:
        service.assign_pool(row, install_pool)
        return 0
    if n.pool_label in POOLS:
        service.assign_pool(row, n.pool_label)
        logger.warning("node_pool_adopted", node=n.name, pool=n.pool_label)
        return 1
    return 0


def _sells_no_card(row: NodeSpec) -> bool:
    """A Ready shared node that carries its labels and still registered no card."""
    return (
        row.pool == POOL_HAMI and row.labels_applied and row.status == "Ready" and not row.gpu_cards
    )


def _report_node_conditions(rows: list[NodeSpec], counts: dict[str, int]) -> None:
    """Standing metrics + logs: mig nodes whose layout mig-manager failed to apply, shared nodes
    that registered no card, and nodes whose type would resolve to another pool today (reported,
    never switched)."""
    NODE_MIG_CONFIG_FAILED.clear()
    drifted = 0
    for row in rows:
        if row.pool == POOL_MIG and row.mig_state == MIG_STATE_FAILED:
            NODE_MIG_CONFIG_FAILED.labels(node=row.node_name).set(1)
            counts["mig_failed"] += 1
            logger.error(
                "node_mig_config_failed",
                node=row.node_name,
                profile=row.mig_profile,
                hint="mig-manager could not apply the layout; the node sells nothing until it"
                " reports success (see the nodes runbook)",
            )
        if _sells_no_card(row):
            logger.error(
                "hami_node_not_registered",
                node=row.node_name,
                hint="the shared node registered no card: it sells nothing until the HAMi"
                " device plugin registers them",
            )
        expected = service.expected_pool(row)
        if row.pool and expected and expected != row.pool:
            drifted += 1
            logger.warning("node_pool_drift", node=row.node_name, pool=row.pool, expected=expected)
    counts["pool_drift"] = drifted
    NODE_POOL_DRIFT.set(drifted)


async def _quarantine_unenrolled(
    sm: async_sessionmaker[AsyncSession],
    nodes: list[NodeInfo],
    counts: dict[str, int],
) -> None:
    """Unenrolled isolation: non-infra, no enrollment row and no pool → request cordon (not
    repeated once requested). The metric is reset every round."""
    async with sm() as session:
        enrolled = await _enrolled_node_names(session)
        rows = {r.node_name: r for r in (await session.execute(select(NodeSpec))).scalars()}
        unenrolled: list[str] = []
        to_cordon: list[str] = []
        for n in nodes:
            row = rows.get(n.name)
            if n.infra or n.name in enrolled or (row is not None and row.pool):
                continue
            unenrolled.append(n.name)
            if row is None or row.desired_unschedulable is not True:
                to_cordon.append(n.name)
        for name in to_cordon:
            await service.request_cordon(
                session, name, unschedulable=True, reason=UNENROLLED_CORDON_REASON
            )
            counts["unenrolled_cordoned"] += 1
    NODE_UNENROLLED.set(len(unenrolled))
    for name in unenrolled:
        logger.error(
            "node_unenrolled",
            node=name,
            hint="a node without an enrollment joined the cluster and was cordoned; verify its"
            " origin, then decommission or enroll it",
        )


def _node_model(
    row: NodeSpec, n: NodeInfo, enrolled: dict[str, Any]
) -> tuple[str | None, str | None, int]:
    """(canonical model, raw name, VRAM GB) from the first source that canonicalises: enrollment,
    GFD label, the existing row; VRAM-qualified where the source reports memory. Without a
    recognised source the first raw name is kept."""
    sources = (
        (str(enrolled.get("raw") or ""), int(enrolled.get("vram_gb") or 0)),
        (n.gpu_model_label, round(n.gpu_memory_mib / 1024)),
        (row.gpu_model_raw or "", row.vram_gb or 0),
    )
    for raw, vram in sources:
        canonical = qualify_gpu_model(canonical_gpu_model(raw), vram)
        if canonical:
            return canonical, raw, vram
    raw = next((r for r, _ in sources if r), "")
    return None, raw or None, next((v for _, v in sources if v), 0)


def _mig_observation(n: NodeInfo, canonical: str | None) -> tuple[str | None, int, int]:
    """(profile, slices, cards) of a node: the single advertised MIG profile with the cards
    derived from its slice count, or the whole-card count when the node advertises no (or more
    than one) profile."""
    profile = next(iter(n.mig_slices)) if len(n.mig_slices) == 1 else None
    found = mig_profile(canonical, profile) if profile else None
    if profile is None or found is None:
        return profile, 0, n.gpu_total
    slices = n.mig_slices[profile]
    return profile, slices, slices // found.slices_per_gpu


def _upsert_node_spec(row: NodeSpec, n: NodeInfo, enrolled: dict[str, Any], now: datetime) -> None:
    """Merge the K8s node view and the enrollment into the inventory row (everything but the
    pool)."""
    canonical, raw, vram = _node_model(row, n, enrolled)
    row.gpu_model_raw = raw
    row.gpu_model = canonical
    profile, slices, cards = _mig_observation(n, canonical)
    row.mig_profile = profile
    row.mig_slices = slices
    row.mig_state = n.mig_state or None
    row.gpu_count = cards
    row.gpu_cards = [{"uuid": c.uuid, "vram_mb": c.vram_mb, "slots": c.slots} for c in n.gpu_cards]
    row.vram_gb = vram or default_vram_gb(canonical)
    row.vcpu = n.vcpu
    row.mem_gb = n.mem_gb
    row.disk_gb = n.disk_gb
    row.tenant_cpu_m = n.tenant_cpu_m
    row.tenant_mem_mi = n.tenant_mem_mi
    row.tenant_disk_gi = n.tenant_disk_gi
    row.fabric_vfs = n.fabric_vfs
    row.driver_version = (
        n.driver_version_label or enrolled.get("driver_version") or row.driver_version
    )
    row.cuda_version = n.cuda_version_label or enrolled.get("cuda_version") or row.cuda_version
    row.arch = n.arch or row.arch
    row.infra = n.infra
    row.status = n.status
    row.last_seen = now


async def _apply_labels(
    orch: Orchestrator, steps: list[LabelStep], counts: dict[str, int]
) -> set[str]:
    """Write each node's next label step; a failure does not block the next node. Returns the
    nodes that carry their pool's label once the round's writes are done."""
    labelled: set[str] = set()
    for step in steps:
        if step.labels:
            if await apply_label_step(orch, step):
                counts["labels_written"] += 1
            else:
                counts["label_failed"] += 1
                continue
        if step.pool and (step.writes_pool or step.observed == step.pool):
            labelled.add(step.node)
    return labelled


async def _mark_joined(
    sm: async_sessionmaker[AsyncSession],
    nodes: list[NodeInfo],
    labelled: set[str],
    counts: dict[str, int],
) -> None:
    """An install is joined once its node is Ready and carries its pool's label; without the
    label the next pass tries again."""
    ready = {n.name for n in nodes if n.status == "Ready"} & labelled
    if not ready:
        return
    async with sm() as session:
        rows = (
            await session.execute(
                select(NodeEnrollment)
                .where(
                    NodeEnrollment.status.in_(JOINING_STATUSES),
                    NodeEnrollment.node_name.in_(ready),
                )
                .with_for_update(skip_locked=True)
            )
        ).scalars()
        for row in rows:
            service.transition_enrollment(row, "joined", phase="joined")
            counts["joined"] += 1
            logger.info("node_joined", node=row.node_name, pool=row.pool)
        await session.commit()


async def _converge_cordon(
    sm: async_sessionmaker[AsyncSession],
    orch: Orchestrator,
    nodes: list[NodeInfo],
    counts: dict[str, int],
) -> None:
    """Converge the cordon desired state per node; a failure does not block the next node."""
    async with sm() as session:
        desired_rows = list(
            (
                await session.execute(
                    select(NodeSpec).where(NodeSpec.desired_unschedulable.is_not(None))
                )
            ).scalars()
        )
    actual = {n.name: n.status for n in nodes}
    for row in desired_rows:
        actual_cordoned = actual.get(row.node_name) == "Cordoned"
        if actual.get(row.node_name) is None or actual_cordoned == row.desired_unschedulable:
            continue
        try:
            await orch.set_node_unschedulable(row.node_name, bool(row.desired_unschedulable))
        except Exception:
            logger.warning("node_cordon_converge_failed", node=row.node_name)
            continue
        counts["cordon_converged"] += 1
        logger.info(
            "node_cordon_converged", node=row.node_name, unschedulable=row.desired_unschedulable
        )
