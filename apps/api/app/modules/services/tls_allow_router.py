"""The TLS entry's question before it loads or obtains a certificate (on_demand_tls ask in
deploy/app/k8s/05-caddy.yaml). Reached inside the cluster only: edge_guard and the gateway cut
/api/internal off from the public listeners.
"""

from fastapi import APIRouter, Response

from app.core.db import DbSession
from app.modules.services import service

router = APIRouter(tags=["tls-allow"], include_in_schema=False)


@router.get("/tls-allow")
async def allow_certificate(session: DbSession, domain: str | None = None) -> Response:
    """200 when the hostname belongs to a live instance or service, 404 otherwise; an error answer
    refuses the certificate as well."""
    allowed = await service.tls_host_allowed(session, domain)
    return Response(status_code=200 if allowed else 404)
