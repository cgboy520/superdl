"""Node enrollment, node types and the cluster capability view.

Operators pick a node's type (tier); the pool is derived from it and the GPU model
(core/gpu_adapter) at bootstrap or at a type switch and then stays pinned.
Enrollment, progress and guard tokens are stored as HMAC digests only; bootstrap requires pending,
progress reports use their own token, the guard token only answers whether the node was removed.
Anonymous resolution returns 404 for invalid, expired or terminal tokens alike.
Removing a node bars its name at registration (node_removals → the cluster's refusal list) until
a new install command is run on the machine.
"""

import asyncio
import math
import secrets
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal, cast

from fastapi import status as http_status
from sqlalchemy import CursorResult, delete, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.core.ceph import GIB
from app.core.ceph.status import StorageStatus, get_storage_status, storage_ready
from app.core.config import get_settings
from app.core.crypto import hash_node_token, hash_node_token_candidates
from app.core.errors import AppError, ErrorCode, conflict, not_found
from app.core.gpu_adapter import (
    BLOCK_MODEL_UNKNOWN,
    GPU_POOLS,
    GPU_TIERS,
    MIG_STATE_FAILED,
    MIG_STATE_SUCCESS,
    POOL_CPU,
    POOL_HAMI,
    POOL_KATA,
    POOL_MIG,
    POOLS,
    TIER_CPU,
    TIERS,
    resolve_pool,
    tier_block,
    tier_of_pool,
)
from app.core.gpu_models import (
    canonical_gpu_model,
    mig_profile,
    model_matches,
    qualify_gpu_model,
)
from app.core.idempotency import find_replay
from app.core.k8s import get_orchestrator
from app.core.k8s.base import (
    KATA_RUNTIME_CLASS,
    POOL_NODE_LABEL,
    ClusterProbe,
    ComponentFact,
    ComponentFacts,
    component_facts_from_json,
    component_facts_to_json,
    derive_distro,
)
from app.core.logging import get_logger
from app.core.outbox import enqueue
from app.core.placement import CARD_POINTS, Card, Room
from app.core.platform_config import RuntimeConfig, get_runtime_config
from app.core.ratelimit import check_rate_limit
from app.core.registry import parse_proxy_projects
from app.core.timeutil import now_utc
from app.modules.nodes.models import (
    ClusterStatus,
    MigLayout,
    NodeEnrollment,
    NodeRemoval,
    NodeSpec,
)
from app.modules.nodes.schemas import (
    ClusterComponentOut,
    ComponentFactOut,
    ComponentKey,
    ComponentObjectOut,
    ComponentProbeOut,
    ComponentStateOut,
    EnrollmentCreate,
    NodeMigOut,
    NodeTypeOptionOut,
)
from app.modules.orchestrator import (
    queries as orchestrator_queries,
    transitions as orchestrator_transitions,
)
from app.modules.orchestrator.queries import NodeUse

logger = get_logger(__name__)

TOKEN_PREFIX = "sdln_"
PROGRESS_TOKEN_PREFIX = "sdlp_"
GUARD_TOKEN_PREFIX = "sdlg_"
TERMINAL_STATUSES = frozenset({"joined", "failed", "expired", "revoked"})
REGENERATABLE_STATUSES = frozenset({"pending", "expired", "failed"})

_ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"installing", "expired", "revoked", "failed"}),
    "installing": frozenset({"rebooting", "joining", "failed", "revoked", "joined", "expired"}),
    "rebooting": frozenset({"installing", "joining", "failed", "revoked", "joined", "expired"}),
    "joining": frozenset({"joined", "failed", "revoked", "expired"}),
    "joined": frozenset({"revoked"}),
    "failed": frozenset({"revoked"}),
    "expired": frozenset({"revoked"}),
}


def transition_enrollment(
    enrollment: NodeEnrollment,
    new_status: str,
    *,
    phase: str | None = None,
    error: str | None = None,
    error_code: str | None = None,
) -> None:
    """Move the enrollment status along an allowed edge, 409 on an illegal edge; same status = no
    update; no commit. error_code is a key of core/opscopy.ENROLL_FAILURES."""
    if enrollment.status == new_status:
        return
    allowed = _ALLOWED_TRANSITIONS.get(enrollment.status, frozenset())
    if new_status not in allowed:
        raise conflict(
            key="nodes.enrollTransition",
            params={"from": enrollment.status, "to": new_status},
        )
    enrollment.status = new_status
    if phase is not None:
        enrollment.phase = phase
    if error is not None:
        enrollment.error = error
        enrollment.error_code = error_code
    if new_status == "joined":
        enrollment.joined_at = now_utc()
    logger.info(
        "node_enrollment_transition",
        enrollment_id=enrollment.id,
        to=new_status,
        phase=enrollment.phase,
    )


def _new_token(prefix: str = TOKEN_PREFIX) -> tuple[str, str]:
    token = prefix + secrets.token_urlsafe(32)
    return token, hash_node_token(token)


def enrollment_commands(token: str) -> tuple[str, str]:
    """The two enrollment command forms: piped / download-then-review. The token goes through stdin
    into a 0600 file, never into argv."""
    base = get_settings().public_base_url.rstrip("/")
    script_url = f"{base}/api/v1/node-enroll/script"
    token_file = "/run/superdl-join.token"
    load = f"echo '{token}' | sudo sh -c 'umask 077; cat > {token_file}; "
    cleanup = f"; s=$?; rm -f {token_file}; exit $s'"
    curl_cmd = f"{load}curl -fsSL {script_url} | bash -s -- --token-file {token_file}{cleanup}"
    wget_cmd = (
        f"wget -qO node-join.sh {script_url} && "
        f"{load}bash node-join.sh --token-file {token_file}{cleanup}"
    )
    return curl_cmd, wget_cmd


async def require_cluster_config(session: AsyncSession) -> RuntimeConfig:
    """Precondition for creating an enrollment token: the cluster group must be configured,
    otherwise 409."""
    cfg = await get_runtime_config(session)
    if not cfg.cluster_server_url or not cfg.cluster_join_token:
        raise conflict(key="nodes.clusterNotConfigured")
    return cfg


