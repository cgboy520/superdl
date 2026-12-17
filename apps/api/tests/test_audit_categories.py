"""Operation records: which requests are recorded, the category and action key each carries, who
the actor is on sign-in, and the list filters."""

import re
from collections import Counter

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from app.core import opscopy
from app.core.audit import (
    AUDIT_CATEGORIES,
    AuditLog,
    audit_category,
    audit_excluded,
    audit_route_table,
    legacy_action_patterns,
)
from app.core.outbox import OutboxTask
from app.main import app
from tests.helpers import (
    admin_headers,
    admin_login,
    age_sms_codes,
    create_user_with_key,
    current_refresh_token,
    refresh_via_cookie,
    register,
)

pytestmark = pytest.mark.usefixtures("fake")

WRITE_METHODS = ("post", "put", "patch", "delete")
MACHINE_ROUTES = {
    "POST /api/v1/auth/refresh",
    "POST /api/admin/v1/auth/refresh",
    "POST /api/v1/webhooks/alertmanager",
    "POST /api/v1/webhooks/alipay",
    "POST /api/v1/webhooks/wechatpay",
    "POST /api/v1/webhooks/stripe",
    "POST /api/v1/webhooks/mock",
    "POST /api/v1/node-enroll/bootstrap",
    "POST /api/v1/node-enroll/progress",
}
#: Bookkeeping the console does while a person works.
BOOKKEEPING_ROUTES = {
    "POST /api/v1/notifications/read-all",
    "POST /api/v1/notifications/{notification_id}/read",
    "PUT /api/v1/custom-images/{uuid}/chunks/{index}",
}


def _write_routes() -> list[tuple[str, str, str]]:
    """(METHOD path, concrete path, route function name) of every write route."""
    out = []
    for path, ops in app.openapi()["paths"].items():
        for method, op in ops.items():
            if method not in WRITE_METHODS:
                continue
            suffix = re.sub(r"\W", "_", path) + "_" + method
            assert op["operationId"].endswith(suffix)
            name = op["operationId"][: -len(suffix)]
            out.append((f"{method.upper()} {path}", re.sub(r"\{[^}]+\}", "1", path), name))
    return out


async def _rows(sm, *where) -> list[AuditLog]:
    async with sm() as session:
        stmt = select(AuditLog).where(*where).order_by(AuditLog.id)
        return list((await session.execute(stmt)).scalars())


class TestRouteTable:
    def test_only_machine_calls_and_bookkeeping_are_excluded(self):
        """Fails when a route a person decides on drops out of the records, or a new machine
        route starts filling them."""
        excluded = {route for route, concrete, _name in _write_routes() if audit_excluded(concrete)}
        assert excluded == MACHINE_ROUTES | BOOKKEEPING_ROUTES
        assert not audit_excluded("/api/v1/custom-images/abc/complete")
        assert not audit_excluded("/api/v1/custom-images")

    def test_every_recorded_action_has_a_label(self):
        """The console shows the label of the route function; a route without one shows its raw
        method and path."""
        recorded = {
            name for _route, concrete, name in _write_routes() if not audit_excluded(concrete)
        }
        audited_reads = {
            "admin_list_tenants",
            "admin_list_invoices",
            "admin_invoices_export",
            "admin_audit_export",
            "admin_instance_logs",
            "org_finance",
        }
        assert set(opscopy.AUDIT_ACTIONS) == recorded | audited_reads
        assert set(opscopy.AUDIT_CATEGORIES) == set(AUDIT_CATEGORIES)

    def test_every_recorded_route_has_a_category_and_a_unique_action_key(self):
        """The console labels an operation by the route function name: two routes sharing one
        name would share a label."""
        recorded = [r for r in _write_routes() if not audit_excluded(r[1])]
        names = Counter(name for _route, _concrete, name in recorded)
        assert [n for n, count in names.items() if count > 1 or not n] == []
        for route, concrete, _name in recorded:
            category = audit_category(concrete)
            assert category in AUDIT_CATEGORIES and category != "system", route
            if "/api/admin/" in concrete:
                assert category in ("operator", "auth"), route

    @pytest.mark.parametrize(
        ("path", "category"),
        [
            ("/api/admin/v1/auth/login", "auth"),
            ("/api/admin/v1/me/password", "auth"),
            ("/api/admin/v1/me/mfa/recovery-codes", "auth"),
            ("/api/admin/v1/admins/3/mfa/reset", "operator"),
            ("/api/admin/v1/tenants/3/freeze", "operator"),
            ("/api/v1/auth/register", "auth"),
            ("/api/v1/me/password", "auth"),
            ("/api/v1/instances", "tenant"),
        ],
    )
    def test_category_rules(self, path, category):
        assert audit_category(path) == category


