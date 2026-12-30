"""Handshakes with the TLS entry: certificate warm-up of new hostnames and the expiry probe of the
platform certificates, against a local TLS listener."""

# pyright: reportPrivateUsage=false

import asyncio
import base64
import datetime as dt
import ssl

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from prometheus_client import REGISTRY

from app.core import tls_edge
from app.core.config import Settings
from app.core.k8s import health

NOT_AFTER = dt.datetime(2031, 5, 6, 7, 8, 9, tzinfo=dt.UTC)


def _settings(addr: str) -> Settings:
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        environment="test",
        tls_edge_addr=addr,
        public_base_url="https://api.superdl.cn",
        web_base_url="https://Console.superdl.cn/",
        admin_host="admin.superdl.cn:443",
        admin_extra_hosts="ops.app.superdl.cn",
        config_encryption_key=base64.urlsafe_b64encode(b"k" * 32).decode(),
    )


def _sample(name: str, **labels: str) -> float | None:
    return REGISTRY.get_sample_value(name, labels)


@pytest.fixture
async def entry(tmp_path):
    """A TLS listener with a self-signed certificate; yields (address, server names it saw)."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "entry.test")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(NOT_AFTER - dt.timedelta(days=90))
        .not_valid_after(NOT_AFTER)
        .sign(key, hashes.SHA256())
    )
    (tmp_path / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (tmp_path / "key.pem").write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    seen: list[str | None] = []
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(tmp_path / "cert.pem", tmp_path / "key.pem")
    ctx.sni_callback = lambda _sock, server_name, _ctx: seen.append(server_name)

    async def _serve(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.close()

    server = await asyncio.start_server(_serve, "127.0.0.1", 0, ssl=ctx)
    port = server.sockets[0].getsockname()[1]
    try:
        yield f"127.0.0.1:{port}", seen
    finally:
        server.close()
        await server.wait_closed()


@pytest.fixture
async def closed_addr() -> str:
    """An address nothing listens on."""
    server = await asyncio.start_server(lambda _r, _w: None, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    server.close()
    await server.wait_closed()
    return f"127.0.0.1:{port}"


class TestProbe:
    async def test_expiry_of_every_platform_hostname_is_reported(self, entry):
        """Fails = the site certificate check and the expiry alerts read nothing or a wrong
        date."""
        addr, seen = entry
        assert await tls_edge.probe_platform_certificates(_settings(addr)) == 0
        hosts = ["admin.superdl.cn", "api.superdl.cn", "console.superdl.cn", "ops.app.superdl.cn"]
        assert sorted(h for h in seen if h) == hosts
        for host in hosts:
            assert _sample("superdl_cert_not_after_seconds", domain=host) == NOT_AFTER.timestamp()
            assert _sample("superdl_cert_probe_success", domain=host) == 1

    async def test_unreachable_entry_is_reported_as_failing(self, closed_addr):
        """Fails = an entry that is down keeps looking healthy on the last good value."""
        assert await tls_edge.probe_platform_certificates(_settings(closed_addr)) == 4
        assert _sample("superdl_cert_probe_success", domain="api.superdl.cn") == 0

    async def test_no_entry_address_reports_nothing(self):
        """A deployment without the entry (local development) reports no certificate state."""
        tls_edge.CERT_PROBE_SUCCESS.clear()
        assert await tls_edge.probe_platform_certificates(_settings("")) == 0
        assert _sample("superdl_cert_probe_success", domain="api.superdl.cn") is None


class TestWarm:
    async def test_first_handshake_names_the_new_hostname(self, entry):
        """Fails = the first visitor of a new instance waits for the certificate order."""
        addr, seen = entry
        before = _sample("superdl_tls_warm_total", result="ok") or 0
        host = "0e05c3daf14a4b6c8d2e9f7a1b3c5d7e.app.superdl.cn"
        tls_edge.warm_soon(host, _settings(addr))
        tls_edge.warm_soon(host, _settings(addr))
        assert list(tls_edge._warming) == [host]
        await tls_edge._warming[host]
        assert seen == [host]
        assert _sample("superdl_tls_warm_total", result="ok") == before + 1
        assert not tls_edge._warming

    async def test_failure_is_counted_and_never_raised(self, closed_addr):
        """Fails = a refused certificate breaks instance creation, or goes unnoticed."""
        before = _sample("superdl_tls_warm_total", result="failed") or 0
        tls_edge.warm_soon("svc-abc1234567.app.superdl.cn", _settings(closed_addr))
        await next(iter(tls_edge._warming.values()))
        assert _sample("superdl_tls_warm_total", result="failed") == before + 1

    async def test_without_an_entry_address_nothing_starts(self):
        tls_edge.warm_soon("svc-abc1234567.app.superdl.cn", _settings(""))
        assert not tls_edge._warming


class TestComponent:
    @pytest.mark.parametrize(
        ("ready", "desired", "state"),
        [(2, 2, "ok"), (1, 2, "degraded"), (0, 2, "down"), (0, 0, "down")],
    )
    def test_state_follows_the_ready_replicas(self, ready, desired, state):
        """Fails = the status page calls an entry with no ready replica healthy, or one that
        still serves through its other replica down."""
        row = health.WorkloadRow("superdl-caddy", "superdl", ready, desired, "caddy", "")
        facts = health.tls_edge_facts(row)
        assert facts.state == state
        assert facts.headline is not None and facts.headline.value == f"{ready}/{desired}"
