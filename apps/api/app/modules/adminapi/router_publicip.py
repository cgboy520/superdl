"""Admin routes of public IPs: the address pool, who holds or held an address, forced release."""

from fastapi import APIRouter, Request, status

from app.core.audit import set_audit_target
from app.core.db import DbSession
from app.core.pagination import Page
from app.modules.adminapi.deps import require_roles
from app.modules.publicip import service as publicip_service
from app.modules.publicip.schemas import (
    AdminPublicIpBindingOut,
    AdminPublicIpIn,
    AdminPublicIpOut,
    AdminPublicIpPatch,
    BindingStatus,
)

router = APIRouter(tags=["admin-public-ip"])


@router.get("/public-ips", dependencies=[require_roles("ops", "finance", "readonly")])
async def admin_list_public_ips(session: DbSession) -> list[AdminPublicIpOut]:
    """The pool in address order, each address with its unreleased binding."""
    return await publicip_service.admin_list_ips(session)


@router.post(
    "/public-ips", dependencies=[require_roles("ops")], status_code=status.HTTP_201_CREATED
)
async def admin_add_public_ip(
    body: AdminPublicIpIn, session: DbSession, request: Request
) -> AdminPublicIpOut:
    """Add an address the site delivers to the nodes of the dedicated pool. bind_address is the
    address the cluster holds for it; omit it where the public address itself is routed to the
    nodes."""
    ip = await publicip_service.admin_add_ip(session, body)
    set_audit_target(request, f"public_ip:{ip.address}")
    return (await publicip_service.admin_ip_views(session, [ip]))[0]


@router.get("/public-ips/bindings", dependencies=[require_roles("ops", "finance", "readonly")])
async def admin_list_public_ip_bindings(
    session: DbSession,
    address: str | None = None,
    user_id: int | None = None,
    status: BindingStatus | None = None,
    cursor: str | None = None,
    limit: int | None = None,
) -> Page[AdminPublicIpBindingOut]:
    """Bindings live and past, newest first; address answers who held it when."""
    page = await publicip_service.admin_list_bindings(
        session, address=address, user_id=user_id, status=status, cursor=cursor, limit=limit
    )
    return Page[AdminPublicIpBindingOut](
        items=await publicip_service.admin_binding_views(session, page.items),
        next_cursor=page.next_cursor,
    )


@router.post("/public-ips/bindings/{uuid}/release", dependencies=[require_roles("ops")])
async def admin_release_public_ip(
    uuid: str, session: DbSession, request: Request
) -> AdminPublicIpBindingOut:
    """Take an address back from its instance; the owner is notified, nothing is refunded. A
    running instance that has the address is restarted."""
    binding = await publicip_service.admin_release(session, uuid)
    set_audit_target(request, f"public_ip:{binding.address}", detail={"binding": uuid})
    return (await publicip_service.admin_binding_views(session, [binding]))[0]


@router.patch("/public-ips/{ip_id}", dependencies=[require_roles("ops")])
async def admin_update_public_ip(
    ip_id: int, body: AdminPublicIpPatch, session: DbSession, request: Request
) -> AdminPublicIpOut:
    """Disable or enable an address for new bindings, or edit its note."""
    ip = await publicip_service.admin_update_ip(session, ip_id, body)
    set_audit_target(request, f"public_ip:{ip.address}")
    return (await publicip_service.admin_ip_views(session, [ip]))[0]


@router.delete(
    "/public-ips/{ip_id}",
    dependencies=[require_roles("ops")],
    status_code=status.HTTP_204_NO_CONTENT,
)
async def admin_delete_public_ip(ip_id: int, session: DbSession, request: Request) -> None:
    """Remove an address nothing is bound to from the pool."""
    ip = await publicip_service.admin_delete_ip(session, ip_id)
    set_audit_target(request, f"public_ip:{ip.address}")
