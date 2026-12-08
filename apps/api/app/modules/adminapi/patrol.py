"""Deletion patrol (every 10 minutes): a deletion request whose cooling-off is over is completed,
or rejected with the reason when resources, a balance or an organization with other members remain;
a rejected user is notified."""

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.locks import LockKey, advisory_lock
from app.core.logging import get_logger
from app.core.servercopy import copy as server_copy
from app.modules.account import deletion as account_deletion
from app.modules.notify import service as notify_service

logger = get_logger(__name__)


async def notify_deletion_rejected(session: AsyncSession, user_id: int, note: str) -> None:
    """Tell the user the request was rejected and why. No commit."""
    await notify_service.notify(
        session,
        user_id,
        type_="account",
        title=server_copy("account.deletion_rejected.title"),
        content=note,
        severity="warning",
    )


async def deletion_patrol(sm: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    """Decide every due request, each in its own transaction; one failing does not stop the
    rest. Returns the counts per outcome."""
    counts = {"completed": 0, "rejected": 0, "failed": 0}
    async with advisory_lock(sm, LockKey.DELETION_PATROL) as got:
        if not got:
            return counts
        async with sm() as session:
            due = await account_deletion.list_due_deletion_ids(session)
        for request_id in due:
            try:
                async with sm() as session:
                    req = await account_deletion.decide_due_deletion(session, request_id)
                    if req is None:
                        continue
                    counts[req.status] += 1
                    if req.status == "rejected":
                        await notify_deletion_rejected(session, req.user_id, req.note or "")
                        await session.commit()
            except Exception:
                counts["failed"] += 1
                logger.exception("deletion_patrol_failed", request_id=request_id)
    if any(counts.values()):
        logger.info("deletion_patrol", **counts)
    return counts