async def create_enrollment(
    session: AsyncSession,
    data: EnrollmentCreate,
    *,
    created_by: int,
    idempotency_key: str | None,
) -> tuple[NodeEnrollment, str]:
    """Create an enrollment token. Idempotency-Key replay: no new row, the row's token is rotated
    and returned."""
    await require_cluster_config(session)
    if idempotency_key:
        existing = await find_replay(
            session,
            NodeEnrollment,
            owner_col=NodeEnrollment.created_by,
            owner_id=created_by,
            key=idempotency_key,
        )
        if existing is not None:
            if existing.status not in REGENERATABLE_STATUSES:
                raise conflict(key="nodes.regenerateNotAllowed", params={"status": existing.status})
            token, existing.token_hash = _new_token()
            existing.progress_token_hash = None
            existing.guard_token_hash = None
            await session.commit()
            await session.refresh(existing)
            return existing, token

    enrollment, token = _add_enrollment(
        session, data, created_by=created_by, idempotency_key=idempotency_key
    )
    await session.commit()
    await session.refresh(enrollment)
    return enrollment, token


def _add_enrollment(
    session: AsyncSession,
    data: EnrollmentCreate,
    *,
    created_by: int,
    idempotency_key: str | None,
) -> tuple[NodeEnrollment, str]:
    """Add an enrollment row, returning the row and the token plaintext visible this once; no
    commit."""
    token, token_hash = _new_token()
    enrollment = NodeEnrollment(
        token_hash=token_hash,
        tier=data.tier,
        hostname=data.hostname,
        note=data.note,
        expires_at=now_utc() + timedelta(hours=data.ttl_hours),
        created_by=created_by,
        idempotency_key=idempotency_key,
    )
    session.add(enrollment)
    return enrollment, token


async def list_enrollments(
    session: AsyncSession, *, active_only: bool = False
) -> list[NodeEnrollment]:
    rows = list(
        (await session.execute(select(NodeEnrollment).order_by(NodeEnrollment.id.desc()))).scalars()
    )
    if not active_only:
        return rows
    now = now_utc()
    out: list[NodeEnrollment] = []
    for r in rows:
        if r.status == "revoked":
            continue
        if r.status == "joined":
            continue
        if r.status == "expired" and r.updated_at < now - timedelta(days=7):
            continue
        out.append(r)
    return out


async def get_enrollment(session: AsyncSession, enrollment_id: int) -> NodeEnrollment:
    row = await session.get(NodeEnrollment, enrollment_id)
    if row is None:
        raise not_found(key="nodes.enrollmentNotFound")
    return row


async def regenerate_enrollment(
    session: AsyncSession, enrollment_id: int, *, ttl_hours: int = 24
) -> tuple[NodeEnrollment, str]:
    """Issue a new token: pending/expired/failed only."""
    await require_cluster_config(session)
    enrollment = await get_enrollment(session, enrollment_id)
    if enrollment.status not in REGENERATABLE_STATUSES:
        raise conflict(key="nodes.regenerateNotAllowed", params={"status": enrollment.status})
    token, enrollment.token_hash = _new_token()
    enrollment.progress_token_hash = None
    enrollment.guard_token_hash = None
    enrollment.pool = None
    enrollment.status = "pending"
    enrollment.phase = None
    enrollment.error = None
    enrollment.error_code = None
    enrollment.expires_at = now_utc() + timedelta(hours=ttl_hours)
    await session.commit()
    await session.refresh(enrollment)
    return enrollment, token


async def revoke_enrollment(session: AsyncSession, enrollment_id: int) -> NodeEnrollment:
    """Void an install command, or dismiss one that failed or expired; a joined enrollment ends
    only with the removal of its node."""
    enrollment = await get_enrollment(session, enrollment_id)
    if enrollment.status in ("joined", "revoked"):
        raise conflict(key="nodes.alreadyTerminal", params={"status": enrollment.status})
    transition_enrollment(enrollment, "revoked")
    await session.commit()
    await session.refresh(enrollment)
    return enrollment


async def _assert_node_empty(session: AsyncSession, node_name: str) -> None:
    """409 while instances run on the node (stopped ones do not count: one that kept its place
    there is placed again when it starts)."""
    active = await orchestrator_queries.count_active_instances_on_node(session, node_name)
    if active:
        raise conflict(key="nodes.nodeHasInstances", params={"count": active})


#: The inventory stops answering for node readiness once the node pass is this far behind.
NODE_VIEW_MAX_AGE = timedelta(minutes=3)


def assign_pool(row: NodeSpec, pool: str) -> bool:
    """The one place a node's pool is set; its labels follow on the next label step. Returns
    whether the pool changed; unknown pools raise ValueError."""
    if pool not in POOLS:
        raise ValueError(f"unknown pool: {pool}")
    if row.pool == pool:
        return False
    logger.info("node_pool_assigned", node=row.node_name, pool=pool, previous=row.pool)
    row.pool = pool
    row.labels_applied = False
    return True


async def switch_node_tier(
    session: AsyncSession, node_name: str, *, tier: str
) -> tuple[NodeSpec, str, str]:
    """Under the inventory row lock, check the node is empty and the type's pool and runtime are
    valid, write cordon and the pool in one transaction, enqueue the switch and commit.

    Returns (inventory row, previous pool, target pool). The target pool is resolved from the
    type and the node's model; re-applying the node's own type applies a pool the resolver now
    gives (nodes.typeUnchanged only when the pool would not change).
    """
    row = (
        await session.execute(
            select(NodeSpec).where(NodeSpec.node_name == node_name).with_for_update()
        )
    ).scalar_one_or_none()
    if row is None:
        raise not_found(key="nodes.nodeNotFound")
    current = row.pool
    # the observed card count drops to 0 when the target pool's components fail to start, so a node
    # already in a GPU pool must keep a way back
    if (
        tier not in GPU_TIERS
        or current == POOL_CPU
        or (row.gpu_count <= 0 and current not in GPU_POOLS)
    ):
        raise conflict(key="nodes.typeNotSwitchable")
    block = tier_block(tier, row.gpu_model)
    if block is not None:
        raise conflict(
            key="nodes.typeModelUnknown"
            if block == BLOCK_MODEL_UNKNOWN
            else "nodes.typePassthroughUnsupported",
            params={"model": row.gpu_model or row.gpu_model_raw or "-"},
        )
    pool = resolve_pool(tier, row.gpu_model)
    if current == pool:
        raise conflict(key="nodes.typeUnchanged")
    await _assert_node_empty(session, node_name)
    await require_pool_runtime(session, pool)
    await orchestrator_transitions.drop_idle_allocations(session, node_name)

    row.desired_unschedulable = True
    assign_pool(row, pool)
    enqueue(
        session,
        "node.switch_pool",
        {"node_name": node_name, "from_pool": current, "to_pool": pool},
    )
    await session.commit()
    await session.refresh(row)
    logger.warning("node_type_switch_requested", node=node_name, from_pool=current, to_pool=pool)
    return row, current or "", pool


