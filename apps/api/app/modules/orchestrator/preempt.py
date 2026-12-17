"""Spot preemption: reclaim the spot instances the placement chose (orchestrator/placement.py) or
an operator named. The state machine moves to stopping at once; the Pod is deleted after
`spot_grace_seconds`.
"""

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.core.metrics import SPOT_PREEMPTED_TOTAL
from app.modules.notify import service as notify_service
from app.modules.orchestrator import statemachine as sm_def
from app.modules.orchestrator.models import Instance
from app.modules.orchestrator.transitions import enqueue_converge, transition

logger = get_logger(__name__)

REASON_PREEMPTED = sm_def.REASON_PREEMPTED


async def preempt(
    session: AsyncSession,
    victims: list[Instance],
    *,
    grace_seconds: int,
    requested_by: int,
    admin_reason: str | None = None,
) -> None:
    """Reclaim the selected spot instances without commit (same transaction as the caller's
    creation); moving to stopping posts the tail bill, the grace window is not billed."""
    for inst in victims:
        await transition(
            session,
            inst,
            sm_def.STOPPING,
            reason=REASON_PREEMPTED,
            actor="system",
            metadata={
                "grace_seconds": grace_seconds,
                "requested_by": requested_by,
                **({"admin_reason": admin_reason} if admin_reason else {}),
            },
        )
        enqueue_converge(session, inst, delay_seconds=grace_seconds)
        await notify_service.send_preemption_notice(
            session,
            inst.user_id,
            instance_name=inst.name,
            grace_seconds=grace_seconds,
            instance_id=inst.id,
            instance_uuid=inst.uuid,
        )
        SPOT_PREEMPTED_TOTAL.inc()
        logger.warning(
            "spot_instance_preempted",
            instance_id=inst.id,
            user_id=inst.user_id,
            gpu_count=inst.gpu_count,
            grace_seconds=grace_seconds,
            requested_by=requested_by,
        )
