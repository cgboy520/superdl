from fastapi import APIRouter, Request, Response, status

from app.core.audit import set_audit_target
from app.core.db import DbSession
from app.core.http import mark_idempotent_replay
from app.core.params import IdempotencyKey
from app.core.ratelimit import check_rate_limit
from app.modules.account import service as account_service
from app.modules.account.deps import CurrentUser
from app.modules.publicip import service
from app.modules.publicip.schemas import PublicIpConfigOut, PublicIpOut

router = APIRouter(tags=["public-ip"])


async def _write_limit(user_id: int) -> None:
    await check_rate_limit(f"public-ip-write:{user_id}", max_attempts=60, window_seconds=3600.0)


@router.get("/public-ips/config")
async def get_public_ip_config(_user: CurrentUser, session: DbSession) -> PublicIpConfigOut:
    """Whether public IPs are offered here, how many are free, the monthly price and the limits."""
    return await service.public_ip_config(session)


@router.get("/public-ips")
async def list_public_ips(user: CurrentUser, session: DbSession) -> list[PublicIpOut]:
    """The user's bound public IPs, newest first."""
    return await service.list_bindings(session, user.id)


@router.post("/instances/{uuid}/public-ip", status_code=status.HTTP_201_CREATED)
async def bind_public_ip(
    uuid: str,
    user: CurrentUser,
    session: DbSession,
    request: Request,
    response: Response,
    idempotency_key: IdempotencyKey = None,
) -> PublicIpOut:
    """Bind a free public IP to a dedicated dev instance (one per instance) and charge the first
    month. The instance takes the address as its own when it next starts (state
    `restart_required` until then while it runs): connections from the Internet reach it on every
    port but the blocked ones, its own Internet traffic leaves with the same address. The address
    stays with the instance while it is stopped. An idempotency-key replay returns 200 +
    X-Idempotent-Replay."""
    await account_service.require_real_name_if_required(
        session, user, key="publicip.realNameRequired"
    )
    await check_rate_limit(f"public-ip-bind:{user.id}", max_attempts=20, window_seconds=3600.0)
    binding, created = await service.bind(session, user.id, uuid, idempotency_key)
    if not created:
        mark_idempotent_replay(response)
    set_audit_target(request, f"instance:{uuid}", detail={"address": binding.address})
    return await service.binding_view(session, binding)


@router.delete("/instances/{uuid}/public-ip", status_code=status.HTTP_202_ACCEPTED)
async def unbind_public_ip(
    uuid: str, user: CurrentUser, session: DbSession, request: Request
) -> PublicIpOut:
    """Release the address back to the pool; the paid period is not refunded. An instance that
    runs with the address keeps it (state `releasing`) until it stops or restarts, and is
    restarted when the paid period ends."""
    await _write_limit(user.id)
    binding = await service.unbind(session, user.id, uuid)
    set_audit_target(request, f"instance:{uuid}", detail={"address": binding.address})
    return await service.binding_view(session, binding)
