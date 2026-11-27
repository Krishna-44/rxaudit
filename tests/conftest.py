"""Shared fixtures. Every test fixes ``today`` and builds its own documents."""

from __future__ import annotations

import datetime as _dt
from decimal import Decimal

import pytest

from rxaudit.models import (
    ExpiryReturn,
    LineKind,
    Product,
    ProductMaster,
    PurchaseInvoice,
    PurchaseLine,
    Scheme,
    SupplierTerms,
)

TODAY = _dt.date(2026, 11, 27)
INVOICE_DATE = _dt.date(2026, 10, 29)


def product(
    code: str = "PCM650",
    *,
    name: str = "Paracetamol 650mg Tablets",
    mrp: str | None = "32.50",
    ptr: str | None = "26.00",
    pts: str | None = "23.40",
    gst: str | None = "12",
    ceiling: str | None = None,
    scheduled: bool = False,
    hsn: str | None = "3004",
) -> Product:
    return Product(
        code=code, name=name, pack="15 tab", hsn=hsn, mrp=mrp, ptr=ptr, pts=pts,
        gst_pct=gst, dpco_ceiling=ceiling, scheduled=scheduled,
    )


def master(*products: Product) -> ProductMaster:
    return ProductMaster(products=list(products) or [product()])


def terms(
    *,
    trade: str | None = "10",
    cash: str | None = "2",
    pts_discount: str | None = None,
    schemes: list[Scheme] | None = None,
    min_shelf_life: int | None = None,
    short_expiry_discount: str | None = None,
    expiry_credit: str | None = None,
    min_margin: str | None = None,
    supplier: str = "Medicorp Healthcare Pvt Ltd",
) -> SupplierTerms:
    return SupplierTerms(
        supplier=supplier,
        trade_discount_pct=trade,
        cash_discount_pct=cash,
        pts_discount_pct=pts_discount,
        schemes=schemes or [],
        min_shelf_life_months=min_shelf_life,
        short_expiry_discount_pct=short_expiry_discount,
        expiry_return_credit_pct=expiry_credit,
        min_margin_pct=min_margin,
    )


def line(
    line_id: str = "L1",
    *,
    code: str | None = "PCM650",
    description: str = "Paracetamol 650mg Tablets",
    kind: LineKind = LineKind.GOODS,
    qty: str = "100",
    free: str = "10",
    rate: str = "21.53",
    trade: str = "10",
    cash: str = "2",
    gst_pct: str | None = "12",
    gst_amount: str | None = None,
    gst_base: str | None = None,
    batch: str | None = "PCM/2601",
    expiry: _dt.date | None = _dt.date(2028, 6, 30),
    amount: str | None = None,
    mrp: str | None = None,
    ptr: str | None = None,
    pts: str | None = None,
    hsn: str | None = "3004",
) -> PurchaseLine:
    built = PurchaseLine(
        id=line_id, product_code=code, description=description, kind=kind,
        qty_billed=qty, qty_free=free, rate=rate, trade_discount_pct=trade,
        cash_discount_pct=cash, gst_pct=gst_pct, batch=batch, expiry=expiry,
        mrp=mrp, ptr=ptr, pts=pts, hsn=hsn, amount="0",
    )
    taxable = built.taxable_value()
    if gst_amount is None and gst_pct is not None:
        base = taxable if gst_base is None else Decimal(gst_base)
        gst_amount = str(
            (base * Decimal(gst_pct) / 100).quantize(Decimal("0.01"))
        )
    return built.model_copy(update={
        "amount": Decimal(amount) if amount is not None else taxable,
        "gst_amount": Decimal(gst_amount) if gst_amount is not None else None,
    })


def invoice(
    number: str = "MC/26-27/001",
    *lines: PurchaseLine,
    invoice_date: _dt.date | None = None,
    supplier: str = "Medicorp Healthcare Pvt Ltd",
    invoice_id: str | None = None,
    stated_taxable: str | None = None,
    stated_gst: str | None = None,
    round_off: str | None = None,
    received: _dt.date | None = None,
) -> PurchaseInvoice:
    return PurchaseInvoice(
        id=invoice_id or f"inv-{number.replace('/', '-')}",
        supplier=supplier,
        number=number,
        invoice_date=invoice_date or INVOICE_DATE,
        currency="INR",
        lines=list(lines) or [line()],
        stated_taxable=stated_taxable,
        stated_gst=stated_gst,
        round_off=round_off,
        received_date=received,
    )


def expiry_return(
    return_id: str = "RET-1",
    *,
    claimed: str = "450.00",
    credited: str = "0",
    qty: str = "30",
    supplier: str = "Medicorp Healthcare Pvt Ltd",
) -> ExpiryReturn:
    return ExpiryReturn(
        id=return_id, supplier=supplier, product_code="MET500",
        description="Metformin 500mg Tablets", batch="MET/2401",
        qty=qty, claimed_value=claimed, credited_value=credited,
        returned_on=_dt.date(2026, 8, 20),
    )


@pytest.fixture
def today() -> _dt.date:
    return TODAY
