"""Admin route × role auth matrix: the endpoint table is collected from app.openapi(), the matrix
is declared here, compared both ways.
Anonymous: anon endpoints must not 403, the rest 401; authenticated: admin always passes,
allow-listed roles must not 401/403, the rest 403."""

import re

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.security import create_token
from app.modules.adminapi.models import AdminUser

_ADMIN_ONLY: frozenset[str] = frozenset()
_OPS: frozenset[str] = frozenset({"ops"})
_OPS_RO: frozenset[str] = frozenset({"ops", "readonly"})
_ANY_READ: frozenset[str] = frozenset({"ops", "finance", "readonly"})
_FIN: frozenset[str] = frozenset({"finance"})
_FIN_RO: frozenset[str] = frozenset({"finance", "readonly"})

MATRIX: dict[str, str | frozenset[str]] = {
    "GET /api/admin/v1/adjustments": _FIN_RO,
    "GET /api/admin/v1/adjustments/export": _FIN_RO,
    "POST /api/admin/v1/adjustments": _FIN,
    "GET /api/admin/v1/admins": _ADMIN_ONLY,
    "POST /api/admin/v1/admins": _ADMIN_ONLY,
    "PATCH /api/admin/v1/admins/{admin_id}": _ADMIN_ONLY,
    "POST /api/admin/v1/admins/{admin_id}/mfa/reset": _ADMIN_ONLY,
    "POST /api/admin/v1/admins/{admin_id}/reset-password": _ADMIN_ONLY,
    "GET /api/admin/v1/alerts": _ANY_READ,
    "POST /api/admin/v1/alerts/ack": _OPS,
    "GET /api/admin/v1/alerts/groups": _ANY_READ,
    "GET /api/admin/v1/alerts/summary": _ANY_READ,
    "POST /api/admin/v1/alerts/{alert_id}/ack": _OPS,
    "GET /api/admin/v1/announcements": _ANY_READ,
    "POST /api/admin/v1/announcements": _OPS,
    "POST /api/admin/v1/announcements/{announcement_id}/revoke": _OPS,
    "GET /api/admin/v1/audit": _ANY_READ,
    "GET /api/admin/v1/audit/export": _ANY_READ,
    "POST /api/admin/v1/auth/login": "anon",
    "POST /api/admin/v1/auth/login/mfa": "anon",
    "POST /api/admin/v1/auth/logout": "any",
    "POST /api/admin/v1/auth/mfa/setup/begin": "anon",
    "POST /api/admin/v1/auth/mfa/setup/confirm": "anon",
    "POST /api/admin/v1/auth/refresh": "anon",
    "GET /api/admin/v1/cluster/components/{component_key}/probe": _OPS_RO,
    "GET /api/admin/v1/cluster/gpu-models": _OPS_RO,
    "GET /api/admin/v1/cluster/status": _OPS_RO,
    "POST /api/admin/v1/cluster/test-connection": _OPS,
    "GET /api/admin/v1/deletion-requests": _ANY_READ,
    "POST /api/admin/v1/deletion-requests/{request_id}/reject": _ADMIN_ONLY,
    "GET /api/admin/v1/finance/anomalies": _FIN_RO,
    "POST /api/admin/v1/finance/orders/{order_no}/backfill": _FIN,
    "POST /api/admin/v1/finance/orders/{order_no}/verify": _FIN,
    "POST /api/admin/v1/finance/reversals/{order_no}/resolve": _FIN,
    "GET /api/admin/v1/finance/settlement-gaps": _FIN_RO,
    "POST /api/admin/v1/finance/settlement-gaps/{gap_id}/replay": _FIN,
    "POST /api/admin/v1/finance/settlement-gaps/{gap_id}/resolve": _FIN,
    "GET /api/admin/v1/health": _ANY_READ,
    "GET /api/admin/v1/health/history": _ANY_READ,
    "GET /api/admin/v1/images": _OPS_RO,
    "POST /api/admin/v1/images": _OPS,
    "DELETE /api/admin/v1/images/{image_id}": _OPS,
    "PATCH /api/admin/v1/images/{image_id}": _OPS,
    "GET /api/admin/v1/images/{image_id}/nodes": _OPS_RO,
    "GET /api/admin/v1/custom-images": _OPS_RO,
    "GET /api/admin/v1/custom-images/usage": _OPS_RO,
    "DELETE /api/admin/v1/custom-images/{uuid}": _OPS,
    "POST /api/admin/v1/images/{image_id}/prewarm": _OPS,
    "GET /api/admin/v1/instances": _ANY_READ,
    "GET /api/admin/v1/services": _ANY_READ,
    "GET /api/admin/v1/instances/{uuid}/events": _ANY_READ,
    "GET /api/admin/v1/instances/{uuid}/logs": _OPS,
    "POST /api/admin/v1/instances/{uuid}/force-stop": _OPS,
    "POST /api/admin/v1/instances/{uuid}/preempt": _OPS,
    "GET /api/admin/v1/invoices": _FIN,
    "GET /api/admin/v1/invoices/export": _FIN,
    "GET /api/admin/v1/invoices/{invoice_id}": _FIN,
    "POST /api/admin/v1/invoices/{invoice_id}/issue": _FIN,
    "POST /api/admin/v1/invoices/{invoice_id}/send": _FIN,
    "POST /api/admin/v1/invoices/{invoice_id}/reject": _FIN,
    "POST /api/admin/v1/invoices/{invoice_id}/reverse": _FIN,
    "POST /api/admin/v1/invoices/{invoice_id}/reverse/decline": _FIN,
    "POST /api/admin/v1/invoices/{invoice_id}/files": _FIN,
    "GET /api/admin/v1/invoices/{invoice_id}/files/{file_id}": _FIN,
    "DELETE /api/admin/v1/invoices/{invoice_id}/files/{file_id}": _FIN,
    "GET /api/admin/v1/legal-docs": _ANY_READ,
    "GET /api/admin/v1/logs": _OPS_RO,
    "GET /api/admin/v1/monitoring/panels/{panel}": _ANY_READ,
    "GET /api/admin/v1/netgw/gateways": _ANY_READ,
    "POST /api/admin/v1/netgw/gateways/{uuid}/delete": _OPS,
    "GET /api/admin/v1/public-ips": _ANY_READ,
    "POST /api/admin/v1/public-ips": _OPS,
    "GET /api/admin/v1/public-ips/bindings": _ANY_READ,
    "POST /api/admin/v1/public-ips/bindings/{uuid}/release": _OPS,
    "DELETE /api/admin/v1/public-ips/{ip_id}": _OPS,
    "PATCH /api/admin/v1/public-ips/{ip_id}": _OPS,
    "GET /api/admin/v1/orgs": _ANY_READ,
    "GET /api/admin/v1/orgs/{uuid}": _ANY_READ,
    "POST /api/admin/v1/orgs/{uuid}/dissolve": _OPS,
    "POST /api/admin/v1/orgs/{uuid}/members/remove": _OPS,
    "POST /api/admin/v1/orgs/{uuid}/transfer": _ADMIN_ONLY,
    "PUT /api/admin/v1/legal-docs/versions/{version_id}": _ADMIN_ONLY,
    "POST /api/admin/v1/legal-docs/versions/{version_id}/archive": _ADMIN_ONLY,
    "POST /api/admin/v1/legal-docs/versions/{version_id}/publish": _ADMIN_ONLY,
    "GET /api/admin/v1/legal-docs/{doc_key}/versions": _ANY_READ,
    "POST /api/admin/v1/legal-docs/{doc_key}/versions": _ADMIN_ONLY,
    "GET /api/admin/v1/mail-templates": _ADMIN_ONLY,
    "PUT /api/admin/v1/mail-templates/{kind}": _ADMIN_ONLY,
    "POST /api/admin/v1/mail-templates/{kind}/test": _ADMIN_ONLY,
    "GET /api/admin/v1/deployment": _ANY_READ,
    "GET /api/admin/v1/me": "any",
    "POST /api/admin/v1/me/mfa/recovery-codes": "any",
    "POST /api/admin/v1/me/password": "any",
    "GET /api/admin/v1/node-enrollments": _OPS_RO,
    "POST /api/admin/v1/node-enrollments": _OPS,
    "POST /api/admin/v1/node-enrollments/{enrollment_id}/regenerate": _OPS,
    "POST /api/admin/v1/node-enrollments/{enrollment_id}/revoke": _OPS,
    "GET /api/admin/v1/nodes": _OPS_RO,
    "POST /api/admin/v1/nodes/{node_name}/cordon": _OPS,
    "POST /api/admin/v1/nodes/{node_name}/decommission": _OPS,
    "GET /api/admin/v1/nodes/{node_name}/metrics": _OPS_RO,
    "POST /api/admin/v1/nodes/{node_name}/switch-type": _OPS,
    "POST /api/admin/v1/nodes/{node_name}/uncordon": _OPS,
    "GET /api/admin/v1/orders": _FIN_RO,
    "GET /api/admin/v1/orders/export": _FIN_RO,
    "GET /api/admin/v1/purchases": _FIN_RO,
    "GET /api/admin/v1/purchases/export": _FIN_RO,
    "GET /api/admin/v1/outbox/dead": _OPS_RO,
    "GET /api/admin/v1/outbox/summary": _OPS_RO,
    "POST /api/admin/v1/outbox/{task_id}/discard": _OPS,
    "POST /api/admin/v1/outbox/{task_id}/retry": _OPS,
    "GET /api/admin/v1/overview": _ANY_READ,
    "GET /api/admin/v1/platform-config": _ADMIN_ONLY,
    "PUT /api/admin/v1/platform-config": _ADMIN_ONLY,
    "POST /api/admin/v1/platform-config/test-email": _ADMIN_ONLY,
    "POST /api/admin/v1/platform-config/test-sms": _ADMIN_ONLY,
    "POST /api/admin/v1/platform-config/test-registry": _ADMIN_ONLY,
    "GET /api/admin/v1/policies": _ANY_READ,
    "PUT /api/admin/v1/policies": _ADMIN_ONLY,
    "GET /api/admin/v1/reconciliation": _FIN_RO,
    "GET /api/admin/v1/reconciliation/export": _FIN_RO,
    "GET /api/admin/v1/refunds": _FIN_RO,
    "GET /api/admin/v1/refunds/export": _FIN_RO,
    "POST /api/admin/v1/refunds/{refund_id}/cancel": _FIN,
    "POST /api/admin/v1/refunds/{refund_id}/payout": _FIN,
    "POST /api/admin/v1/refunds/{refund_id}/review": _FIN,
    "GET /api/admin/v1/reports/revenue": _ANY_READ,
    "GET /api/admin/v1/site": "anon",
    "GET /api/admin/v1/skus": _ANY_READ,
    "POST /api/admin/v1/skus": _ADMIN_ONLY,
    "GET /api/admin/v1/skus/capacity-preview": _OPS_RO,
    "GET /api/admin/v1/skus/placement": _OPS_RO,
    "PATCH /api/admin/v1/skus/{sku_id}": _ADMIN_ONLY,
    "GET /api/admin/v1/skus/{sku_id}/impact": _ANY_READ,
    "GET /api/admin/v1/tenants": _ANY_READ,
    "GET /api/admin/v1/tenants/{user_id}/adjust-context": _ANY_READ,
    "GET /api/admin/v1/tenants/{user_id}/bills": _ANY_READ,
    "POST /api/admin/v1/tenants/{user_id}/freeze": _OPS,
    "GET /api/admin/v1/tenants/{user_id}/ledger": _ANY_READ,
    "GET /api/admin/v1/tenants/{user_id}/ledger/export": _ANY_READ,
    "GET /api/admin/v1/tenants/{user_id}/quota": _ANY_READ,
    "PUT /api/admin/v1/tenants/{user_id}/quota": _OPS,
    "DELETE /api/admin/v1/tenants/{user_id}/real-name": _OPS,
    "PUT /api/admin/v1/tenants/{user_id}/real-name": _OPS,
    "POST /api/admin/v1/tenants/{user_id}/unfreeze": _OPS,
    "GET /api/admin/v1/tickets": _ANY_READ,
    "GET /api/admin/v1/tickets/count": _ANY_READ,
    "GET /api/admin/v1/tickets/{ticket_id}": _ANY_READ,
    "POST /api/admin/v1/tickets/{ticket_id}/reply": _OPS,
    "POST /api/admin/v1/tickets/{ticket_id}/status": _OPS,
    "GET /api/admin/v1/workers": _OPS_RO,
}

