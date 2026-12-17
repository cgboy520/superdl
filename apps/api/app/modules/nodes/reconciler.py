"""Enrollment clock: an install command expires, an install that stopped reporting before its
node was Ready fails. The join itself is the node pass's (nodes/patrol.py)."""

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.logging import get_logger
from app.core.timeutil import now_utc
from app.modules.nodes.models import NodeEnrollment, NodeSpec
from app.modules.nodes.service import transition_enrollment

logger = get_logger(__name__)

STALE_HEARTBEAT = timedelta(hours=2)
ACTIVE_STATUSES = ("pending", "installing", "rebooting", "joining")


async def reconcile_enrollments_once(sm: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    """One round, returns action counts."""
    counts = {"failed": 0, "expired": 0}
    now = now_utc()
    async with sm() as session:
        ready = set(
            (
                await session.execute(select(NodeSpec.node_name).where(NodeSpec.status == "Ready"))
            ).scalars()
        )
        rows = (
            await session.execute(
                select(NodeEnrollment)
                .where(NodeEnrollment.status.in_(ACTIVE_STATUSES))
                .with_for_update(skip_locked=True)
            )
        ).scalars()
        for row in rows:
            if row.expires_at < now:
                transition_enrollment(row, "expired")
                counts["expired"] += 1
            elif (
                row.status != "pending"
                and row.node_name not in ready
                and row.last_report_at is not None
                and row.last_report_at < now - STALE_HEARTBEAT
            ):
                transition_enrollment(
                    row,
                    "failed",
                    error="install timed out / lost (no heartbeat for 2 h); fix and regenerate"
                    " the token",
                    error_code="timed_out",
                )
                counts["failed"] += 1
        await session.commit()
    if any(counts.values()):
        logger.info("node_enroll_reconcile", **counts)
    return counts