async def decommission_node(session: AsyncSession, node_name: str, *, force: bool = False) -> int:
    """Under the inventory row lock: cordon, mark the row removed, bar the name, revoke the node's
    enrollments and enqueue the decommission in one transaction, commit, return the revoked count.

    Unreleased instances block decommissioning, force=True skips that check; a node that runs the
    platform itself is refused. The machine learns of the removal through its guard token.
    """
    row = (
        await session.execute(
            select(NodeSpec).where(NodeSpec.node_name == node_name).with_for_update()
        )
    ).scalar_one_or_none()
    if row is None:
        raise not_found(key="nodes.nodeNotFound")
    if row.infra:
        raise conflict(key="nodes.infraNode")
    if not force:
        await _assert_node_empty(session, node_name)
    await orchestrator_transitions.drop_idle_allocations(session, node_name)
    now = now_utc()
    row.desired_unschedulable = True
    row.removed_at = now
    await session.execute(
        pg_insert(NodeRemoval)
        .values(node_name=node_name, removed_at=now)
        .on_conflict_do_update(index_elements=["node_name"], set_={"removed_at": now})
    )
    enrollments = list(
        (
            await session.execute(
                select(NodeEnrollment).where(
                    or_(
                        NodeEnrollment.node_name == node_name,
                        NodeEnrollment.node_name.is_(None) & (NodeEnrollment.hostname == node_name),
                    ),
                    NodeEnrollment.status != "revoked",
                )
            )
        ).scalars()
    )
    for enrollment in enrollments:
        transition_enrollment(enrollment, "revoked", error="node decommissioned")
    enqueue(session, "node.decommission", {"node_name": node_name})
    await session.commit()
    logger.warning(
        "node_decommissioned", node=node_name, revoked_enrollments=len(enrollments), force=force
    )
    return len(enrollments)


async def _lift_removal(session: AsyncSession, hostname: str | None) -> None:
    """A new install on a removed hostname admits it again: drop its removal and enqueue the
    cluster side; no commit."""
    if not hostname:
        return
    lifted = cast(
        "CursorResult[Any]",
        await session.execute(delete(NodeRemoval).where(NodeRemoval.node_name == hostname)),
    )
    if lifted.rowcount:
        enqueue(session, "node.admit", {"node_name": hostname})


async def removed_node_names(session: AsyncSession) -> set[str]:
    """Node names the cluster must refuse at registration."""
    return set((await session.execute(select(NodeRemoval.node_name))).scalars())


async def guard_state(session: AsyncSession, token: str) -> tuple[str, bool]:
    """Answer a machine's guard token: its node name and whether the node is removed (the
    enrollment that issued the token was revoked and the name is still refused). A dismissed or
    voided install command never reads as a removal. Unknown token → 404."""
    row = await _resolve_by_hash(session, NodeEnrollment.guard_token_hash, token)
    if row is None:
        raise not_found()
    name = row.node_name or row.hostname or ""
    removed = row.status == "revoked" and await session.get(NodeRemoval, name) is not None
    return name, removed


async def request_cordon(
    session: AsyncSession, node_name: str, *, unschedulable: bool, reason: str | None = None
) -> None:
    """Update the schedulable desired state of an existing node and commit a node.cordon task;
    reason is the platform's own note when a patrol cordons."""
    row = (
        await session.execute(select(NodeSpec).where(NodeSpec.node_name == node_name))
    ).scalar_one_or_none()
    if row is not None:
        row.desired_unschedulable = unschedulable
    enqueue(
        session,
        "node.cordon",
        {"node_name": node_name, "unschedulable": unschedulable, "reason": reason},
    )
    await session.commit()


def _check_usable(row: NodeEnrollment | None) -> NodeEnrollment:
    """Shared gate: invalid / terminal / expired → 404; the request path only rejects, never
    transitions; the reconciler marks expired."""
    if row is None or row.status in TERMINAL_STATUSES or row.expires_at < now_utc():
        raise not_found()
    return row


async def _resolve_by_hash(
    session: AsyncSession,
    column: InstrumentedAttribute[str | None],
    token: str,
    *,
    for_update: bool = False,
) -> NodeEnrollment | None:
    """Fetch the row by HMAC candidates (crypto.py); for_update takes the row lock."""
    stmt = select(NodeEnrollment).where(column.in_(hash_node_token_candidates(token))).limit(1)
    if for_update:
        stmt = stmt.with_for_update()
    return (await session.execute(stmt)).scalar_one_or_none()


async def _resolve_token(session: AsyncSession, token: str) -> NodeEnrollment:
    """Enrollment token (for bootstrap): fetch by hash with FOR UPDATE, so of concurrent bootstraps
    only one consumes it."""
    row = await _resolve_by_hash(session, NodeEnrollment.token_hash, token, for_update=True)
    return _check_usable(row)


async def _resolve_progress_token(session: AsyncSession, token: str) -> NodeEnrollment:
    """Progress token (for progress reports): fetched by progress_token_hash only, the enrollment
    token cannot report."""
    row = await _resolve_by_hash(session, NodeEnrollment.progress_token_hash, token)
    return _check_usable(row)


def gpu_entry_vram_gb(entry: dict[str, Any]) -> int:
    """VRAM GB of a gpu_info entry {name, memory_mib?}; no memory_mib → 0."""
    mib = entry.get("memory_mib")
    if isinstance(mib, (int, float)) and mib > 0:
        return round(float(mib) / 1024)
    return 0


def reported_gpu_model(gpu_info: list[dict[str, Any]]) -> tuple[str | None, str]:
    """(canonical model, raw name) of the first reported card that canonicalises, VRAM-qualified
    when the entry carries memory; (None, first raw name) when none does."""
    for entry in gpu_info:
        raw = str(entry.get("name") or "")
        canonical = qualify_gpu_model(canonical_gpu_model(raw), gpu_entry_vram_gb(entry))
        if canonical:
            return canonical, raw
    return None, str(gpu_info[0].get("name") or "") if gpu_info else ""


