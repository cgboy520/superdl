"""Health sweep (every 60 s): evaluates the check catalogue and stores the snapshot."""

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.locks import LockKey, advisory_lock
from app.core.logging import get_logger
from app.modules.health import service

logger = get_logger(__name__)


async def health_sweep(sm: async_sessionmaker[AsyncSession]) -> int:
    """One sweep under the advisory lock; returns the number of state changes."""
    async with advisory_lock(sm, LockKey.HEALTH_SWEEP) as got:
        if not got:
            return 0
        async with sm() as session:
            changed = await service.run_sweep(session)
    if changed:
        logger.info("health_state_changed", transitions=changed)
    return changed
