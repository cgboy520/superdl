"""Admin console rework: type model, platform status, alerts, audit categories, fewer approvals.

Data impact:
- skus.pool_label and skus.name are dropped (the pool is computed from tier + model, the label is
  composed by the consoles); the business key becomes (gpu_model, tier, mig_profile,
  gpu_cores_pct, vcpu, mem_gb).
- SKUs whose mechanism changes are taken off sale: every SKU of the mig pool, and shared SKUs sold
  through hami on a model that now shares through MIG. They are listed again from the console.
- The upgrade aborts, naming the ids, when two SKUs collide on the new business key (CPU SKUs
  that differed only by pool); remove one of each group and run it again.
- node_enrollments gains tier (kata → dedicated, cpu → cpu, anything else → shared); pool becomes
  nullable and is cleared on pending rows, which derive it at bootstrap.
- node_specs gains the observed MIG layout columns; mig_layouts is created empty.
- service_heartbeats, scheduled_job_runs, health_checks, health_transitions and admin_alerts are
  created empty.
- notifications rows of type admin_alert that came from Alertmanager (dedup_key am:*) are deleted:
  they carry no firing / resolved state. Every other admin_alert row moves to admin_alerts as a
  notice of rule legacy (open unless it was acknowledged) and leaves notifications;
  notifications.acked_by and acked_at are dropped.
- audit_log gains action_key (NULL on existing rows) and category, backfilled from actor and path
  (system / auth / operator / tenant); existing rows of machine calls (token refresh, webhooks,
  the node installer) are filed under system.
- admin_adjustments keeps only applied adjustments: pending and rejected requests are deleted
  (they never moved money; their audit rows stay), and status, reviewed_by, review_comment and
  reviewed_at are dropped.
- announcements.revoke_reason is dropped.

Revision ID: b41f6c2d8e57
Revises: 7c3e5a1d9b42
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b41f6c2d8e57"
down_revision: str | None = "7c3e5a1d9b42"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Families with a row in core/gpu_models.MIG_PROFILES at this revision; GA100 must not match A100.
_MIG_MODEL_RE = "(^|[^A-Z0-9])(A30|A100|H100|H200|B200|GB200)([^0-9]|$)"


def _retype_skus() -> None:
    op.execute("UPDATE skus SET status = 'off' WHERE pool_label = 'mig'")
    op.execute(
        "UPDATE skus SET status = 'off' WHERE tier = 'shared' AND pool_label = 'hami'"
        f" AND upper(gpu_model) ~ '{_MIG_MODEL_RE}'"
    )
    collisions = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT string_agg(id::text, ',' ORDER BY id) FROM skus"
                " GROUP BY gpu_model, tier, mig_profile, gpu_cores_pct, vcpu, mem_gb"
                " HAVING count(*) > 1"
            )
        )
        .scalars()
        .all()
    )
    if collisions:
        raise RuntimeError(
            "SKUs collide on the new business key (gpu_model, tier, mig_profile, gpu_cores_pct,"
            f" vcpu, mem_gb): ids {' | '.join(collisions)}; delete one of each group and retry"
        )
    op.drop_index("uq_skus_business_key", table_name="skus")
    op.drop_column("skus", "pool_label")
    op.drop_column("skus", "name")
    op.create_index(
        "uq_skus_business_key",
        "skus",
        ["gpu_model", "tier", "mig_profile", "gpu_cores_pct", "vcpu", "mem_gb"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )


def _retype_nodes() -> None:
    op.add_column("node_enrollments", sa.Column("tier", sa.String(16), nullable=True))
    op.execute(
        "UPDATE node_enrollments SET tier = CASE pool WHEN 'kata' THEN 'dedicated'"
        " WHEN 'cpu' THEN 'cpu' ELSE 'shared' END"
    )
    op.alter_column("node_enrollments", "tier", nullable=False)
    op.alter_column("node_enrollments", "pool", existing_type=sa.String(8), nullable=True)
    op.execute("UPDATE node_enrollments SET pool = NULL WHERE status = 'pending'")
    op.add_column("node_specs", sa.Column("mig_profile", sa.String(16), nullable=True))
    op.add_column(
        "node_specs", sa.Column("mig_slices", sa.Integer(), nullable=False, server_default="0")
    )
    op.add_column(
        "node_specs",
        sa.Column("mig_slices_used", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("node_specs", sa.Column("mig_state", sa.String(16), nullable=True))
    op.create_table(
        "mig_layouts",
        sa.Column("gpu_model", sa.String(32), primary_key=True),
        sa.Column("profile", sa.String(16), nullable=False),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )


def _create_worker_state() -> None:
    op.create_table(
        "service_heartbeats",
        sa.Column("instance_id", sa.String(length=128), nullable=False),
        sa.Column("component", sa.String(length=16), nullable=False),
        sa.Column("role", sa.String(length=8), nullable=False),
        sa.Column("started_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("startup_warnings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint("instance_id", "component", name=op.f("pk_service_heartbeats")),
    )
    op.create_index(
        op.f("ix_service_heartbeats_last_seen_at"),
        "service_heartbeats",
        ["last_seen_at"],
        unique=False,
    )
    op.create_table(
        "scheduled_job_runs",
        sa.Column("job_id", sa.String(length=64), nullable=False),
        sa.Column("component", sa.String(length=16), nullable=False),
        sa.Column("period_seconds", sa.Integer(), nullable=False),
        sa.Column("last_started_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("last_finished_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("last_error_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("last_error_type", sa.String(length=128), nullable=True),
        sa.Column("last_error", sa.String(length=500), nullable=True),
        sa.Column("last_duration_ms", sa.Integer(), nullable=True),
        sa.Column("consecutive_failures", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_worker_id", sa.String(length=128), nullable=True),
        sa.PrimaryKeyConstraint("job_id", name=op.f("pk_scheduled_job_runs")),
    )


def _create_health() -> None:
    op.create_table(
        "health_checks",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("section", sa.String(length=16), nullable=False),
        sa.Column("journeys", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("state", sa.String(length=12), nullable=False),
        sa.Column("causes", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("target", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("observed_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("since", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("evaluated_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_health_checks")),
    )
    op.create_table(
        "health_transitions",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("check_key", sa.String(length=64), nullable=False),
        sa.Column("from_state", sa.String(length=12), nullable=True),
        sa.Column("to_state", sa.String(length=12), nullable=False),
        sa.Column("cause_code", sa.String(length=96), nullable=True),
        sa.Column("params", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_health_transitions")),
    )
    op.create_index("ix_health_transitions_at", "health_transitions", ["at"], unique=False)
    op.create_index(
        "ix_health_transitions_check_key_at",
        "health_transitions",
        ["check_key", "at"],
        unique=False,
    )


def _create_admin_alerts() -> None:
    now = sa.text("now()")
    op.create_table(
        "admin_alerts",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("dedup_key", sa.String(length=160), nullable=False),
        sa.Column("rule", sa.String(length=128), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("labels", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("params", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("runbook_url", sa.String(length=512), nullable=True),
        sa.Column("target_kind", sa.String(length=16), nullable=True),
        sa.Column("target_id", sa.String(length=128), nullable=True),
        sa.Column("audience", sa.String(length=16), nullable=True),
        sa.Column("first_seen_at", sa.TIMESTAMP(timezone=True), server_default=now, nullable=False),
        sa.Column("last_fired_at", sa.TIMESTAMP(timezone=True), server_default=now, nullable=False),
        sa.Column("last_seen_at", sa.TIMESTAMP(timezone=True), server_default=now, nullable=False),
        sa.Column("resolved_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("resolved_reason", sa.String(length=16), nullable=True),
        sa.Column("occurrences", sa.Integer(), server_default="1", nullable=False),
        sa.Column("acked_by", sa.Integer(), nullable=True),
        sa.Column("acked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=now, nullable=False),
        sa.CheckConstraint("kind IN ('condition', 'notice')", name=op.f("ck_admin_alerts_kind")),
        sa.CheckConstraint(
            "source IN ('alertmanager', 'platform')", name=op.f("ck_admin_alerts_source")
        ),
        sa.CheckConstraint("state IN ('firing', 'resolved')", name=op.f("ck_admin_alerts_state")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_admin_alerts")),
        sa.UniqueConstraint("dedup_key", name=op.f("uq_admin_alerts_dedup_key")),
    )
    op.create_index("ix_admin_alerts_rule", "admin_alerts", ["rule"], unique=False)
    op.create_index(
        "ix_admin_alerts_state_severity_id",
        "admin_alerts",
        ["state", "severity", "id"],
        unique=False,
    )


def _move_admin_alert_rows() -> None:
    op.execute("DELETE FROM notifications WHERE type = 'admin_alert' AND dedup_key LIKE 'am:%'")
    op.execute(
        "INSERT INTO admin_alerts (source, kind, dedup_key, rule, severity, state, title, summary,"
        " labels, params, target_kind, target_id, first_seen_at, last_fired_at, last_seen_at,"
        " resolved_at, resolved_reason, acked_by, acked_at, created_at)"
        " SELECT 'platform', 'notice', 'legacy:' || id, 'legacy',"
        " CASE WHEN severity IN ('critical', 'warning') THEN severity ELSE 'info' END,"
        " CASE WHEN acked_at IS NULL THEN 'firing' ELSE 'resolved' END,"
        " title, content, '{}'::jsonb, '{}'::jsonb, target_kind, target_id, created_at,"
        " created_at, created_at, acked_at, CASE WHEN acked_at IS NULL THEN NULL ELSE 'acked' END,"
        " acked_by, acked_at, created_at"
        " FROM notifications WHERE type = 'admin_alert'"
    )
    op.execute("DELETE FROM notifications WHERE type = 'admin_alert'")
    op.drop_column("notifications", "acked_at")
    op.drop_column("notifications", "acked_by")


def _categorise_audit_log() -> None:
    op.add_column("audit_log", sa.Column("action_key", sa.String(length=96), nullable=True))
    op.add_column(
        "audit_log",
        sa.Column("category", sa.String(length=16), server_default="tenant", nullable=False),
    )
    op.execute(
        "UPDATE audit_log SET category = CASE"
        " WHEN actor_type = 'system' OR action ~ ' /api/(admin/)?v1/auth/refresh$'"
        " OR action LIKE '% /api/v1/webhooks/%' OR action LIKE '% /api/v1/node-enroll/%'"
        " THEN 'system'"
        " WHEN action ~ ' /api/(admin/)?v1/auth/' OR action LIKE '%/me/password'"
        " OR action LIKE '%/me/mfa/%' THEN 'auth'"
        " WHEN action LIKE 'admin.%' THEN 'operator'"
        " ELSE 'tenant' END"
    )
    op.create_index("ix_audit_log_category_id", "audit_log", ["category", "id"], unique=False)


def _drop_reviews() -> None:
    op.execute("DELETE FROM admin_adjustments WHERE status <> 'approved'")
    op.drop_constraint(
        op.f("ck_admin_adjustments_reviewer_not_creator"), "admin_adjustments", type_="check"
    )
    op.drop_constraint(op.f("ck_admin_adjustments_status"), "admin_adjustments", type_="check")
    op.drop_column("admin_adjustments", "status")
    op.drop_column("admin_adjustments", "reviewed_by")
    op.drop_column("admin_adjustments", "review_comment")
    op.drop_column("admin_adjustments", "reviewed_at")
    op.drop_column("announcements", "revoke_reason")


def upgrade() -> None:
    _retype_skus()
    _retype_nodes()
    _create_worker_state()
    _create_health()
    _create_admin_alerts()
    _move_admin_alert_rows()
    _categorise_audit_log()
    _drop_reviews()


def downgrade() -> None:
    raise RuntimeError("downgrade is not supported: restore from backup")