def enrollment_pool(tier: str, gpu_details: list[dict[str, Any]]) -> str:
    """The pool a joining node lands in. 409 when the reported cards cannot serve the type: none
    reported, more than one recognised model, or (dedicated) a model that is unrecognised or
    cannot be passed through whole."""
    if tier == TIER_CPU:
        return POOL_CPU
    if not gpu_details:
        raise conflict(key="nodes.enrollNoGpu")
    models = {
        qualify_gpu_model(canonical_gpu_model(str(e.get("name") or "")), gpu_entry_vram_gb(e))
        for e in gpu_details
    } - {None}
    if len(models) > 1:
        raise conflict(
            key="nodes.enrollMixedModels", params={"models": ", ".join(sorted(map(str, models)))}
        )
    model = next(iter(models), None)
    block = tier_block(tier, model)
    if block is not None:
        raise conflict(
            key="nodes.enrollModelUnknown"
            if block == BLOCK_MODEL_UNKNOWN
            else "nodes.enrollPassthroughUnsupported",
            params={"model": model or str(gpu_details[0].get("name") or "-")},
        )
    return resolve_pool(tier, model)


async def bootstrap(
    session: AsyncSession,
    token: str,
    *,
    hostname: str,
    os_info: dict[str, Any],
    gpu_details: list[dict[str, Any]],
    client_ip: str | None,
) -> tuple[NodeEnrollment, RuntimeConfig, str, str]:
    """Check the pending enrollment and hostname, derive the pool from the type and the reported
    cards (a node already in the inventory takes it at once, a new one when it appears), move to
    installing, admit the hostname again if it was removed, and commit; return the enrollment,
    runtime configuration, progress token and guard token.

    A hostname mismatch, or cards that cannot serve the type, commit failed and return 409; the
    caller must restrict the configuration fields handed out.
    """
    row = await _resolve_token(session, token)
    if row.status != "pending":
        raise not_found()
    if row.hostname != hostname:
        transition_enrollment(
            row,
            "failed",
            error=f"hostname mismatch: expected {row.hostname}, reported {hostname}"
            " (token misuse guard)",
            error_code="hostname_mismatch",
        )
        await session.commit()
        raise conflict(key="nodes.hostnameMismatch")
    row.node_name = hostname
    row.reported_ip = client_ip
    row.os_info = os_info
    row.gpu_info = gpu_details
    row.last_report_at = now_utc()
    try:
        pool = enrollment_pool(row.tier, gpu_details)
    except AppError as exc:
        transition_enrollment(row, "failed", error=exc.message, error_code="type_unsupported")
        await session.commit()
        raise
    row.pool = pool
    spec = (
        await session.execute(select(NodeSpec).where(NodeSpec.node_name == hostname))
    ).scalar_one_or_none()
    if spec is not None:
        assign_pool(spec, pool)
    progress_token, row.progress_token_hash = _new_token(PROGRESS_TOKEN_PREFIX)
    guard_token, row.guard_token_hash = _new_token(GUARD_TOKEN_PREFIX)
    transition_enrollment(row, "installing", phase="bootstrap")
    await _lift_removal(session, row.hostname)
    cfg = await get_runtime_config(session)
    await session.commit()
    await session.refresh(row)
    return row, cfg, progress_token, guard_token


async def report_progress(
    session: AsyncSession,
    token: str,
    *,
    phase: str,
    state: str,
    message: str | None,
    driver_version: str | None = None,
    cuda_version: str | None = None,
) -> NodeEnrollment:
    row = await _resolve_progress_token(session, token)
    if row.status == "pending":
        raise not_found()
    row.phase = phase
    row.last_report_at = now_utc()
    versions = {
        k: v for k, v in (("driver_version", driver_version), ("cuda_version", cuda_version)) if v
    }
    if versions:
        row.os_info = {**(row.os_info or {}), **versions}
    if state == "failed":
        transition_enrollment(
            row,
            "failed",
            phase=phase,
            error=message or f"{phase} failed",
            error_code="step_failed",
        )
    elif state == "rebooting":
        transition_enrollment(row, "rebooting", phase=phase)
    elif row.status == "rebooting" and state in ("running", "ok"):
        transition_enrollment(row, "installing", phase=phase)
    if phase == "agent_start" and state == "ok" and row.status == "installing":
        transition_enrollment(row, "joining", phase=phase)
    await session.commit()
    await session.refresh(row)
    return row


async def list_node_specs(session: AsyncSession) -> list[NodeSpec]:
    """The inventory (Missing nodes and nodes without a pool included, nodes the operator removed
    left out), data source of the admin nodes page."""
    rows = (
        await session.execute(
            select(NodeSpec).where(NodeSpec.removed_at.is_(None)).order_by(NodeSpec.node_name)
        )
    ).scalars()
    return list(rows)


async def get_node_spec(session: AsyncSession, node_name: str) -> NodeSpec | None:
    rows = (
        await session.execute(select(NodeSpec).where(NodeSpec.node_name == node_name))
    ).scalars()
    return next(iter(rows), None)


async def pool_nodes(session: AsyncSession) -> list[NodeSpec]:
    """Nodes in the cluster that have a pool (any status but Missing); removed ones left out."""
    rows = (
        await session.execute(
            select(NodeSpec).where(
                NodeSpec.pool.is_not(None),
                NodeSpec.status != "Missing",
                NodeSpec.removed_at.is_(None),
            )
        )
    ).scalars()
    return list(rows)


async def nodes_not_ready(session: AsyncSession) -> dict[str, bool]:
    """Node → whether it is not Ready, as the node pass last saw the cluster. Empty (every node
    unknown) when no pass has seen it for NODE_VIEW_MAX_AGE."""
    rows = (
        await session.execute(select(NodeSpec.node_name, NodeSpec.status, NodeSpec.last_seen))
    ).all()
    newest = max((seen for _name, _status, seen in rows), default=None)
    if newest is None or now_utc() - newest > NODE_VIEW_MAX_AGE:
        return {}
    return {name: status != "Ready" for name, status, _seen in rows}


async def ready_specs(session: AsyncSession) -> list[NodeSpec]:
    """Ready nodes (listing check / capacity column basis); removed nodes are left out."""
    rows = (
        await session.execute(
            select(NodeSpec).where(NodeSpec.status == "Ready", NodeSpec.removed_at.is_(None))
        )
    ).scalars()
    return list(rows)


