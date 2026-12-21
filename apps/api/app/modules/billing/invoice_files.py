"""Invoice layout files (PDF / OFD / XML) kept with the invoice: uploaded by finance or returned by
the e-invoice provider; the content type is checked against the file's leading bytes."""

import base64
import binascii
import hashlib

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode, not_found
from app.modules.billing.models import InvoiceFile
from app.modules.billing.schemas import (
    INVOICE_FILE_MAX_BYTES,
    InvoiceFileContentOut,
    InvoiceFileOut,
)

CONTENT_TYPES = {"pdf": "application/pdf", "ofd": "application/ofd", "xml": "application/xml"}
_MAGIC = {"pdf": (b"%PDF-",), "ofd": (b"PK\x03\x04",), "xml": (b"<?xml", b"\xef\xbb\xbf<?xml")}


def acceptable(content: bytes, fmt: str) -> bool:
    """Within the size cap and leading with the format's signature."""
    return 0 < len(content) <= INVOICE_FILE_MAX_BYTES and content.startswith(_MAGIC[fmt])


def decode_upload(content_base64: str, fmt: str) -> bytes:
    """Base64 → bytes within the size cap, whose leading bytes match the format."""
    try:
        content = base64.b64decode(content_base64, validate=True)
    except (binascii.Error, ValueError):
        raise AppError(ErrorCode.VALIDATION_ERROR, key="billing.invoiceFileInvalid") from None
    if not content or len(content) > INVOICE_FILE_MAX_BYTES:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            key="billing.invoiceFileTooLarge",
            params={"max_kb": INVOICE_FILE_MAX_BYTES // 1024},
        )
    if not content.startswith(_MAGIC[fmt]):
        raise AppError(ErrorCode.VALIDATION_ERROR, key="billing.invoiceFileInvalid")
    return content


async def store_file(
    session: AsyncSession,
    *,
    invoice_id: int,
    role: str,
    fmt: str,
    filename: str,
    content: bytes,
    uploaded_by: int | None,
) -> None:
    """Insert or replace the file of (invoice, role, format); no commit."""
    values = {
        "filename": filename,
        "content": content,
        "size": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
        "uploaded_by": uploaded_by,
    }
    await session.execute(
        pg_insert(InvoiceFile)
        .values(invoice_id=invoice_id, role=role, format=fmt, **values)
        .on_conflict_do_update(index_elements=["invoice_id", "role", "format"], set_=values)
    )


async def files_by_invoice(
    session: AsyncSession, invoice_ids: list[int]
) -> dict[int, list[InvoiceFileOut]]:
    if not invoice_ids:
        return {}
    rows = (
        await session.execute(
            select(
                InvoiceFile.id,
                InvoiceFile.invoice_id,
                InvoiceFile.role,
                InvoiceFile.format,
                InvoiceFile.filename,
                InvoiceFile.size,
                InvoiceFile.created_at,
            )
            .where(InvoiceFile.invoice_id.in_(invoice_ids))
            .order_by(InvoiceFile.role, InvoiceFile.format)
        )
    ).all()
    out: dict[int, list[InvoiceFileOut]] = {}
    for r in rows:
        out.setdefault(r.invoice_id, []).append(
            InvoiceFileOut(
                id=r.id,
                role=r.role,
                format=r.format,
                filename=r.filename,
                size=r.size,
                created_at=r.created_at,
            )
        )
    return out


async def file_content(
    session: AsyncSession, invoice_id: int, file_id: int
) -> InvoiceFileContentOut:
    row = (
        await session.execute(
            select(InvoiceFile).where(
                InvoiceFile.id == file_id, InvoiceFile.invoice_id == invoice_id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise not_found(key="billing.invoiceFileNotFound")
    return InvoiceFileContentOut(
        filename=row.filename,
        content_type=CONTENT_TYPES[row.format],
        content_base64=base64.b64encode(row.content).decode("ascii"),
    )


async def delete_file(session: AsyncSession, invoice_id: int, file_id: int) -> None:
    result = await session.execute(
        delete(InvoiceFile).where(InvoiceFile.id == file_id, InvoiceFile.invoice_id == invoice_id)
    )
    if not result.rowcount:  # type: ignore[attr-defined]
        raise not_found(key="billing.invoiceFileNotFound")
    await session.commit()