_ROLES = ("readonly", "ops", "finance", "admin")


def _collect_admin_endpoints() -> set[str]:
    """Collect the admin endpoint table from OpenAPI."""
    from app.main import create_app

    spec = create_app().openapi()
    out: set[str] = set()
    for path, ops in spec["paths"].items():
        if not path.startswith("/api/admin/v1"):
            continue
        for method in ops:
            out.add(f"{method.upper()} {path}")
    return out


def test_matrix_matches_openapi_table() -> None:
    endpoints = _collect_admin_endpoints()
    missing = endpoints - MATRIX.keys()
    stale = MATRIX.keys() - endpoints
    assert not missing and not stale, (
        f"role matrix out of sync; unregistered endpoints: {sorted(missing)};"
        f" stale entries: {sorted(stale)}"
    )


def _sample_url(path: str) -> str:
    """Replace path parameters with sample values."""

    def repl(m: re.Match[str]) -> str:
        name = m.group(1)
        if name == "uuid":
            return "00000000-0000-0000-0000-000000000000"
        if name == "order_no":
            return "NOPE000000"
        if name == "node_name":
            return "node-nope"
        if name == "doc_key":
            return "terms"
        return "999999"

    return re.sub(r"\{(\w+)\}", repl, path)


async def _mint_admin_headers(sm: async_sessionmaker[AsyncSession], role: str) -> dict[str, str]:
    """Insert the AdminUser row directly + mint an admin-audience token; re-minting for a role uses
    the existing row's current version."""
    async with sm() as session:
        admin = (
            await session.execute(select(AdminUser).where(AdminUser.username == f"matrix-{role}"))
        ).scalar_one_or_none()
        if admin is None:
            admin = AdminUser(
                username=f"matrix-{role}", password_hash="x", role=role, status="active"
            )
            session.add(admin)
            await session.commit()
            await session.refresh(admin)
        token = create_token(str(admin.id), "admin", extra={"ver": admin.token_version})
    return {"Authorization": f"Bearer {token}"}