def matching_specs(
    specs: Iterable[NodeSpec], pool_label: str, wanted_model: str | None
) -> list[NodeSpec]:
    """Inventory rows matching "pool × canonical model" regardless of status (the single place
    deciding "same physical pool");
    wanted_model None never matches."""
    return [s for s in specs if s.pool == pool_label and model_matches(wanted_model, s.gpu_model)]


def pool_specs(specs: Iterable[NodeSpec], pools: Iterable[str]) -> list[NodeSpec]:
    """Inventory rows in any of the pools, not filtered by model or status."""
    wanted = frozenset(pools)
    return [s for s in specs if s.pool in wanted]


def node_tier(spec: NodeSpec) -> str | None:
    """The node's type, from its pool; None without one."""
    return tier_of_pool(spec.pool)


async def runtime_overheads(session: AsyncSession) -> dict[str, dict[str, int]]:
    """RuntimeClass → {"cpu_m", "mem_mi"} a Pod of the class adds to its requests, as last
    probed."""
    row = await get_cluster_status(session)
    return dict((row.runtime_overheads if row else None) or {})


def used_cards(spec: NodeSpec, use: NodeUse | None) -> int:
    """Cards of the node the allocation ledger holds, in whole cards: MIG slices by the cards
    they are cut from, shared cards by their compute share."""
    if use is None or spec.gpu_count <= 0:
        return 0
    if spec.pool == POOL_MIG:
        per_card = spec.mig_slices // spec.gpu_count
        return min(spec.gpu_count, math.ceil(use.gpus / per_card)) if per_card else 0
    return min(spec.gpu_count, use.cards)


def rooms(specs: Iterable[NodeSpec], *, side_vcpu_cap: int) -> list[Room]:
    """What each sellable node offers new instances before the allocation ledger is subtracted:
    Ready, schedulable and not asked to stop selling, in a pool and not removed. A mig node
    offers slices only once its layout is applied. CPU instances on a GPU node share
    side_vcpu_cap cores of it, with memory in the same proportion."""
    out: list[Room] = []
    for spec in specs:
        if spec.status != "Ready" or spec.desired_unschedulable:
            continue
        if spec.removed_at is not None or not spec.pool:
            continue
        room = Room(
            node=spec.node_name,
            pool=spec.pool,
            cpu_m=spec.tenant_cpu_m,
            mem_mi=spec.tenant_mem_mi,
            disk_gi=spec.tenant_disk_gi,
            gpu_model=spec.gpu_model,
            arch=spec.arch,
            fabric_vfs=spec.fabric_vfs,
        )
        if spec.pool == POOL_HAMI:
            room.cards = [
                Card(
                    uuid=str(c["uuid"]),
                    points=CARD_POINTS,
                    vram_mb=int(c.get("vram_mb") or 0),
                    slots=int(c.get("slots") or 0),
                )
                for c in spec.gpu_cards or ()
            ]
        elif spec.pool == POOL_MIG:
            room.mig_profile = spec.mig_profile
            room.gpus = spec.mig_slices if spec.mig_state == MIG_STATE_SUCCESS else 0
        else:
            room.gpus = spec.gpu_count
        if spec.pool != POOL_CPU:
            side = min(side_vcpu_cap * 1000, spec.tenant_cpu_m)
            room.side_cpu_m = side
            room.side_mem_mi = spec.tenant_mem_mi * side // max(1, spec.tenant_cpu_m)
        out.append(room)
    return out


@dataclass(frozen=True)
class TierInventory:
    """Nodes and cards of one type. gpu_ready counts cards on Ready nodes."""

    nodes_total: int = 0
    nodes_ready: int = 0
    gpu_total: int = 0
    gpu_ready: int = 0
    gpu_used: int = 0


def tier_inventory(
    specs: Iterable[NodeSpec], used: Mapping[str, NodeUse]
) -> dict[str, TierInventory]:
    """Inventory per type, every type present; nodes without a pool are left out. used is the
    allocation ledger per node."""
    acc: dict[str, list[int]] = {tier: [0, 0, 0, 0, 0] for tier in TIERS}
    for spec in specs:
        tier = node_tier(spec)
        if tier is None:
            continue
        ready = spec.status == "Ready"
        row = acc[tier]
        row[0] += 1
        row[1] += 1 if ready else 0
        row[2] += spec.gpu_count
        row[3] += spec.gpu_count if ready else 0
        row[4] += used_cards(spec, used.get(spec.node_name))
    return {tier: TierInventory(*row) for tier, row in acc.items()}


async def tier_by_node(session: AsyncSession) -> dict[str, str]:
    """node name → type for every labeled node (monitoring panels fold per-node series by it)."""
    out: dict[str, str] = {}
    for spec in await list_node_specs(session):
        tier = node_tier(spec)
        if tier is not None:
            out[spec.node_name] = tier
    return out


def expected_pool(spec: NodeSpec) -> str | None:
    """The pool the node's type resolves to for its model today; differs from the node's pool
    when the model was recognised later or the capability table changed (never applied
    automatically, re-applying the type switches it)."""
    tier = node_tier(spec)
    if tier is None:
        return None
    if tier_block(tier, spec.gpu_model) is not None:
        return spec.pool
    return resolve_pool(tier, spec.gpu_model)


def node_type_options(spec: NodeSpec) -> list[NodeTypeOptionOut]:
    """The types the node could be switched to and why each is unavailable; a CPU node has none."""
    current = spec.pool
    if current == POOL_CPU:
        return []
    no_gpu = spec.gpu_count <= 0 and current not in GPU_POOLS
    out: list[NodeTypeOptionOut] = []
    for tier in GPU_TIERS:
        pool = resolve_pool(tier, spec.gpu_model)
        blocked = tier_block(tier, spec.gpu_model)
        if no_gpu:
            blocked = "no_gpu"
        elif blocked is None and pool == current:
            blocked = "current"
        out.append(
            NodeTypeOptionOut.model_validate({"tier": tier, "pool": pool, "blocked": blocked})
        )
    return out


