from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class NodeEnrollment(Base):
    """Node enrollment; enrollment, progress and guard tokens are stored as HMAC-SHA256 digests
    only. The guard token is the machine's standing credential for asking whether it was removed.

    tier is the operator's choice (dedicated / shared / cpu); pool is derived from it and the
    reported GPU model at bootstrap and stays null until then.
    Status: pending → installing → rebooting ⇆ installing → joining → joined;
    side terminal states failed / expired / revoked. error is the raw text of a failure,
    error_code its cause as the console words it (core/opscopy.ENROLL_FAILURES).
    """

    __tablename__ = "node_enrollments"
    __table_args__ = (UniqueConstraint("created_by", "idempotency_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    progress_token_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    guard_token_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    tier: Mapped[str] = mapped_column(String(16))
    pool: Mapped[str | None] = mapped_column(String(8))
    hostname: Mapped[str | None] = mapped_column(String(253))
    note: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    phase: Mapped[str | None] = mapped_column(String(32))
    error: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(String(32))
    node_name: Mapped[str | None] = mapped_column(String(253))
    reported_ip: Mapped[str | None] = mapped_column(String(64))
    os_info: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    gpu_info: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    expires_at: Mapped[datetime]
    last_report_at: Mapped[datetime | None]
    joined_at: Mapped[datetime | None]
    created_by: Mapped[int]
    idempotency_key: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class NodeSpec(Base):
    """Node inventory converged by the patrol; vanished nodes become Missing, rows are deleted once
    last_seen is older than 7 days. removed_at marks a node the operator removed: it leaves the
    inventory readers at once and its row is deleted when the node is gone from the cluster.

    infra marks a node that runs the platform itself (control plane or infra placement label): it
    cannot be removed.

    pool is the node's pool, written by service.assign_pool only (the install that joined it, a
    type switch, or the label an unenrolled node arrived with); the node's labels follow it and
    labels_applied tells whether the node carries its pool's label and its model label, as the
    last node pass saw it. The admin API writes desired_unschedulable.
    gpu_count is the cards the node's pool hands out; gpu_cards are the cards of
    a shared node ([{"uuid", "vram_mb", "slots"}]); the mig_* columns are the observed MIG layout
    (profile, advertised slices, mig-manager state). tenant_* is what instances may request on
    the node: the kubelet's allocatable minus the requests of the platform's own Pods there. What
    is in use is the allocation ledger (orchestrator.NodeAllocation), not a column here.
    """

    __tablename__ = "node_specs"

    id: Mapped[int] = mapped_column(primary_key=True)
    node_name: Mapped[str] = mapped_column(String(253), unique=True)
    pool: Mapped[str | None] = mapped_column(String(8))
    labels_applied: Mapped[bool] = mapped_column(default=False, server_default="false")
    gpu_model_raw: Mapped[str | None] = mapped_column(String(128))
    gpu_model: Mapped[str | None] = mapped_column(String(32))
    gpu_count: Mapped[int] = mapped_column(default=0)
    gpu_cards: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default="[]"
    )
    vram_gb: Mapped[int] = mapped_column(default=0)
    vcpu: Mapped[int] = mapped_column(default=0)
    mem_gb: Mapped[int] = mapped_column(default=0)
    disk_gb: Mapped[int] = mapped_column(default=0)
    tenant_cpu_m: Mapped[int] = mapped_column(default=0, server_default="0")
    tenant_mem_mi: Mapped[int] = mapped_column(default=0, server_default="0")
    tenant_disk_gi: Mapped[int] = mapped_column(default=0, server_default="0")
    fabric_vfs: Mapped[int] = mapped_column(default=0, server_default="0")
    driver_version: Mapped[str | None] = mapped_column(String(32))
    cuda_version: Mapped[str | None] = mapped_column(String(16))
    arch: Mapped[str | None] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), index=True)
    infra: Mapped[bool] = mapped_column(default=False, server_default="false")
    desired_unschedulable: Mapped[bool | None]
    mig_profile: Mapped[str | None] = mapped_column(String(16))
    mig_slices: Mapped[int] = mapped_column(default=0, server_default="0")
    mig_state: Mapped[str | None] = mapped_column(String(16))
    removed_at: Mapped[datetime | None]
    last_seen: Mapped[datetime]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class NodeRemoval(Base):
    """Node names the operator removed. The cluster refuses a Node object of a listed name; the
    row goes when a new install command is run on the machine."""

    __tablename__ = "node_removals"

    node_name: Mapped[str] = mapped_column(String(253), primary_key=True)
    removed_at: Mapped[datetime]


class MigLayout(Base):
    """Desired MIG layout per canonical model: every card of the model on every mig node is cut
    into this profile. Claimed when a SKU of the model is listed."""

    __tablename__ = "mig_layouts"

    gpu_model: Mapped[str] = mapped_column(String(32), primary_key=True)
    profile: Mapped[str] = mapped_column(String(16))
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class ClusterStatus(Base):
    """Cluster capability cache (single row id=1): the patrol writes probe results, the gate and the
    cluster page only read; probed_at older than 10 min counts as unknown."""

    __tablename__ = "cluster_status"
    __table_args__ = (CheckConstraint("id = 1", name="singleton"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    api_reachable: Mapped[bool] = mapped_column(default=False)
    k8s_version: Mapped[str | None] = mapped_column(String(64))
    distro: Mapped[str | None] = mapped_column(String(16))
    hami_ready: Mapped[bool] = mapped_column(default=False)
    dcgm_present: Mapped[bool] = mapped_column(default=False)
    kps_present: Mapped[bool] = mapped_column(default=False)
    gpu_operator_present: Mapped[bool] = mapped_column(default=False)
    kata_runtimeclass: Mapped[bool] = mapped_column(default=False)
    nvidia_runtimeclass: Mapped[bool] = mapped_column(default=False, server_default="false")
    gateway_ready: Mapped[bool] = mapped_column(default=False, server_default="false")
    cert_manager_ready: Mapped[bool] = mapped_column(default=False, server_default="false")
    nodes_ready: Mapped[int] = mapped_column(default=0, server_default="0")
    nodes_total: Mapped[int] = mapped_column(default=0, server_default="0")
    ceph_csi_ready: Mapped[bool] = mapped_column(default=False, server_default="false")
    pools: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    pools_ready: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    component_facts: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    runtime_overheads: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    probed_at: Mapped[datetime]
