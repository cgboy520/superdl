"""Instance output endpoint: read from the log store in any status, the caller's own stream only,
truncation, IDOR, rate limit, log service down."""

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.modules.orchestrator import service as orch_service
from app.modules.orchestrator.models import Instance
from app.modules.orchestrator.reconciler import reconcile_once
from tests.helpers import drain, provision_running

pytestmark = pytest.mark.usefixtures("fake")


async def _get_logs(client: AsyncClient, headers: dict, uuid: str, **params: int):
    return await client.get(f"/api/v1/instances/{uuid}/logs", headers=headers, params=params)


async def _created_ns(sm, uuid: str) -> int:
    async with sm() as session:
        created = await session.scalar(select(Instance.created_at).where(Instance.uuid == uuid))
    return int(created.timestamp() * 1e9)


class TestInstanceLogs:
    async def test_output_is_readable_while_running_and_after_the_stop(
        self, client, sm, fake, log_store
    ):
        """The owner of a stopped or failed instance must still read what it printed; only the
        log store has it once the Pod is gone."""
        headers, uuid, user_id = await provision_running(client, sm, fake)
        start = await _created_ns(sm, uuid) + 1
        log_store.add_output(f"tenant-{user_id}", uuid, ["booting\n", "sshd up\n"], start_ns=start)

        running = await _get_logs(client, headers, uuid)
        assert running.status_code == 200, running.text
        body = running.json()
        assert body["truncated"] is False
        assert [line.split(" ", 1)[1] for line in body["lines"]] == ["booting", "sshd up"]
        assert body["lines"][0].split(" ", 1)[0].endswith("Z")

        await client.post(f"/api/v1/instances/{uuid}/stop", headers=headers)
        await drain(sm)
        await reconcile_once(sm)
        stopped = await _get_logs(client, headers, uuid)
        assert stopped.status_code == 200 and stopped.json() == body

    async def test_reads_only_its_own_workspace_in_the_tenant_scope(
        self, client, sm, fake, log_store
    ):
        """Another Pod of the namespace, another container and the platform scope must stay out,
        and nothing printed before the instance existed is shown."""
        headers, uuid, user_id = await provision_running(client, sm, fake)
        ns, created = f"tenant-{user_id}", await _created_ns(sm, uuid)
        log_store.add_output(ns, uuid, ["mine"], start_ns=created + 1)
        log_store.add_output(ns, "another-instance", ["other pod"], start_ns=created + 2)
        log_store.add_output(ns, uuid, ["an earlier Pod of that name"], start_ns=created - 10**9)
        side = {"namespace": ns, "pod": uuid, "container": "netgw-attach"}
        log_store.add("tenant", side, created + 3, "other container")
        log_store.add(
            "platform", {"namespace": ns, "pod": uuid, "container": "workspace"}, created + 4, "x"
        )

        body = (await _get_logs(client, headers, uuid)).json()
        assert [line.split(" ", 1)[1] for line in body["lines"]] == ["mine"]
        sent = log_store.requests[-1]
        assert sent.headers["x-scope-orgid"] == "tenant"
        assert sent.url.params["query"] == (
            f'{{namespace="{ns}", pod="{uuid}", container="workspace"}}'
        )

    async def test_tail_is_capped_and_says_when_older_lines_were_left_out(
        self, client, sm, fake, log_store
    ):
        headers, uuid, user_id = await provision_running(client, sm, fake)
        start = await _created_ns(sm, uuid) + 1
        log_store.add_output(f"tenant-{user_id}", uuid, list("abcde"), start_ns=start)

        body = (await _get_logs(client, headers, uuid, tail_lines=3)).json()
        assert [line.split(" ", 1)[1] for line in body["lines"]] == ["c", "d", "e"]
        assert body["truncated"] is True

        await _get_logs(client, headers, uuid, tail_lines=5000)
        assert log_store.requests[-1].url.params["limit"] == "2001"

    @pytest.mark.parametrize("kind", ["missing", "idor"])
    async def test_404_not_found_and_not_owner(self, client, sm, fake, log_store, kind: str):
        """Unknown and someone else's instances are both 404, without a log query."""
        headers, uuid, _user_id = await provision_running(client, sm, fake)
        if kind == "missing":
            resp = await _get_logs(client, headers, "0" * 32)
        else:
            other_headers, _other_uuid, _ = await provision_running(
                client, sm, fake, email="u13900000011@test.local"
            )
            resp = await _get_logs(client, other_headers, uuid)
        assert resp.status_code == 404
        assert resp.json()["code"] == "NOT_FOUND"
        assert log_store.requests == []

    async def test_rate_limit_per_minute(self, client, sm, fake, log_store):
        """Per-user cap per minute: reads up to the cap are 200, the next is 429."""
        headers, uuid, _user_id = await provision_running(client, sm, fake)
        for _ in range(orch_service.LOGS_PER_MINUTE_MAX):
            resp = await _get_logs(client, headers, uuid)
            assert resp.status_code == 200, resp.text
        resp = await _get_logs(client, headers, uuid)
        assert resp.status_code == 429
        assert resp.json()["code"] == "RATE_LIMITED"

    async def test_log_service_down_or_absent_is_one_error(self, client, sm, fake, log_store):
        """A log service that does not answer → unified error body (503), never a stack trace."""
        headers, uuid, _user_id = await provision_running(client, sm, fake)
        log_store.fail = True
        resp = await _get_logs(client, headers, uuid)
        assert resp.status_code == 503
        body = resp.json()
        assert (body["code"], body["message_key"]) == ("INTERNAL", "orchestrator.logsUnavailable")

    async def test_without_a_log_service_the_endpoint_says_unavailable(self, client, sm, fake):
        headers, uuid, _user_id = await provision_running(client, sm, fake)
        resp = await _get_logs(client, headers, uuid)
        assert resp.status_code == 503
        assert resp.json()["message_key"] == "orchestrator.logsUnavailable"