def node_mig_view(
    spec: NodeSpec, layouts: dict[str, str], use: NodeUse | None = None
) -> NodeMigOut | None:
    """MIG layout of a node of the mig pool: observed profile against the model's; the used
    slices come from the allocation ledger."""
    if spec.pool != POOL_MIG:
        return None
    wanted = layouts.get(spec.gpu_model or "")
    applied = spec.mig_state == MIG_STATE_SUCCESS
    state: Literal["disabled", "pending", "applied", "failed", "mismatch"]
    if spec.mig_state == MIG_STATE_FAILED:
        state = "failed"
    elif not wanted:
        state = "applied" if spec.mig_profile else "disabled"
    elif spec.mig_profile == wanted and applied:
        state = "applied"
    elif spec.mig_profile and spec.mig_profile != wanted and applied:
        state = "mismatch"
    else:
        state = "pending"
    return NodeMigOut(
        profile=spec.mig_profile,
        wanted_profile=wanted,
        state=state,
        slices_total=spec.mig_slices,
        slices_used=min(spec.mig_slices, use.gpus) if use else 0,
    )


async def mig_layouts(session: AsyncSession) -> dict[str, str]:
    """Canonical model → desired MIG profile."""
    rows = (await session.execute(select(MigLayout))).scalars()
    return {r.gpu_model: r.profile for r in rows}


async def get_mig_layout(session: AsyncSession, gpu_model: str) -> str | None:
    row = await session.get(MigLayout, gpu_model)
    return row.profile if row else None


async def set_mig_layout(session: AsyncSession, gpu_model: str, profile: str) -> bool:
    """Upsert the model's desired layout and enqueue its convergence; returns whether it changed.
    No commit: the caller's transaction (listing a SKU) carries it. The profile must be in the
    model's table."""
    if mig_profile(gpu_model, profile) is None:
        raise ValueError(f"{profile} is not a MIG profile of {gpu_model}")
    row = await session.get(MigLayout, gpu_model)
    if row is not None and row.profile == profile:
        return False
    if row is None:
        session.add(MigLayout(gpu_model=gpu_model, profile=profile))
    else:
        row.profile = profile
    enqueue(session, "node.mig_layout", {"gpu_model": gpu_model})
    logger.warning("mig_layout_set", gpu_model=gpu_model, profile=profile)
    return True


async def gpu_model_aggregates(session: AsyncSession) -> list["GpuModelAggregate"]:
    """Inventory aggregated by canonical × pool (data source of "create SKU from cluster
    resources");
    unrecognised models go into the gpu_model=None bucket."""
    rows = await list_node_specs(session)
    used = await orchestrator_queries.usage_by_node(session)
    agg: dict[tuple[str | None, str | None], GpuModelAggregate] = {}
    for r in rows:
        key = (r.gpu_model, r.pool)
        item = agg.get(key)
        if item is None:
            item = GpuModelAggregate(
                gpu_model=r.gpu_model,
                gpu_model_raw=r.gpu_model_raw,
                pool_label=r.pool,
                tier=tier_of_pool(r.pool),
            )
            agg[key] = item
        item.node_count += 1
        item.gpu_total += r.gpu_count
        if r.status == "Ready":
            item.ready_gpu_total += r.gpu_count
            item.ready_gpu_free += r.gpu_count - used_cards(r, used.get(r.node_name))
            if r.gpu_count > 0:
                per_vcpu = r.tenant_cpu_m // 1000 // r.gpu_count
                per_mem = r.tenant_mem_mi // 1024 // r.gpu_count
                item.vcpu_per_gpu = min(item.vcpu_per_gpu or per_vcpu, per_vcpu)
                item.mem_gb_per_gpu = min(item.mem_gb_per_gpu or per_mem, per_mem)
        if r.vram_gb:
            item.vram_gb = max(item.vram_gb, r.vram_gb)
    return sorted(
        agg.values(), key=lambda x: (x.gpu_model is None, str(x.gpu_model), str(x.pool_label))
    )


@dataclass
class GpuModelAggregate:
    gpu_model: str | None
    gpu_model_raw: str | None
    pool_label: str | None
    tier: str | None = None
    node_count: int = 0
    gpu_total: int = 0
    ready_gpu_total: int = 0
    ready_gpu_free: int = 0
    vram_gb: int = 0
    vcpu_per_gpu: int = 0
    mem_gb_per_gpu: int = 0


async def save_cluster_probe(session: AsyncSession, probe: ClusterProbe) -> ClusterStatus:
    """Upsert the probe result into the single row (id=1); the caller commits."""
    row = await session.get(ClusterStatus, 1)
    if row is None:
        row = ClusterStatus(id=1)
        session.add(row)
    row.api_reachable = probe.api_reachable
    row.k8s_version = probe.k8s_version
    row.distro = probe.distro
    row.hami_ready = probe.hami_ready
    row.dcgm_present = probe.dcgm_present
    row.kps_present = probe.kps_present
    row.gpu_operator_present = probe.gpu_operator_present
    row.kata_runtimeclass = probe.kata_runtimeclass
    row.nvidia_runtimeclass = probe.nvidia_runtimeclass
    row.gateway_ready = probe.gateway_ready
    row.tls_edge_ready = probe.tls_edge_ready
    row.nodes_ready = probe.nodes_ready
    row.nodes_total = probe.nodes_total
    row.ceph_csi_ready = probe.ceph_csi_ready
    row.pools = dict(probe.pools)
    row.pools_ready = dict(probe.pools_ready)
    row.component_facts = component_facts_to_json(probe.component_facts)
    row.runtime_overheads = dict(probe.runtime_overheads)
    row.error = probe.error
    row.probed_at = now_utc()
    return row


async def get_cluster_status(session: AsyncSession) -> ClusterStatus | None:
    return await session.get(ClusterStatus, 1)


REGISTRY_CA_PATH_TEMPLATE = "__RANCHER_DIR__/harbor-ca.crt"


def render_registries_yaml(cfg: RuntimeConfig) -> str:
    """Generate the node registries.yaml (same format for RKE2 / k3s): `mirrors "*"` Spegel P2P;
    one <upstream>=<Harbor proxy project> per line of `registry_proxy_projects`; ca_file when
    `registry_ca_pem` is set.
    No auth; a non-empty `node_registries_yaml` is handed out verbatim.
    """
    override = cfg.node_registries_yaml.strip()
    if override:
        return override
    host = cfg.registry_host.strip()
    lines = ["mirrors:", '  "*": {}']
    if host:
        proxies = parse_proxy_projects(cfg.registry_proxy_projects)
        for upstream, project in proxies.items():
            lines += [
                f"  {upstream}:",
                "    endpoint:",
                f'      - "https://{host}"',
                "    rewrite:",
                f'      "^(.*)$": "{project}/$1"',
            ]
        if cfg.registry_ca_pem.strip():
            lines += [
                "configs:",
                f'  "{host}":',
                "    tls:",
                f'      ca_file: "{REGISTRY_CA_PATH_TEMPLATE}"',
            ]
    return "\n".join(lines) + "\n"


