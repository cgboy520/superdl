"""The e-invoice provider protocol: what the platform sends to an electronic invoicing service and
what it reads back. Issue and red-flush are asynchronous on every such service: a call is
accepted under the platform's serial, the outcome arrives by query or callback."""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Literal, Protocol

InvoiceKind = Literal["ordinary", "special"]
FileFormat = Literal["pdf", "ofd", "xml"]
ResultStatus = Literal["processing", "issued", "failed"]
ReverseReason = Literal["title_error", "amount_error", "refund", "other"]
Action = Literal["issue", "reverse"]


@dataclass(frozen=True)
class Party:
    """Buyer or seller as printed on the invoice; empty strings for fields not given."""

    name: str
    tax_id: str = ""
    address: str = ""
    phone: str = ""
    bank: str = ""
    account: str = ""


@dataclass(frozen=True)
class InvoiceLine:
    """The single line of a platform invoice; `amount` includes tax, `tax_rate` None = no tax
    breakdown (the provider applies its default)."""

    name: str
    tax_code: str
    amount: Decimal
    tax_rate: Decimal | None
    tax_amount: Decimal | None


@dataclass(frozen=True)
class IssueRequest:
    """A blue invoice; `serial` is the platform's idempotency key at the provider."""

    serial: str
    kind: InvoiceKind
    buyer: Party
    seller: Party
    line: InvoiceLine
    email: str
    remark: str = ""
    drawer: str = ""
    payee: str = ""
    reviewer: str = ""


@dataclass(frozen=True)
class ReverseRequest:
    """A full red-flush of an issued invoice; `red_confirmation_no` is the buyer's confirmation
    when the buyer already used a special invoice."""

    serial: str
    kind: InvoiceKind
    original_number: str
    original_issued_at: datetime
    amount: Decimal
    reason: ReverseReason
    seller: Party
    buyer: Party
    red_confirmation_no: str = ""


@dataclass(frozen=True)
class ProviderFile:
    format: FileFormat
    filename: str
    content: bytes


@dataclass(frozen=True)
class ProviderResult:
    """Outcome of an issue or a red-flush, by serial; `invoice_number` is the blue or the red
    invoice number."""

    serial: str
    status: ResultStatus
    invoice_number: str | None = None
    issued_at: datetime | None = None
    files: tuple[ProviderFile, ...] = field(default=())
    error: str | None = None


class ProviderError(Exception):
    """A refused or failed call; `permanent` = retrying the same request cannot succeed."""

    def __init__(self, message: str, *, permanent: bool) -> None:
        super().__init__(message)
        self.permanent = permanent


class InvoiceProvider(Protocol):
    """An electronic invoicing service. `issue` / `reverse` return once the provider accepted the
    serial (a repeated serial must not issue twice); `query` reads the outcome of the issue or
    red-flush sent under the serial, `processing` while the provider has none yet;
    `parse_callback` verifies a pushed outcome (None = verified but irrelevant). Files are returned
    as bytes: an adapter whose provider hands out links downloads them."""

    async def issue(self, req: IssueRequest) -> None: ...

    async def reverse(self, req: ReverseRequest) -> None: ...

    async def query(self, serial: str, action: Action) -> ProviderResult: ...

    async def parse_callback(
        self, headers: dict[str, str], body: bytes
    ) -> ProviderResult | None: ...
