"""Node spec patrol: read K8s, converge the inventory in one transaction, isolate unenrolled nodes,
then converge labels and cordon.

Model: the first source that canonicalises (enrollment nvidia-smi, GFD label, existing); driver /
CUDA versions prefer the GFD label. A mig node counts cards from its advertised slices.
Pinned pool: desired_pool > enrollment; labels converge through nodes/labels.py. A pool the type
would resolve to differently today is only reported (drift).
Unenrolled isolation: non-infra nodes without an enrollment row, desired pool or pool label get a
cordon request.
Removed nodes: the cluster's refusal list is converged to node_removals every round.
"""

import math
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.gpu_adapter import MIG_STATE_FAILED, POOL_MIG
from app.core.gpu_models import canonical_gpu_model, default_vram_gb, mig_profile, qualify_gpu_model
from app.core.k8s import K8sOrchestrator, get_orchestrator, health
from app.core.k8s.base import GPU_MODEL_NODE_LABEL, ClusterProbe, NodeInfo
from app.core.locks import LockKey, advisory_lock
from app.core.logging import get_logger
from app.core.metrics import (
    LIGHT_DISTRO_IN_PROD,
    NODE_MIG_CONFIG_FAILED,
    NODE_POOL_DRIFT,
    NODE_POOL_LABEL_MISMATCH_TOTAL,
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


async def _enrollment_specs(session: AsyncSession) -> dict[str, dict[str, Any]]:
    """Spec snapshot from the enrollment (model / VRAM / driver / CUDA), joined rows only; pool
    membership goes through nodes/labels.enrolled_pools."""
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


async def _enrolled_node_names(session: AsyncSession) -> set[str]:
    """Node names with an enrollment row in any status; bootstrap already stores node_name, so nodes
    still installing are included."""
    rows = (
        await session.execute(
            select(NodeEnrollment.node_name).where(NodeEnrollment.node_name.is_not(None))
        )
    ).scalars()
    return {name for name in rows if name}


def _unlabeled(pool_label: str | None) -> bool:
    return pool_label in (None, "", "unknown")


UNENROLLED_CORDON_REASON = (
    "unenrolled node joined the cluster; scheduling stopped automatically pending review"
)


@dataclass
class _Plan:
    """Model label work items are (node, model); steps are the pool and MIG label writes."""

    labels: list[tuple[str, str]] = field(default_factory=list)
    steps: list[LabelStep] = field(default_factory=list)


async def node_spec_patrol(sm: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    """One patrol round, returns action counts."""
    counts = {
        "upserted": 0,
        "missing": 0,
        "removed": 0,
        "labeled": 0,
        "label_failed": 0,
        "probe_ok": 0,
        "cordon_converged": 0,
        "pool_label_corrected": 0,
        "pool_mismatch_cordoned": 0,
        "unenrolled_cordoned": 0,
        "mig_failed": 0,
        "pool_drift": 0,
        "bar_converged": 0,
    }
    async with advisory_lock(sm, LockKey.NODE_SPEC_PATROL) as got:
        if not got:
            return counts
        orch = get_orchestrator()
        probe = await orch.probe_cluster()
        if not probe.api_reachable:
            async with sm() as session:
                await service.save_cluster_probe(session, probe)
                await session.commit()
            logger.warning("cluster_probe_unreachable", error=probe.error)
            return counts
        counts["probe_ok"] = 1
        probe = await _merge_prometheus_facts(probe)
        _report_light_distro(probe)
        nodes = await orch.list_nodes(include_unlabeled=True)
        plan = await _converge_ledger(sm, probe, nodes, counts)
        await _quarantine_unenrolled(sm, nodes, counts)
        await _sync_model_labels(sm, orch, plan.labels, counts)
        await _fix_pool_labels(sm, orch, plan.steps, counts)
        await _converge_cordon(sm, orch, nodes, counts)
        await _converge_bars(sm, orch, counts)
    return counts


async def _converge_bars(
    sm: async_sessionmaker[AsyncSession], orch: K8sOrchestrator, counts: dict[str, int]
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


async def _converge_ledger(
    sm: async_sessionmaker[AsyncSession],
    probe: ClusterProbe,
    nodes: list[NodeInfo],
    counts: dict[str, int],
) -> _Plan:
    """Converge the probe cache and inventory in one transaction, return the K8s write work items;
    vanished nodes become Missing or are deleted past retention, removed ones are deleted at once.
    A removed node still in the cluster after the grace, or installed again, is listed again."""
    plan = _Plan()
    now = now_utc()
    async with sm() as session:
        await service.save_cluster_probe(session, probe)
        enroll = await _enrollment_specs(session)
        rows = {r.node_name: r for r in (await session.execute(select(NodeSpec))).scalars()}
        seen: set[str] = set()
        for n in nodes:
            seen.add(n.name)
            row = rows.get(n.name)
            if row is None:
                row = NodeSpec(node_name=n.name, status=n.status, last_seen=now)
                session.add(row)
                rows[n.name] = row
            canonical = _upsert_node_spec(row, n, enroll.get(n.name, {}), now)
            counts["upserted"] += 1
            if row.removed_at and (n.name in enroll or now - row.removed_at > REMOVAL_GRACE):
                row.removed_at = None
            if canonical and n.model_label_current != canonical:
                row.label_synced = False
                plan.labels.append((n.name, canonical))
            else:
                row.label_synced = bool(canonical)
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
        plan.steps = await plan_label_steps(session, nodes)
        _report_node_conditions([rows[name] for name in seen], counts)
        await session.commit()
    return plan


def _report_node_conditions(rows: list[NodeSpec], counts: dict[str, int]) -> None:
    """Standing metrics + logs: mig nodes whose layout mig-manager failed to apply, and nodes
    whose type would resolve to another pool today (reported, never switched)."""
    NODE_MIG_CONFIG_FAILED.clear()
    drifted = 0
    for row in rows:
        if row.pool_label == POOL_MIG and row.mig_state == MIG_STATE_FAILED:
            NODE_MIG_CONFIG_FAILED.labels(node=row.node_name).set(1)
            counts["mig_failed"] += 1
            logger.error(
                "node_mig_config_failed",
                node=row.node_name,
                profile=row.mig_profile,
                hint="mig-manager could not apply the layout; the node sells nothing until it"
                " reports success (see the nodes runbook)",
            )
        pinned = row.desired_pool or row.pool_label
        expected = service.expected_pool(row)
        if pinned and expected and expected != pinned:
            drifted += 1
            logger.warning("node_pool_drift", node=row.node_name, pinned=pinned, expected=expected)
    counts["pool_drift"] = drifted
    NODE_POOL_DRIFT.set(drifted)


async def _quarantine_unenrolled(
    sm: async_sessionmaker[AsyncSession],
    nodes: list[NodeInfo],
    counts: dict[str, int],
) -> None:
    """Unenrolled isolation: non-infra, no enrollment row, no desired pool and no pool label →
    request cordon (not repeated once requested);
    a pool label without an enrollment only warns (the protected prefix is writable by the platform
    /
    admins only). The metric is reset every round."""
    async with sm() as session:
        enrolled = await _enrolled_node_names(session)
        rows = {r.node_name: r for r in (await session.execute(select(NodeSpec))).scalars()}
        unenrolled: list[str] = []
        to_cordon: list[str] = []
        for n in nodes:
            row = rows.get(n.name)
            if n.infra or n.name in enrolled or (row is not None and row.desired_pool):
                continue
            if not _unlabeled(n.pool_label):
                logger.warning("node_pool_label_without_enrollment", node=n.name, pool=n.pool_label)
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


def _mig_observation(n: NodeInfo, canonical: str | None) -> tuple[str | None, int, int, int, int]:
    """(profile, slices, slices used, cards, cards used) of a node: the single advertised MIG
    profile with cards derived from the slice counts, or the whole-card counts when the node
    advertises no (or more than one) profile."""
    profile = next(iter(n.mig_slices)) if len(n.mig_slices) == 1 else None
    found = mig_profile(canonical, profile) if profile else None
    if profile is None or found is None:
        return profile, 0, 0, n.gpu_total, n.gpu_used
    slices = n.mig_slices[profile]
    used = min(slices, n.mig_slices_used.get(profile, 0))
    return (
        profile,
        slices,
        used,
        slices // found.slices_per_gpu,
        math.ceil(used / found.slices_per_gpu),
    )


def _upsert_node_spec(
    row: NodeSpec, n: NodeInfo, enrolled: dict[str, Any], now: datetime
) -> str | None:
    """Merge the K8s node view and the enrollment into the inventory row; returns the canonical
    model (None when unknown)."""
    canonical, raw, vram = _node_model(row, n, enrolled)
    unlabeled = not n.pool_label or n.pool_label == "unknown"
    row.pool_label = None if unlabeled else n.pool_label
    row.unlabeled = unlabeled
    row.gpu_model_raw = raw
    row.gpu_model = canonical
    profile, slices, slices_used, cards, cards_used = _mig_observation(n, canonical)
    row.mig_profile = profile
    row.mig_slices = slices
    row.mig_slices_used = slices_used
    row.mig_state = n.mig_state or None
    row.gpu_count = cards
    row.gpu_used = cards_used
    row.vram_gb = vram or default_vram_gb(canonical)
    row.vcpu = n.vcpu
    row.mem_gb = n.mem_gb
    row.disk_gb = n.disk_gb
    row.driver_version = (
        n.driver_version_label or enrolled.get("driver_version") or row.driver_version
    )
    row.cuda_version = n.cuda_version_label or enrolled.get("cuda_version") or row.cuda_version
    row.arch = n.arch or row.arch
    row.infra = n.infra
    row.status = n.status
    row.last_seen = now
    return canonical


async def _sync_model_labels(
    sm: async_sessionmaker[AsyncSession],
    orch: K8sOrchestrator,
    labels: list[tuple[str, str]],
    counts: dict[str, int],
) -> None:
    """Write the canonical model label per node, marking label_synced on success; a failure does not
    block the next node."""
    for name, canonical in labels:
        try:
            await orch.set_node_labels(name, {GPU_MODEL_NODE_LABEL: canonical})
        except Exception:
            counts["label_failed"] += 1
            logger.warning("node_label_sync_failed", node=name, model=canonical)
            continue
        async with sm() as session:
            row = (
                await session.execute(select(NodeSpec).where(NodeSpec.node_name == name))
            ).scalar_one_or_none()
            if row is not None:
                row.label_synced = True
                await session.commit()
        counts["labeled"] += 1


async def _fix_pool_labels(
    sm: async_sessionmaker[AsyncSession],
    orch: K8sOrchestrator,
    steps: list[LabelStep],
    counts: dict[str, int],
) -> None:
    """Write each node's next pool / MIG label step; tampered nodes request cordon first,
    unlabeled nodes only get their labels."""
    for step in steps:
        if step.tampered:
            NODE_POOL_LABEL_MISMATCH_TOTAL.inc()
            async with sm() as session:
                row = (
                    await session.execute(select(NodeSpec).where(NodeSpec.node_name == step.node))
                ).scalar_one_or_none()
                if row is not None and row.desired_unschedulable is not True:
                    await service.request_cordon(
                        session,
                        step.node,
                        unschedulable=True,
                        reason=(
                            f"pool label changed manually (node has {step.observed_pool}, platform"
                            f" expects {step.wanted_pool}), scheduling stopped automatically"
                            " pending review"
                        ),
                    )
                    counts["pool_mismatch_cordoned"] += 1
        if not await apply_label_step(orch, step):
            continue
        counts["pool_label_corrected"] += 1
        if not step.tampered:
            logger.info("node_pool_label_applied", node=step.node, pool=step.wanted_pool)
            continue
        logger.warning(
            "node_pool_label_corrected",
            node=step.node,
            pool=step.wanted_pool,
            observed=step.observed_pool,
            hint="the pool label was changed by a writer other than the platform; reset to the"
            " desired pool and cordoned; find out who has Node write access",
        )


async def _converge_cordon(
    sm: async_sessionmaker[AsyncSession],
    orch: K8sOrchestrator,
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
