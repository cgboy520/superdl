"""E-invoice provider registry: one `ProviderSpec` per provider names its credential settings, its
factory and its callback route. `manual` has no factory: finance issues in the tax system and
records the result. Registered services: `nuonuo` (Nuonuo, which also serves Aisino customers) and
`baiwang` (Baiwang Cloud), both queried for outcomes. Adding a provider = one entry here, its
module, and its name in the choices of the `invoice_provider` setting."""

from collections.abc import Callable
from dataclasses import dataclass

from fastapi.responses import JSONResponse, Response

from app.core.platform_config import RuntimeConfig
from app.modules.billing.invoice_providers.baiwang import BAIWANG_CFG_KEYS, BaiwangProvider
from app.modules.billing.invoice_providers.base import InvoiceProvider
from app.modules.billing.invoice_providers.nuonuo import NUONUO_CFG_KEYS, NuonuoProvider

PROVIDER_NAME_MAX = 16  # invoices.provider VARCHAR(16)
MANUAL = "manual"


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    #: RuntimeConfig keys the provider reads (its credentials and endpoints).
    config_keys: tuple[str, ...] = ()
    #: Builds the provider from the effective configuration; None for `manual`.
    factory: Callable[[RuntimeConfig], InvoiceProvider] | None = None
    #: `POST /api/v1/webhooks/invoice/{webhook_path}`; None = results are only queried.
    webhook_path: str | None = None
    #: Response body the provider expects after a callback.
    ack: Callable[[str], Response] = lambda status: JSONResponse({"status": status})

    @property
    def manual(self) -> bool:
        return self.factory is None


PROVIDERS: dict[str, ProviderSpec] = {
    spec.name: spec
    for spec in (
        ProviderSpec(name=MANUAL),
        ProviderSpec(name="nuonuo", config_keys=NUONUO_CFG_KEYS, factory=NuonuoProvider),
        ProviderSpec(name="baiwang", config_keys=BAIWANG_CFG_KEYS, factory=BaiwangProvider),
    )
}


def check_registry(providers: dict[str, ProviderSpec]) -> None:
    """Names fit the column, callback paths are unique."""
    if any(len(name) > PROVIDER_NAME_MAX for name in providers):
        raise RuntimeError("invoice provider name exceeds invoices.provider width")
    paths = [s.webhook_path for s in providers.values() if s.webhook_path]
    if len(set(paths)) != len(paths):
        raise RuntimeError("invoice provider webhook paths must be unique")


check_registry(PROVIDERS)
