"""Handshakes with the TLS entry (deploy/app/k8s/05-caddy.yaml) from inside the cluster: the
certificate of a new hostname is obtained on its first handshake, so the worker makes that one
before a user does, and the expiry of the platform certificates is read from the ones it serves.
"""

import asyncio
import ssl
from urllib.parse import urlsplit

from cryptography import x509

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.core.metrics import CERT_NOT_AFTER, CERT_PROBE_SUCCESS, TLS_WARM_TOTAL

logger = get_logger(__name__)

#: A first handshake waits for the issuer: an ACME order takes seconds, a slow one tens of them.
WARM_TIMEOUT_SECONDS = 90.0
PROBE_TIMEOUT_SECONDS = 10.0
_warming: dict[str, asyncio.Task[None]] = {}


def _client_context() -> ssl.SSLContext:
    """No verification: the caller reads the certificate the entry serves, whatever its state."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


async def served_not_after(host: str, addr: str) -> float:
    """Epoch seconds at which the certificate the entry serves for the hostname expires; raises
    OSError when no handshake completes. The caller bounds the wait."""
    target, _, port = addr.rpartition(":")
    _, writer = await asyncio.open_connection(
        target, int(port), ssl=_client_context(), server_hostname=host
    )
    try:
        der = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
    finally:
        writer.close()
    return x509.load_der_x509_certificate(der).not_valid_after_utc.timestamp()


async def _warm(host: str, addr: str) -> None:
    try:
        async with asyncio.timeout(WARM_TIMEOUT_SECONDS):
            await served_not_after(host, addr)
    except (OSError, TimeoutError) as exc:
        TLS_WARM_TOTAL.labels(result="failed").inc()
        logger.warning("tls_warm_failed", host=host, error=str(exc) or type(exc).__name__)
    else:
        TLS_WARM_TOTAL.labels(result="ok").inc()


def warm_soon(host: str, settings: Settings | None = None) -> None:
    """Start the hostname's first handshake in the background; one at a time per hostname. The
    caller never waits: a failure is counted and the first visitor's handshake tries again."""
    addr = (settings or get_settings()).tls_edge_addr
    if not addr or host in _warming:
        return
    task = asyncio.create_task(_warm(host, addr))
    _warming[host] = task
    task.add_done_callback(lambda _: _warming.pop(host, None))


def platform_hosts(settings: Settings | None = None) -> list[str]:
    """Hostnames the entry serves with certificates of their own: the API, the console and the
    admin console."""
    s = settings or get_settings()
    names = [urlsplit(s.public_base_url).hostname, urlsplit(s.web_base_url).hostname]
    names.append(s.admin_host.split(":")[0] or None)
    return sorted({n.lower() for n in names if n})


async def probe_platform_certificates(settings: Settings | None = None) -> int:
    """Refresh the expiry and handshake gauges of every platform hostname; returns how many
    handshakes failed. Without an entry address nothing is reported."""
    s = settings or get_settings()
    if not s.tls_edge_addr:
        return 0
    failed = 0
    for host in platform_hosts(s):
        try:
            async with asyncio.timeout(PROBE_TIMEOUT_SECONDS):
                not_after = await served_not_after(host, s.tls_edge_addr)
        except (OSError, TimeoutError) as exc:
            failed += 1
            CERT_PROBE_SUCCESS.labels(domain=host).set(0)
            logger.warning("cert_probe_failed", host=host, error=str(exc) or type(exc).__name__)
        else:
            CERT_PROBE_SUCCESS.labels(domain=host).set(1)
            CERT_NOT_AFTER.labels(domain=host).set(not_after)
    return failed
