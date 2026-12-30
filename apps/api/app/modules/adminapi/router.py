"""Admin sub-router assembly."""

from fastapi import APIRouter

from app.modules.adminapi import (
    router_admins,
    router_auth,
    router_catalog,
    router_finance,
    router_health,
    router_legal,
    router_mail,
    router_netgw,
    router_nodes,
    router_ops,
    router_orgs,
    router_publicip,
    router_tenants,
)

router = APIRouter()

router.include_router(router_auth.router)
router.include_router(router_ops.router)
router.include_router(router_admins.router)
router.include_router(router_catalog.router)
router.include_router(router_nodes.router)
router.include_router(router_finance.router)
router.include_router(router_health.router)
router.include_router(router_tenants.router)
router.include_router(router_legal.router)
router.include_router(router_mail.router)
router.include_router(router_netgw.router)
router.include_router(router_orgs.router)
router.include_router(router_publicip.router)
