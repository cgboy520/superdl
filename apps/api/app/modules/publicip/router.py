from fastapi import APIRouter, Request, Response, status

from app.core.audit import set_audit_target
from app.core.db import DbSession
from app.core.http import mark_idempotent_replay
from app.core.params import IdempotencyKey
from app.core.ratelimit import check_rate_limit
from app.modules.account import service as account_service
from app.modules.account.deps import CurrentUser
from app.modules.publicip import service
from app.modules.publicip.schemas import PublicIpConfigOut, PublicIpOut, PublicIpPortsIn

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
    body: PublicIpPortsIn | None = None,
    idempotency_key: IdempotencyKey = None,
) -> PublicIpOut:
    """Bind a free public IP to a dedicated dev instance (one per instance) and charge the first
    month. Inbound connections reach the instance on the listed ports only (default: TCP 22); its
    own Internet traffic leaves with the same address. The address stays with the instance while
    it is stopped and takes effect seconds after it runs. An idempotency-key replay returns 200 +
    X-Idempotent-Replay."""
    await account_service.require_real_name_if_required(
        session, user, key="publicip.realNameRequired"
    )
    await check_rate_limit(f"public-ip-bind:{user.id}", max_attempts=20, window_seconds=3600.0)
    binding, created = await service.bind(
        session, user.id, uuid, body or PublicIpPortsIn(), idempotency_key
    )
    if not created:
        mark_idempotent_replay(response)
    set_audit_target(request, f"instance:{uuid}", detail={"address": binding.address})
    return await service.binding_view(session, binding)


@router.put("/instances/{uuid}/public-ip")
async def update_public_ip_ports(
    uuid: str, body: PublicIpPortsIn, user: CurrentUser, session: DbSession, request: Request
) -> PublicIpOut:
    """Replace the opened ports; connections on ports that stay open are kept."""
    await _write_limit(user.id)
    binding = await service.update_ports(session, user.id, uuid, body)
    set_audit_target(request, f"instance:{uuid}", detail={"address": binding.address})
    return await service.binding_view(session, binding)


@router.delete("/instances/{uuid}/public-ip", status_code=status.HTTP_202_ACCEPTED)
async def unbind_public_ip(
    uuid: str, user: CurrentUser, session: DbSession, request: Request
) -> PublicIpOut:
    """Release the address back to the pool (state `releasing` until the cluster let go of it).
    The paid period is not refunded."""
    await _write_limit(user.id)
    binding = await service.unbind(session, user.id, uuid)
    set_audit_target(request, f"instance:{uuid}", detail={"address": binding.address})
    return await service.binding_view(session, binding)
