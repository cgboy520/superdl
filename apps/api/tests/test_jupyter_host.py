"""Instance hostname / origin and endpoint slug resolution: entry URL / HTTPRoute hostname /
JUPYTER_ALLOW_ORIGIN share one definition, and instances and service endpoints share one suffix."""

# pyright: reportPrivateUsage=false

import base64

import pytest

from app.core.config import Settings, get_settings
from app.modules.orchestrator.access import (
    _new_jupyter_ticket,
    jupyter_host,
    jupyter_origin,
    service_endpoint_host,
)
from app.modules.orchestrator.models import Instance
from app.modules.services.service import endpoint_slug_from_host

UUID = "0e05c3daf14a4b6c8d2e9f7a1b3c5d7e"


def _settings(**overrides):
    base = {
        "_env_file": None,
        "environment": "test",
        "instance_domain_suffix": "app.superdl.cn",
        "config_encryption_key": base64.urlsafe_b64encode(b"k" * 32).decode(),
    }
    base.update(overrides)
    return Settings(**base)


class TestHostnames:
    def test_instance_and_endpoint_share_the_suffix(self):
        """Fails when one of the two leaves the suffix the TLS entry issues certificates for: its
        hostname gets no certificate and no listener."""
        s = _settings()
        assert jupyter_host(UUID, s) == f"{UUID}.app.superdl.cn"
        assert jupyter_origin(UUID, s) == f"https://{UUID}.app.superdl.cn"
        assert service_endpoint_host("svc-abc1234567", s) == "svc-abc1234567.app.superdl.cn"

    def test_entry_ticket_opens_on_the_instance_host(self, monkeypatch):
        monkeypatch.setenv("SUPERDL_INSTANCE_DOMAIN_SUFFIX", "lab.example.com")
        get_settings.cache_clear()
        try:
            url = _new_jupyter_ticket(Instance(uuid=UUID), "tok")
        finally:
            get_settings.cache_clear()
        assert url.startswith(f"https://{UUID}.lab.example.com/superdl-bootstrap?")


class TestSlugParsing:
    """The svc- label tells a service endpoint from an instance under the one suffix."""

    @pytest.fixture
    def suffix(self, monkeypatch):
        monkeypatch.setenv("SUPERDL_INSTANCE_DOMAIN_SUFFIX", "lab.example.com")
        get_settings.cache_clear()
        yield
        get_settings.cache_clear()

    def test_endpoint_host_parses(self, suffix):
        assert endpoint_slug_from_host("svc-abc1234567.lab.example.com") == "svc-abc1234567"

    def test_instance_host_is_not_an_endpoint_alias(self, suffix):
        """Fails when an instance's hostname resolves as a service: endpoint keys would be
        checked against it."""
        assert endpoint_slug_from_host(f"{UUID}.lab.example.com") is None


class TestSuffixShape:
    def test_suffix_too_long_for_a_certificate_is_refused(self):
        """<uuid>.<suffix> beyond 64 characters gets no certificate from an issuer that writes the
        hostname into the common name."""
        assert _settings(instance_domain_suffix="a" * 27 + ".com").instance_domain_suffix
        with pytest.raises(ValueError, match="instance_domain_suffix is longer"):
            _settings(instance_domain_suffix="a" * 28 + ".com")

    def test_suffix_takes_no_port(self):
        with pytest.raises(ValueError, match="instance_domain_suffix takes no port"):
            _settings(instance_domain_suffix="app.superdl.cn:8443")

    def test_cors_origin_under_the_suffix_is_refused(self):
        """Tenants serve their own pages under the suffix: listed as a CORS origin, such a page
        could call the API with a user's refresh cookie."""
        with pytest.raises(ValueError, match="cors_origins lists"):
            _settings(cors_origins=[f"https://{UUID}.app.superdl.cn"])
        with pytest.raises(ValueError, match="cors_origins lists"):
            _settings(cors_origins=["https://console.app.superdl.cn:8443"])
        ok = _settings(cors_origins=["https://console.superdl.cn", "https://myapp.superdl.cn"])
        assert len(ok.cors_origins) == 2
