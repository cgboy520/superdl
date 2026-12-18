"""Orders: a purchase order for every prepaid period (new, renewal, conversion), the top-up order
list with closing an unpaid order, and the admin purchase list."""

from httpx import AsyncClient

from tests.helpers import (
    admin_headers,
    create_order,
    fund_wallet,
    paid_order,
    provision_running,
    provision_subscription,
    user_headers_with_id,
)


async def purchases(client: AsyncClient, headers: dict) -> list[dict]:
    resp = await client.get("/api/v1/orders/purchases", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()["items"]


class TestPurchases:
    async def test_new_and_renewal_each_make_an_order(self, client: AsyncClient, sm, fake):
        """Fails when a prepaid debit is written without its order or with the wrong kind or
        amount."""
        headers, uuid, _uid, _sku, _key = await provision_subscription(
            client, sm, fake, "orders-1@test.local"
        )
        (first,) = await purchases(client, headers)
        assert (first["kind"], first["status"]) == ("instance_new", "paid")
        assert first["detail"]["period"] == "month" and first["instance_name"]
        resp = await client.post(
            f"/api/v1/instances/{uuid}/renew",
            json={"period": "week", "period_count": 2},
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
        latest, earlier = await purchases(client, headers)
        assert earlier["order_no"] == first["order_no"]
        assert (latest["kind"], latest["amount"]) == (
            "instance_renew",
            resp.json()["quote"]["amount"],
        )
        assert (latest["detail"]["period"], latest["detail"]["period_count"]) == ("week", 2)
        assert latest["order_no"] != first["order_no"]

    async def test_conversion_is_its_own_kind(self, client: AsyncClient, sm, fake):
        headers, uuid, user_id = await provision_running(
            client, sm, fake, email="orders-2@test.local"
        )
        await fund_wallet(sm, user_id, "20000.00")
        resp = await client.post(
            f"/api/v1/instances/{uuid}/subscribe",
            json={"period": "week", "period_count": 1},
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
        (order,) = await purchases(client, headers)
        assert (order["kind"], order["amount"]) == (
            "instance_convert",
            resp.json()["quote"]["amount"],
        )

    async def test_admin_list_filters_and_exports(self, client: AsyncClient, sm, fake):
        headers, _uuid, user_id, _sku, _key = await provision_subscription(
            client, sm, fake, "orders-3@test.local"
        )
        (mine,) = await purchases(client, headers)
        finance = await admin_headers(sm, client, role="finance")
        rows = (
            await client.get(
                "/api/admin/v1/purchases",
                params={"user_id": user_id, "kind": "instance_new"},
                headers=finance,
            )
        ).json()["items"]
        assert [(r["order_no"], r["user_id"]) for r in rows] == [(mine["order_no"], user_id)]
        none = (
            await client.get(
                "/api/admin/v1/purchases", params={"kind": "public_ip_new"}, headers=finance
            )
        ).json()["items"]
        assert none == []
        csv = await client.get(
            "/api/admin/v1/purchases/export", params={"lang": "en-US"}, headers=finance
        )
        assert csv.status_code == 200
        assert mine["order_no"] in csv.text and "Subscription" in csv.text

    async def test_other_users_orders_are_invisible(self, client: AsyncClient, sm, fake):
        await provision_subscription(client, sm, fake, "orders-4@test.local")
        other, _uid = await user_headers_with_id(client, "orders-5@test.local")
        assert await purchases(client, other) == []


class TestRecharges:
    async def test_list_shows_status_and_refunded_amount(self, client: AsyncClient, sm):
        headers, _uid = await user_headers_with_id(client, "orders-r1@test.local")
        paid = await paid_order(client, headers, "30.00")
        pending = await create_order(client, headers, "20.00")
        rows = (await client.get("/api/v1/wallet/recharges", headers=headers)).json()["items"]
        assert [(r["order_no"], r["status"]) for r in rows] == [
            (pending["order_no"], "pending"),
            (paid["order_no"], "paid"),
        ]
        assert rows[1]["refunded"] == "0.00" and rows[1]["paid_at"]
        only = (
            await client.get("/api/v1/wallet/recharges", params={"status": "paid"}, headers=headers)
        ).json()["items"]
        assert [r["order_no"] for r in only] == [paid["order_no"]]

    async def test_close_only_unpaid_own_orders(self, client: AsyncClient, sm):
        headers, _uid = await user_headers_with_id(client, "orders-r2@test.local")
        other, _ = await user_headers_with_id(client, "orders-r3@test.local")
        pending = await create_order(client, headers, "20.00")
        paid = await paid_order(client, headers, "30.00")
        url = f"/api/v1/wallet/recharges/{pending['order_no']}/close"
        assert (await client.post(url, headers=other)).status_code == 404
        resp = await client.post(url, headers=headers)
        assert resp.status_code == 200 and resp.json()["status"] == "closed"
        resp = await client.post(
            f"/api/v1/wallet/recharges/{paid['order_no']}/close", headers=headers
        )
        assert resp.status_code == 409
        assert resp.json()["message_key"] == "billing.orderNotPending"
