"""Health sweep (every 60 s): evaluates the check catalogue and stores the snapshot. Certificate
probe (every 5 min): reads the expiry of the platform certificates from the TLS entry."""

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import tls_edge
from app.core.logging import get_logger
from app.modules.health import service

logger = get_logger(__name__)


async def health_sweep(sm: async_sessionmaker[AsyncSession]) -> int:
    """One sweep; returns the number of state changes."""
    async with sm() as session:
        changed = await service.run_sweep(session)
    if changed:
        logger.info("health_state_changed", transitions=changed)
    return changed


async def cert_probe(_sm: async_sessionmaker[AsyncSession]) -> int:
    """One round over the platform hostnames; returns the number of failed handshakes."""
    return await tls_edge.probe_platform_certificates()