class TestWhatIsRecorded:
    async def test_machine_calls_write_nothing_sign_in_still_does(self, client: AsyncClient, sm):
        await register(client, "u13800000401@test.local")
        async with sm() as session:
            before = (
                await session.execute(select(func.count()).select_from(AuditLog))
            ).scalar_one()

        assert (await refresh_via_cookie(client, current_refresh_token(client))).status_code == 200
        await client.post("/api/admin/v1/auth/refresh", json={"refresh_token": "nope"})
        await client.post(
            "/api/v1/webhooks/alertmanager",
            json={"alerts": []},
            headers={"Authorization": "Bearer test-alertmanager-token"},
        )
        await client.post("/api/v1/webhooks/mock", json={})
        await client.post("/api/v1/node-enroll/progress", json={})
        async with sm() as session:
            after = (await session.execute(select(func.count()).select_from(AuditLog))).scalar_one()
        assert after == before

        await client.post(
            "/api/v1/auth/login", json={"handle": "u13800000401@test.local", "password": "wrong"}
        )
        (failed,) = await _rows(sm, AuditLog.action_key == "login")
        assert (failed.category, failed.result, failed.actor_type) == ("auth", 400, "anonymous")

    async def test_user_sign_up_and_sign_in_carry_the_user(self, client: AsyncClient, sm):
        """A successful sign-in is recorded under the person who signed in, not as anonymous."""
        _, user_id, _ = await create_user_with_key(client, "u13800000402@test.local")
        await age_sms_codes(sm)
        await client.post(
            "/api/v1/auth/verification-code",
            json={"handle": "u13800000402@test.local", "purpose": "login"},
        )
        resp = await client.post(
            "/api/v1/auth/login", json={"handle": "u13800000402@test.local", "code": "123456"}
        )
        assert resp.status_code == 200, resp.text
        (signed_up,) = await _rows(sm, AuditLog.action_key == "register")
        (signed_in,) = await _rows(sm, AuditLog.action_key == "login")
        for row in (signed_up, signed_in):
            assert (row.actor_type, row.actor_id, row.category) == ("user", str(user_id), "auth")

    async def test_admin_two_step_sign_in_carries_the_admin(self, client: AsyncClient, sm):
        from app.modules.adminapi.models import AdminUser

        headers = await admin_headers(sm, client, role="ops", username="audit-ops")
        async with sm() as session:
            admin_id = (
                await session.execute(select(AdminUser.id).where(AdminUser.username == "audit-ops"))
            ).scalar_one()
        (bound,) = await _rows(sm, AuditLog.action_key == "mfa_setup_confirm")
        assert (bound.actor_type, bound.actor_id, bound.category) == (
            "admin",
            str(admin_id),
            "auth",
        )

        assert (await admin_login(client, "audit-ops", "wrong-pass")).status_code in (400, 401)
        failed = (await _rows(sm, AuditLog.action_key == "admin_login"))[-1]
        assert failed.actor_type == "anonymous" and failed.result >= 400

        listed = (
            await client.get("/api/admin/v1/audit", params={"actor": "audit-ops"}, headers=headers)
        ).json()
        assert [r["action_key"] for r in listed] == ["mfa_setup_confirm"]
        assert listed[0]["actor_label"] == "audit-ops"

    async def test_operations_without_a_reason_are_still_recorded(self, client: AsyncClient, sm):
        """Dropping the reason prompt must not drop the record of who did what."""
        ops = await admin_headers(sm, client, role="ops")
        admin = await admin_headers(sm, client, role="admin")
        published = await client.post(
            "/api/admin/v1/announcements",
            json={"title": "maintenance", "content": "tonight"},
            headers=ops,
        )
        assert published.status_code in (200, 201), published.text
        ann_id = (await client.get("/api/admin/v1/announcements", headers=ops)).json()[0]["id"]
        async with sm() as session:
            task = OutboxTask(type="orgs.invite_notify", payload={}, status="dead", retries=5)
            session.add(task)
            await session.commit()
            task_id = task.id
        calls = [
            await client.post(f"/api/admin/v1/announcements/{ann_id}/revoke", headers=ops),
            await client.post(f"/api/admin/v1/outbox/{task_id}/discard", headers=ops),
            await client.put(
                "/api/admin/v1/policies", json={"updates": {"disk_min_gb": "20"}}, headers=admin
            ),
        ]
        assert [c.status_code for c in calls] == [200, 200, 200], [c.text for c in calls]
        for key in (
            "admin_revoke_announcement",
            "admin_discard_dead_task",
            "admin_update_policies",
        ):
            (row,) = await _rows(sm, AuditLog.action_key == key)
            assert (row.actor_type, row.category, row.result) == ("admin", "operator", 200), key
            assert "reason" not in (row.detail or {}), key
        (policy,) = await _rows(sm, AuditLog.action_key == "admin_update_policies")
        assert policy.detail is not None and policy.detail["after"] == {"disk_min_gb": "20"}


