"""Fabric patrol (5 min): the addresses of released instances are freed; an account left with
no address gives up its VLAN and /24, and its network definitions leave its namespace."""

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.k8s import get_orchestrator
from app.core.k8s.base import tenant_namespace
from app.core.logging import get_logger
from app.modules.fabric import service

logger = get_logger(__name__)


async def _release(sm: async_sessionmaker[AsyncSession], user_id: int) -> bool:
    """Give the account's slot back: the definitions are deleted before the row, both under the
    account's lock, so a Pod being created for the account never loses its network."""
    async with sm() as session:
        account = await service.lock_idle_account(session, user_id)
        if account is None:
            return False
        await get_orchestrator().delete_fabric_networks(tenant_namespace(user_id))
        await session.delete(account)
        await session.commit()
        logger.info("fabric_account_released", user_id=user_id, vlan=account.vlan)
    return True


async def fabric_patrol(sm: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    if not get_settings().fabric_enabled:
        return {}
    async with sm() as session:
        freed = await service.free_released(session)
        await session.commit()
        idle = await service.idle_accounts(session)
    released = 0
    for user_id in idle:
        try:
            released += await _release(sm, user_id)
        except Exception:
            logger.exception("fabric_account_release_failed", user_id=user_id)
    counts = {"addresses_freed": freed, "accounts_released": released}
    if freed or released:
        logger.info("fabric_patrol_done", **counts)
    return counts