async def derive_node_distro(session: AsyncSession, cfg: RuntimeConfig) -> str:
    """Install distribution: probe cache > agent version suffix > rke2."""
    row = await get_cluster_status(session)
    if row and row.distro:
        return row.distro
    return derive_distro(cfg.cluster_agent_version) or "rke2"


HAMI_GATE_MAX_AGE = timedelta(minutes=10)


def probe_gate_reason(row: ClusterStatus | None, now: datetime) -> str | None:
    """Why the capability cache cannot be trusted: never probed or older than the window."""
    if row is None:
        return "no_probe"
    return "probe_stale" if now - row.probed_at > HAMI_GATE_MAX_AGE else None


def pool_gate_reason(row: ClusterStatus, pool_label: str) -> str | None:
    """Why the pool's runtime cannot take instances: hami needs the scheduler, kata the
    RuntimeClass, mig the GPU Operator; other pools pass."""
    if pool_label == POOL_HAMI and not row.hami_ready:
        return "hami_not_ready"
    if pool_label == POOL_KATA and not row.kata_runtimeclass:
        return "kata_runtimeclass_missing"
    if pool_label == POOL_MIG and not row.gpu_operator_present:
        return "gpu_operator_missing"
    return None


def storage_gate_reason(row: ClusterStatus, storage: StorageStatus | None) -> str | None:
    """Why storage cannot take instances: the CephFS CSI node plugin must run and the storage
    patrol must have reached the Ceph cluster within STORAGE_STATUS_MAX_AGE."""
    if not row.ceph_csi_ready:
        return "ceph_csi_missing"
    return None if storage_ready(storage) else "ceph_unreachable"


async def sale_gate_reasons(session: AsyncSession) -> dict[str, str | None]:
    """First blocker per pool (and under "storage"), from the same predicates the dispatch gates
    raise on; None = the gate passes."""
    row = await get_cluster_status(session)
    stale = probe_gate_reason(row, now_utc())
    if row is None or stale is not None:
        return dict.fromkeys((POOL_KATA, POOL_HAMI, POOL_MIG, POOL_CPU, "storage"), stale)
    out: dict[str, str | None] = {
        pool: pool_gate_reason(row, pool) for pool in (POOL_KATA, POOL_HAMI, POOL_MIG, POOL_CPU)
    }
    out["storage"] = storage_gate_reason(row, await get_storage_status(session))
    return out


def _not_ready(key: str, reason: str) -> AppError:
    return AppError(
        ErrorCode.CLUSTER_NOT_READY,
        key=key,
        http_status=http_status.HTTP_409_CONFLICT,
        detail={"reason": reason},
    )


async def _fresh_cluster_status(session: AsyncSession) -> ClusterStatus:
    """Capability cache read shared by the dispatch gates: missing / stale → 409."""
    row = await get_cluster_status(session)
    reason = probe_gate_reason(row, now_utc())
    if row is None or reason is not None:
        raise _not_ready("nodes.clusterNotReady", reason or "no_probe")
    return row


async def require_hami_ready(session: AsyncSession) -> None:
    """Shared-tier dispatch gate: 409 when the scheduler is missing."""
    await require_pool_runtime(session, POOL_HAMI)


async def require_kata_runtimeclass(session: AsyncSession) -> None:
    """Dedicated-tier dispatch gate: 409 when a kata RuntimeClass is missing."""
    await require_pool_runtime(session, POOL_KATA)


async def require_pool_runtime(session: AsyncSession, pool_label: str) -> None:
    """Dispatch gate of a GPU pool, 409 with the reason of pool_gate_reason."""
    row = await _fresh_cluster_status(session)
    reason = pool_gate_reason(row, pool_label)
    if reason is not None:
        raise _not_ready("nodes.clusterNotReady", reason)


async def require_storage_ready(session: AsyncSession) -> None:
    """Storage dispatch gate, 409 with the reason of storage_gate_reason."""
    row = await _fresh_cluster_status(session)
    reason = storage_gate_reason(row, await get_storage_status(session))
    if reason is not None:
        raise _not_ready("nodes.storageNotReady", reason)


def _helmfile(distro: str | None, release: str) -> str:
    """apply.sh repair command by distribution."""
    env = {"k3s": "light", "rke2": "full"}.get(distro or "", "<full|light>")
    return f"deploy/cluster/apply.sh {env} -l name={release}"


_NVIDIA_RC_FIX = "install nvidia-container-toolkit on the node, then restart k3s/rke2"
_ADMISSION_FIX = "kubectl apply -f deploy/cluster/admission/tenant-restrictions.yaml"

_COMPONENT_META: tuple[tuple[ComponentKey, str | None, str], ...] = (
    ("nodes", None, f"kubectl get node -o wide -L {POOL_NODE_LABEL}"),
    (
        "hami",
        "hami",
        "kubectl -n kube-system get pod -l app.kubernetes.io/component=hami-scheduler -o wide",
    ),
    ("gpu_operator", "gpu-operator", "kubectl -n gpu-operator get ds"),
    ("dcgm", "gpu-operator", "kubectl -n gpu-operator get ds | grep dcgm"),
    ("nvidia_runtimeclass", None, "kubectl get runtimeclass"),
    (
        "kata_runtimeclass",
        "kata-deploy",
        f"kubectl get runtimeclass | grep -E '^(NAME|{KATA_RUNTIME_CLASS})';"
        f" kubectl get node -l {POOL_NODE_LABEL}=kata",
    ),
    ("storage", "ceph-csi-cephfs", "kubectl get csidriver; kubectl -n ceph-csi-cephfs get ds,pod"),
    ("gateway", "envoy-gateway", "kubectl -n superdl get gateway superdl -o yaml"),
    (
        "tls_edge",
        None,
        "kubectl -n superdl get deploy,pod -l app=superdl-caddy -o wide;"
        " kubectl -n superdl logs deploy/superdl-caddy --tail=50",
    ),
    ("monitoring", "kube-prometheus-stack", "kubectl -n monitoring get sts,ds"),
    (
        "admission",
        None,
        "kubectl get validatingadmissionpolicy,validatingadmissionpolicybinding",
    ),
)


async def storage_status(session: AsyncSession) -> StorageStatus | None:
    return await get_storage_status(session)