class TestListFilters:
    async def test_category_result_action_key_and_request_id(self, client: AsyncClient, sm):
        ops = await admin_headers(sm, client, role="ops")
        user = await register(client, "u13800000403@test.local")
        uid = user["user"]["id"]
        frozen = await client.post(f"/api/admin/v1/tenants/{uid}/freeze", headers=ops)
        missing = await client.post("/api/admin/v1/tenants/999999/freeze", headers=ops)
        assert (frozen.status_code, missing.status_code) == (200, 404)

        async def listed(**params) -> list[dict]:
            resp = await client.get("/api/admin/v1/audit", params=params, headers=ops)
            assert resp.status_code == 200, resp.text
            return resp.json()

        operator = await listed(category="operator")
        assert [r["result"] for r in operator] == [404, 200]
        assert {r["action_key"] for r in operator} == {"admin_freeze_tenant"}
        assert [r["result"] for r in await listed(category="operator", result="failed")] == [404]
        assert [r["result"] for r in await listed(category="operator", result="ok")] == [200]

        both = await listed(category=["operator", "auth"])
        assert {r["category"] for r in both} == {"operator", "auth"}
        tenant_only = await listed(category="tenant")
        assert all(r["category"] == "tenant" for r in tenant_only)

        by_request = await listed(request_id=frozen.headers["x-request-id"])
        assert [(r["action_key"], r["target"]) for r in by_request] == [
            ("admin_freeze_tenant", f"user:{uid}")
        ]
        assert by_request[0]["actor_label"] == "ops-user"
        assert await listed(actor="nobody-by-that-name") == []
        bad = await client.get("/api/admin/v1/audit", params={"category": "typo"}, headers=ops)
        assert bad.status_code == 422


