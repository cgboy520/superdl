"""E-invoice providers behind one protocol (`base.InvoiceProvider`) and one registry
(`spec.PROVIDERS`); `get_provider` builds the configured one."""

from app.core.errors import conflict
from app.core.platform_config import RuntimeConfig
from app.modules.billing.invoice_providers.base import (
    Action,
    FileFormat,
    InvoiceKind,
    InvoiceLine,
    InvoiceProvider,
    IssueRequest,
    Party,
    ProviderError,
    ProviderFile,
    ProviderResult,
    ResultStatus,
    ReverseReason,
    ReverseRequest,
)
from app.modules.billing.invoice_providers.spec import MANUAL, PROVIDERS, ProviderSpec


def provider_spec(name: str) -> ProviderSpec:
    """The registered provider, 409 for a name no longer registered."""
    spec = PROVIDERS.get(name)
    if spec is None:
        raise conflict(key="billing.invoiceProviderUnknown", params={"name": name})
    return spec


def get_provider(name: str, cfg: RuntimeConfig) -> InvoiceProvider:
    """Build a provider that has an API (never `manual`)."""
    spec = provider_spec(name)
    if spec.factory is None:
        raise ValueError(f"{name} has no API")
    return spec.factory(cfg)


__all__ = [
    "MANUAL",
    "PROVIDERS",
    "Action",
    "FileFormat",
    "InvoiceKind",
    "InvoiceLine",
    "InvoiceProvider",
    "IssueRequest",
    "Party",
    "ProviderError",
    "ProviderFile",
    "ProviderResult",
    "ProviderSpec",
    "ResultStatus",
    "ReverseReason",
    "ReverseRequest",
    "get_provider",
    "provider_spec",
]