async def test_endpoint_role_gate(
    client: AsyncClient, sm: async_sessionmaker[AsyncSession]
) -> None:
    headers_by_role = {role: await _mint_admin_headers(sm, role) for role in _ROLES}

    async def call(method: str, url: str, headers: dict[str, str] | None) -> int:
        kwargs: dict = {"headers": headers or {}}
        if method != "GET":
            kwargs["json"] = {}
        resp = await client.request(method, url, **kwargs)
        return resp.status_code

    failures: list[str] = []
    for endpoint in sorted(MATRIX):
        method, path = endpoint.split(" ", 1)
        allowed = MATRIX[endpoint]
        url = _sample_url(path)

        anon_status = await call(method, url, None)
        if allowed == "anon":
            if anon_status == 403:
                failures.append(f"anon endpoint must not 403: {endpoint}")
        elif anon_status != 401:
            failures.append(f"anonymous should be 401: {endpoint} -> {anon_status}")

        for role in _ROLES:
            status = await call(method, url, headers_by_role[role])
            if allowed == "anon":
                if status == 403:
                    failures.append(f"anon endpoint with a token must not 403: {endpoint} ({role})")
            elif allowed == "any" or role == "admin" or role in allowed:
                if status in (401, 403):
                    failures.append(
                        f"{role} should pass the role gate: {endpoint} -> {status}"
                        " (business 404/422 ok, 401/403 not)"
                    )
            elif status != 403:
                failures.append(f"{role} should be blocked with 403: {endpoint} -> {status}")

        if endpoint == "POST /api/admin/v1/auth/logout":
            headers_by_role = {role: await _mint_admin_headers(sm, role) for role in _ROLES}

    joined = "\n".join(failures)
    assert not failures, f"role gate matrix mismatch ({len(failures)} cases):\n{joined}"