def _gib(value: int | None) -> str:
    return "-" if value is None else str(value // GIB)


def _with_ceph_facts(
    cf: ComponentFacts | None, storage: StorageStatus | None
) -> ComponentFacts | None:
    """The storage item = CSI facts of the K8s probe + the Ceph side of the storage patrol; an
    unreachable or stale Ceph probe turns the item down."""
    if cf is None:
        return None
    ready = storage_ready(storage)
    extra = [
        ComponentFact(
            key="cephCluster",
            value="reachable" if ready else "unreachable",
            tone="normal" if ready else "bad",
        )
    ]
    if storage is not None:
        extra += [
            ComponentFact(key="cephUsedGib", value=_gib(storage.group_bytes_used)),
            ComponentFact(key="cephQuotaGib", value=_gib(storage.group_bytes_quota)),
        ]
        if storage.error:
            extra.append(ComponentFact(key="cephError", value=storage.error[:200], tone="bad"))
    return ComponentFacts(
        state=cf.state if ready else "down",
        headline=cf.headline,
        facts=cf.facts + tuple(extra),
        objects=cf.objects,
    )


def cluster_components(
    row: ClusterStatus | None, storage: StorageStatus | None = None
) -> list[ClusterComponentOut]:
    """Assemble component facts from the patrol snapshot; missing, stale or API-unreachable
    snapshots yield unknown."""
    facts = component_facts_from_json(row.component_facts if row else None)
    merged = _with_ceph_facts(facts.get("storage"), storage)
    if merged is not None:
        facts["storage"] = merged
    unknown = _probe_unknown(row)
    distro = row.distro if row else None
    return [
        _component_out(
            key,
            facts.get(key),
            release,
            diag,
            unknown=unknown,
            never_probed=row is None,
            distro=distro,
        )
        for key, release, diag in _COMPONENT_META
    ]


def _probe_unknown(row: ClusterStatus | None) -> bool:
    """Never probed / probe older than the freshness window / API unreachable: no fact is
    trustworthy; the same window as the dispatch gate."""
    if row is None or not row.api_reachable:
        return True
    return now_utc() - row.probed_at > HAMI_GATE_MAX_AGE


def _component_out(
    key: ComponentKey,
    cf: ComponentFacts | None,
    release: str | None,
    diag: str,
    *,
    unknown: bool,
    never_probed: bool,
    distro: str | None,
) -> ClusterComponentOut:
    state: ComponentStateOut = "unknown" if (unknown or cf is None) else cf.state
    show_fix = state in ("down", "degraded") or never_probed
    return ClusterComponentOut(
        key=key,
        state=state,
        headline=_fact_out(cf.headline) if cf and cf.headline else None,
        facts=[_fact_out(f) for f in cf.facts if f.value] if cf else [],
        objects=[ComponentObjectOut(name=o.name, fields=o.fields) for o in cf.objects]
        if cf
        else [],
        fix_hint=_fix_hint(key, release, distro) if show_fix else None,
        diag_hint=diag,
    )


def _fix_hint(key: ComponentKey, release: str | None, distro: str | None) -> str | None:
    if key == "nvidia_runtimeclass":
        return _NVIDIA_RC_FIX
    if key == "admission":
        return _ADMISSION_FIX
    return _helmfile(distro, release) if release else None


def _fact_out(f: ComponentFact) -> ComponentFactOut:
    return ComponentFactOut(key=f.key, value=f.value, tone=f.tone)


COMPONENT_PROBE_TIMEOUT = 5.0
COMPONENT_PROBE_MAX_PER_HOUR = 120

_COMPONENT_KEYS = frozenset(key for key, _r, _d in _COMPONENT_META)


async def probe_component_detail(admin_id: int, key: str) -> ComponentProbeOut:
    """Rate-limited, time-boxed read-only deep probe straight against K8s on the request path; the
    result is not stored, the rate-limit count commits independently, no audit.

    Unknown key → 404, probe failure or timeout → 503.
    """
    if key not in _COMPONENT_KEYS:
        raise not_found(key="nodes.nodeNotFound")
    await check_rate_limit(
        f"component-probe:{admin_id}",
        max_attempts=COMPONENT_PROBE_MAX_PER_HOUR,
        window_seconds=3600.0,
    )
    try:
        detail = await asyncio.wait_for(
            get_orchestrator().probe_component_detail(key), timeout=COMPONENT_PROBE_TIMEOUT
        )
    except Exception as exc:
        logger.warning("component_probe_failed", component=key, error=str(exc))
        raise AppError(
            ErrorCode.INTERNAL,
            key="nodes.componentProbeFailed",
            http_status=http_status.HTTP_503_SERVICE_UNAVAILABLE,
        ) from exc
    return ComponentProbeOut(
        key=cast(ComponentKey, key),
        probed_at=now_utc(),
        facts=[_fact_out(f) for f in detail.facts],
        pods=[ComponentObjectOut(name=o.name, fields=o.fields) for o in detail.pods],
        events=[ComponentObjectOut(name=o.name, fields=o.fields) for o in detail.events],
    )


async def archs_by_pool(session: AsyncSession) -> dict[str, set[str]]:
    """CPU architectures of the Ready nodes of every pool, one query (market cards)."""
    rows = await session.execute(
        select(NodeSpec.pool, NodeSpec.arch)
        .where(NodeSpec.status == "Ready", NodeSpec.arch.is_not(None))
        .distinct()
    )
    out: dict[str, set[str]] = {}
    for pool, arch in rows.all():
        if pool and arch:
            out.setdefault(pool, set()).add(arch)
    return out


async def pools_by_node(session: AsyncSession) -> dict[str, str]:
    """Pool of every node that has one (image prewarm coverage per pool)."""
    rows = await session.execute(
        select(NodeSpec.node_name, NodeSpec.pool).where(NodeSpec.pool.is_not(None))
    )
    return {name: pool for name, pool in rows.all() if pool}


async def pool_archs(session: AsyncSession, pools: Iterable[str]) -> set[str]:
    """CPU architectures of the Ready nodes of the pools (kubernetes.io/arch); empty when
    unknown."""
    rows = await session.scalars(
        select(NodeSpec.arch).where(
            NodeSpec.pool.in_(tuple(pools)),
            NodeSpec.status == "Ready",
            NodeSpec.arch.is_not(None),
        )
    )
    return {a for a in rows.all() if a}
