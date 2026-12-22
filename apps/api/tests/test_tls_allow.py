"""The TLS entry's question /api/internal/v1/tls-allow: which hostnames may hold a certificate."""

import pytest

from app.core.config import get_settings
from app.modules.orchestrator.reconciler import reconcile_once
from tests.helpers import drain, provision_running, provision_service

pytestmark = pytest.mark.usefixtures("fake")

ALLOW_PATH = "/api/internal/v1/tls-allow"


def host_for(label: str) -> str:
    return f"{label}.{get_settings().instance_domain_suffix}"


async def allowed(client, domain: str | None) -> bool:
    resp = await client.get(ALLOW_PATH, params={"domain": domain} if domain is not None else None)
    assert resp.status_code in (200, 404), resp.text
    assert resp.content == b""
    return resp.status_code == 200


class TestInstanceHosts:
    async def test_live_instance_host_is_allowed_until_release(self, client, sm, fake):
        """Fails closed = a new instance's web entry never gets a certificate; fails open = a
        released instance's hostname keeps drawing certificates from the issuers' quota."""
        headers, uuid, user_id = await provision_running(
            client, sm, fake, email="u13900000601@test.local"
        )
        assert await allowed(client, host_for(uuid))
        assert await allowed(client, host_for(uuid).upper())
        await client.post(f"/api/v1/instances/{uuid}/stop", headers=headers)
        assert await allowed(client, host_for(uuid))
        await drain(sm)
        fake.finish_delete(f"tenant-{user_id}", uuid)
        await reconcile_once(sm)
        resp = await client.delete(f"/api/v1/instances/{uuid}", headers=headers)
        assert resp.status_code in (200, 202), resp.text
        assert not await allowed(client, host_for(uuid))

    async def test_unknown_instance_is_refused(self, client):
        assert not await allowed(client, host_for("0" * 32))


class TestServiceHosts:
    async def test_endpoint_is_allowed_until_the_service_is_deleted(self, client, sm, fake):
        """The endpoint keeps its certificate while the service is stopped and loses it once the
        deleted service's instance is released."""
        headers, svc, user_id = await provision_service(
            client, sm, fake, email="u13900000602@test.local"
        )
        slug = svc["slug"]
        assert await allowed(client, host_for(slug))
        await client.post(f"/api/v1/services/{slug}/stop", headers=headers)
        await drain(sm)
        fake.finish_delete(f"tenant-{user_id}", svc["current_instance"]["uuid"])
        await reconcile_once(sm)
        assert await allowed(client, host_for(slug))
        assert (await client.delete(f"/api/v1/services/{slug}", headers=headers)).status_code == 200
        await drain(sm)
        await reconcile_once(sm)
        assert not await allowed(client, host_for(slug))

    async def test_revision_instance_has_no_hostname_of_its_own(self, client, sm, fake):
        """A service's instance is reached through the endpoint only: its uuid is no hostname."""
        _, svc, _ = await provision_service(client, sm, fake, email="u13900000603@test.local")
        assert not await allowed(client, host_for(svc["current_instance"]["uuid"]))


class TestShapes:
    @pytest.mark.parametrize(
        "label",
        [
            "www",
            "svc-abc",
            "svc-" + "a" * 11,
            "svc-ABCDEFGH01",
            "g" * 32,
            "a" * 31,
            "a" * 33,
            "x." + "0" * 32,
        ],
    )
    async def test_labels_of_another_shape_are_refused(self, client, label):
        """Fails = anyone pointing a guessed name at the entry makes it order certificates."""
        assert not await allowed(client, host_for(label))

    async def test_hosts_outside_the_suffix_are_refused(self, client, sm, fake):
        _, uuid, _ = await provision_running(client, sm, fake, email="u13900000604@test.local")
        assert not await allowed(client, f"{uuid}.evil.example.com")
        assert not await allowed(client, get_settings().instance_domain_suffix)
        assert not await allowed(client, uuid)
        assert not await allowed(client, "")
        assert not await allowed(client, None)

    async def test_not_in_openapi(self, client):
        assert ALLOW_PATH not in (await client.get("/openapi.json")).json()["paths"]