class TestRowsWithoutActionKey:
    async def test_the_operation_is_read_from_the_stored_method_and_path(
        self, client: AsyncClient, sm
    ):
        """A row stored without action_key names its operation through the route its method and
        path match today; a path no route serves any more keeps none. Broken = older records show
        the raw path instead of the operation."""
        ops = await admin_headers(sm, client, role="ops")
        async with sm() as session:
            session.add_all(
                [
                    AuditLog(
                        actor_type="admin",
                        actor_id="1",
                        action="admin.POST /api/admin/v1/tenants/42/freeze",
                        category="operator",
                        target="user:42",
                        result=200,
                    ),
                    AuditLog(
                        actor_type="admin",
                        actor_id="1",
                        action="admin.POST /api/admin/v1/gone/42/retired",
                        category="operator",
                        result=200,
                    ),
                    AuditLog(
                        actor_type="system",
                        action="settlement.replay",
                        category="system",
                        result=200,
                    ),
                ]
            )
            await session.commit()
        listed = (
            await client.get(
                "/api/admin/v1/audit", params={"category": ["operator", "system"]}, headers=ops
            )
        ).json()
        keys = {r["action"]: r["action_key"] for r in listed}
        assert keys == {
            "admin.POST /api/admin/v1/tenants/42/freeze": "admin_freeze_tenant",
            "admin.POST /api/admin/v1/gone/42/retired": None,
            "settlement.replay": None,
        }
        exported = await client.get(
            "/api/admin/v1/audit/export", params={"category": "operator"}, headers=ops
        )
        assert exported.status_code == 200, exported.text
        lines = [line for line in exported.text.splitlines() if "admin.POST" in line]
        named = [line for line in lines if ",admin_freeze_tenant," in line]
        assert len(lines) == 2
        assert len(named) == 1 and "/tenants/42/freeze" in named[0]

    async def test_filtering_by_operation_finds_rows_stored_without_action_key(
        self, client: AsyncClient, sm
    ):
        """Broken = the operation filter lists only rows written with action_key, so older records
        of the same operation drop out of the list that shows them."""
        ops = await admin_headers(sm, client, role="ops")
        async with sm() as session:
            session.add_all(
                [
                    AuditLog(
                        actor_type="admin",
                        actor_id="1",
                        action="admin.POST /api/admin/v1/tenants/42/freeze",
                        category="operator",
                        result=200,
                    ),
                    AuditLog(
                        actor_type="admin",
                        actor_id="1",
                        action="admin.POST /api/admin/v1/tenants/42/unfreeze",
                        category="operator",
                        result=200,
                    ),
                    AuditLog(
                        actor_type="admin",
                        actor_id="1",
                        action="POST /api/admin/v1/tenants/7/freeze",
                        action_key="admin_freeze_tenant",
                        category="operator",
                        result=200,
                    ),
                ]
            )
            await session.commit()
        listed = (
            await client.get(
                "/api/admin/v1/audit", params={"action_key": "admin_freeze_tenant"}, headers=ops
            )
        ).json()
        assert sorted(r["action"] for r in listed) == [
            "POST /api/admin/v1/tenants/7/freeze",
            "admin.POST /api/admin/v1/tenants/42/freeze",
        ]
        assert {r["action_key"] for r in listed} == {"admin_freeze_tenant"}

    def test_a_route_that_wins_the_same_path_is_left_out_of_the_legacy_match(self):
        """Broken = filtering by a parameterised operation also lists older rows of a fixed route
        under the same prefix (an export listed as a read of one object)."""
        table = audit_route_table(
            {
                "paths": {
                    "/x/{item_id}": {"get": {"operationId": "get_x_x__item_id__get"}},
                    "/x/export": {"get": {"operationId": "export_x_x_export_get"}},
                    "/y/{item_id}": {"get": {"operationId": "get_y_y__item_id__get"}},
                }
            }
        )
        matching, shadowing = legacy_action_patterns(table, "get_x") or ((), ())
        assert len(matching) == 1 and len(shadowing) == 1
        assert re.search(matching[0], "admin.GET /x/42") and re.search(matching[0], "GET /x/export")
        assert re.search(shadowing[0], "GET /x/export") and not re.search(shadowing[0], "GET /x/42")
        assert legacy_action_patterns(table, "export_x") == (
            (matching[0].replace("[^/]+", "export"),),
            (),
        )
        assert legacy_action_patterns(table, "no_such_operation") is None
