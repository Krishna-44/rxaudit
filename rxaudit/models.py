"""Domain model for Indian pharmaceutical distribution.

The economics here are not the economics a general accounts-payable tool
models, which is why generic invoice matching misses most of the leakage.

**The price ladder.** Every pack carries a printed MRP, and below it a Price to
Retailer (PTR) and a Price to Stockist (PTS). A distributor buys at or below
PTS and sells at PTR; the gap is the entire business. A supplier billing a
rupee above PTS does not dent the margin, it inverts it — and nothing on the
invoice says so, because the invoice only shows the rate.

**Schemes are price, not generosity.** "10+1" means eleven units for the price
of ten, so free goods are a rate reduction expressed as quantity. A scheme
short by one unit on a hundred-unit order is a real price increase that appears
nowhere in the rate column. Landed cost per unit — after scheme, trade discount
and cash discount — is the only number that can be compared to PTS.

**Order of operations matters.** Cash discount applies to the post-trade-discount
value, and GST applies to the post-discount taxable value. Getting the sequence
wrong changes the tax, and the tax is the part that attracts an assessment.

**Statutory ceilings are not commercial terms.** A scheduled formulation has a
notified ceiling price. Billing above it is a compliance matter, not a
negotiation, so it is reported separately from margin findings.

Rates, ceilings and margin conventions change, and this package asserts none of
them. Every authoritative figure comes from a :class:`ProductMaster` the
distributor supplies, and the engine checks the invoice against *that*. A tool
that hardcoded a GST rate would be wrong the month it changed and confidently
wrong for years after.
"""

from __future__ import annotations

import datetime as _dt
from decimal import ROUND_HALF_UP, Decimal
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

PAISE = Decimal("0.01")
RATE = Decimal("0.0001")


def money(value: Any) -> Decimal:
    """Coerce to rupees-and-paise. Never float: this ends up on a debit note."""
    if isinstance(value, float):
        value = repr(value)
    return Decimal(str(value)).quantize(PAISE, rounding=ROUND_HALF_UP)


def rate(value: Any) -> Decimal:
    """Coerce to a unit rate, kept to four places before rounding to paise."""
    if isinstance(value, float):
        value = repr(value)
    return Decimal(str(value)).quantize(RATE, rounding=ROUND_HALF_UP)


def pct(value: Any) -> Decimal:
    if isinstance(value, float):
        value = repr(value)
    return Decimal(str(value)).quantize(RATE, rounding=ROUND_HALF_UP)


def fmt_qty(value: Any) -> str:
    """Render a quantity without trailing zeros: ``1``, ``1.5``, ``10``.

    Quantities are Decimals so the arithmetic is exact, but "short by 1.00
    unit(s)" reads like a bug report rather than a claim.
    """
    d = Decimal(str(value))
    if d == d.to_integral_value():
        return str(d.quantize(Decimal("1")))
    return str(d.quantize(Decimal("0.01")).normalize())


def units(value: Any) -> str:
    """Pluralise a unit count."""
    d = Decimal(str(value))
    return f"{fmt_qty(d)} unit" if abs(d) == 1 else f"{fmt_qty(d)} units"


def fmt_pct(value: Any) -> str:
    """Render a percentage to at most two decimals."""
    return fmt_qty(Decimal(str(value)).quantize(Decimal("0.01")))


def article(value: Any) -> str:
    """"a" or "an" for a number read aloud — 8, 11 and 18 take "an"."""
    text = fmt_qty(value)
    return "an" if text[0] == "8" or text[:2] in ("11", "18") else "a"


class Base(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


def _dec(v: Any) -> Decimal:
    if isinstance(v, float):
        v = repr(v)
    return Decimal(str(v))


# --------------------------------------------------------------------------- #
# master data
# --------------------------------------------------------------------------- #

class Product(Base):
    """The authoritative record for one pack.

    Everything the audit treats as truth lives here, supplied by the
    distributor. ``mrp``, ``ptr`` and ``pts`` are the printed ladder;
    ``gst_pct`` is the rate that applies to this HSN; ``dpco_ceiling`` is the
    notified ceiling price per unit where the formulation is scheduled.
    """

    code: str
    name: str
    pack: str = ""
    hsn: str | None = None
    mrp: Decimal | None = None
    ptr: Decimal | None = None
    pts: Decimal | None = None
    gst_pct: Decimal | None = None
    #: Notified ceiling price per unit for a scheduled formulation.
    dpco_ceiling: Decimal | None = None
    scheduled: bool = False
    #: Units in a selling pack, where the invoice bills packs and the ladder is
    #: quoted per pack. Kept explicit rather than inferred.
    units_per_pack: int = 1
    manufacturer: str | None = None

    @field_validator("mrp", "ptr", "pts", "gst_pct", "dpco_ceiling", mode="before")
    @classmethod
    def _optional_decimal(cls, v: Any) -> Any:
        return None if v is None else _dec(v)

    def ladder_is_consistent(self) -> bool:
        """PTS should sit at or below PTR, and PTR at or below MRP."""
        rungs = [r for r in (self.pts, self.ptr, self.mrp) if r is not None]
        return all(a <= b for a, b in zip(rungs, rungs[1:]))

    def retail_margin_pct(self) -> Decimal | None:
        """The retailer's margin implied by the printed ladder."""
        if self.ptr is None or self.mrp is None or self.mrp <= 0:
            return None
        return pct((self.mrp - self.ptr) / self.mrp * Decimal("100"))

    def stockist_margin_pct(self) -> Decimal | None:
        """The distributor's margin implied by the printed ladder.

        This is the ceiling on what the business can earn before any scheme or
        discount — the benchmark a landed cost is judged against.
        """
        if self.pts is None or self.ptr is None or self.ptr <= 0:
            return None
        return pct((self.ptr - self.pts) / self.ptr * Decimal("100"))


class ProductMaster(Base):
    """A lookup of products by code, with name fallback."""

    products: list[Product] = Field(default_factory=list)

    def by_code(self, code: str | None) -> Product | None:
        if not code:
            return None
        key = code.strip().lower()
        return next((p for p in self.products if p.code.strip().lower() == key), None)

    def by_name(self, name: str | None) -> Product | None:
        if not name:
            return None
        key = " ".join(name.split()).lower()
        return next(
            (p for p in self.products if " ".join(p.name.split()).lower() == key),
            None,
        )

    def lookup(self, code: str | None, name: str | None = None) -> Product | None:
        return self.by_code(code) or self.by_name(name)


# --------------------------------------------------------------------------- #
# supplier terms
# --------------------------------------------------------------------------- #

class Scheme(Base):
    """A quantity scheme, as "buy ``buy`` get ``free`` free".

    Expressed per purchased lot. A 10+1 scheme on a 100-unit order should yield
    ten free units; suppliers routinely round that down, and the rounding is
    the leakage.
    """

    buy: int
    free: int
    product_code: str | None = None
    #: Whether a partial lot earns a proportionate free quantity. Most schemes
    #: are per completed lot, so this defaults to off.
    pro_rata: bool = False
    note: str = ""

    def entitlement(self, qty_billed: Decimal) -> Decimal:
        """Free units earned by a billed quantity."""
        if self.buy <= 0 or self.free <= 0:
            return Decimal("0")
        lots = qty_billed / Decimal(self.buy)
        if not self.pro_rata:
            lots = lots.to_integral_value(rounding="ROUND_FLOOR")
        return (lots * Decimal(self.free)).quantize(Decimal("0.01"))

    def label(self) -> str:
        return f"{self.buy}+{self.free}"


class SupplierTerms(Base):
    """What the distributor negotiated with one supplier."""

    supplier: str
    #: Agreed trade discount on the rate, as a percentage.
    trade_discount_pct: Decimal | None = None
    #: Agreed cash discount, applied to the post-trade-discount value.
    cash_discount_pct: Decimal | None = None
    #: Rate basis, where agreed as a discount off the printed PTS.
    pts_discount_pct: Decimal | None = None
    schemes: list[Scheme] = Field(default_factory=list)
    #: Minimum months of shelf life acceptable at full rate.
    min_shelf_life_months: int | None = None
    #: Discount due on stock accepted with less than ``min_shelf_life_months``.
    short_expiry_discount_pct: Decimal | None = None
    #: Window, in months before expiry, during which stock may be returned.
    expiry_return_window_months: int | None = None
    #: Proportion of value credited on an expiry return.
    expiry_return_credit_pct: Decimal | None = None
    credit_days: int | None = None
    #: Floor on the distributor's margin at PTR after all discounts.
    min_margin_pct: Decimal | None = None
    source_note: str = ""

    @field_validator(
        "trade_discount_pct", "cash_discount_pct", "pts_discount_pct",
        "short_expiry_discount_pct", "expiry_return_credit_pct", "min_margin_pct",
        mode="before",
    )
    @classmethod
    def _optional_decimal(cls, v: Any) -> Any:
        return None if v is None else _dec(v)

    def scheme_for(self, product_code: str | None) -> Scheme | None:
        """The scheme that applies to a product, preferring a specific one."""
        if product_code:
            key = product_code.strip().lower()
            specific = next(
                (s for s in self.schemes
                 if s.product_code and s.product_code.strip().lower() == key),
                None,
            )
            if specific:
                return specific
        return next((s for s in self.schemes if not s.product_code), None)


# --------------------------------------------------------------------------- #
# the invoice
# --------------------------------------------------------------------------- #

class LineKind(str, Enum):
    GOODS = "goods"
    FREIGHT = "freight"
    OTHER_CHARGE = "other_charge"
    CREDIT = "credit"


class PurchaseLine(Base):
    """One line of a purchase invoice.

    ``qty_free`` is kept separate from ``qty_billed`` deliberately. Collapsing
    them into a single quantity is the mistake that hides every scheme
    shortfall, because the rate column looks unchanged either way.
    """

    id: str
    product_code: str | None = None
    description: str
    kind: LineKind = LineKind.GOODS
    batch: str | None = None
    expiry: _dt.date | None = None
    qty_billed: Decimal = Decimal("0")
    qty_free: Decimal = Decimal("0")
    #: Rate per unit as billed, before discounts.
    rate: Decimal = Decimal("0")
    #: Ladder values as printed on this invoice, which may differ from master.
    mrp: Decimal | None = None
    ptr: Decimal | None = None
    pts: Decimal | None = None
    trade_discount_pct: Decimal = Decimal("0")
    cash_discount_pct: Decimal = Decimal("0")
    gst_pct: Decimal | None = None
    gst_amount: Decimal | None = None
    hsn: str | None = None
    #: Line total as stated by the supplier, taxable value unless noted.
    amount: Decimal = Decimal("0")
    #: True where the supplier states the amount includes GST.
    amount_includes_gst: bool = False
    meta: dict[str, Any] = Field(default_factory=dict)

    @field_validator(
        "qty_billed", "qty_free", "rate", "trade_discount_pct",
        "cash_discount_pct", "amount", mode="before",
    )
    @classmethod
    def _required_decimal(cls, v: Any) -> Decimal:
        return _dec(v)

    @field_validator("mrp", "ptr", "pts", "gst_pct", "gst_amount", mode="before")
    @classmethod
    def _optional_decimal(cls, v: Any) -> Any:
        return None if v is None else _dec(v)

    @property
    def qty_total(self) -> Decimal:
        """Units actually received — what landed cost must be spread across."""
        return self.qty_billed + self.qty_free

    def gross(self) -> Decimal:
        return money(self.qty_billed * self.rate)

    def after_trade_discount(self) -> Decimal:
        return money(self.gross() * (Decimal("1") - self.trade_discount_pct / 100))

    def taxable_value(self) -> Decimal:
        """Value GST should be charged on: post trade and cash discount."""
        return money(
            self.after_trade_discount()
            * (Decimal("1") - self.cash_discount_pct / 100)
        )

    def landed_per_unit(self) -> Decimal | None:
        """Net cost of one received unit, excluding GST.

        GST is excluded because it is recoverable as input credit; including it
        would make every landed cost look worse than it is and bury the real
        findings. Free units are in the denominator, which is exactly how a
        scheme becomes a price.
        """
        total = self.qty_total
        if total <= 0:
            return None
        return rate(self.taxable_value() / total)

    def margin_at_ptr(self, ptr: Decimal | None) -> Decimal | None:
        """Margin the distributor earns selling this at PTR."""
        landed = self.landed_per_unit()
        if landed is None or ptr is None or ptr <= 0:
            return None
        return pct((ptr - landed) / ptr * Decimal("100"))


class PurchaseInvoice(Base):
    id: str
    supplier: str
    number: str
    invoice_date: _dt.date
    currency: str = "INR"
    lines: list[PurchaseLine] = Field(default_factory=list)
    #: Totals as stated by the supplier, for cross-checking.
    stated_taxable: Decimal | None = None
    stated_gst: Decimal | None = None
    stated_total: Decimal | None = None
    round_off: Decimal | None = None
    received_date: _dt.date | None = None
    paid_date: _dt.date | None = None
    source_path: str | None = None

    @field_validator("stated_taxable", "stated_gst", "stated_total", "round_off",
                     mode="before")
    @classmethod
    def _optional_decimal(cls, v: Any) -> Any:
        return None if v is None else _dec(v)

    def goods(self) -> list[PurchaseLine]:
        return [l for l in self.lines if l.kind is LineKind.GOODS]

    def of_kind(self, *kinds: LineKind) -> list[PurchaseLine]:
        return [l for l in self.lines if l.kind in kinds]

    def computed_taxable(self) -> Decimal:
        return money(sum(
            (l.taxable_value() for l in self.lines if l.kind is not LineKind.CREDIT),
            Decimal("0"),
        ))

    def computed_gst(self) -> Decimal:
        return money(sum(
            (l.gst_amount for l in self.lines if l.gst_amount is not None),
            Decimal("0"),
        ))


# --------------------------------------------------------------------------- #
# returns
# --------------------------------------------------------------------------- #

class ExpiryReturn(Base):
    """Stock sent back to the supplier as expired or near-expiry."""

    id: str
    supplier: str
    product_code: str | None = None
    description: str = ""
    batch: str | None = None
    expiry: _dt.date | None = None
    qty: Decimal = Decimal("0")
    #: Value claimed, usually at the original purchase rate.
    claimed_value: Decimal = Decimal("0")
    returned_on: _dt.date | None = None
    #: Credit actually received against this return.
    credited_value: Decimal = Decimal("0")

    @field_validator("qty", "claimed_value", "credited_value", mode="before")
    @classmethod
    def _required_decimal(cls, v: Any) -> Decimal:
        return _dec(v)


# --------------------------------------------------------------------------- #
# findings
# --------------------------------------------------------------------------- #

class Severity(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"

    @property
    def rank(self) -> int:
        return ["high", "medium", "low", "info"].index(self.value)


class Category(str, Enum):
    """What kind of problem a finding is, because they go to different people."""

    #: Money the supplier owes back.
    RECOVERABLE = "recoverable"
    #: A statutory breach. Goes to compliance, not to purchasing.
    COMPLIANCE = "compliance"
    #: Margin that will be lost on sale unless the purchase price changes.
    MARGIN = "margin"
    #: Data that needs correcting before anything else can be trusted.
    DATA = "data"
    INFORMATIONAL = "informational"


class Finding(Base):
    rule_id: str
    title: str
    severity: Severity
    category: Category = Category.RECOVERABLE
    explanation: str
    recommended_action: str = ""
    invoice_id: str | None = None
    invoice_number: str | None = None
    supplier: str | None = None
    line_ids: list[str] = Field(default_factory=list)
    product_code: str | None = None
    batch: str | None = None
    amount: Decimal = Decimal("0")
    currency: str = "INR"
    confidence: Decimal = Decimal("1.0")
    evidence: dict[str, Any] = Field(default_factory=dict)

    @field_validator("amount", "confidence", mode="before")
    @classmethod
    def _required_decimal(cls, v: Any) -> Decimal:
        return _dec(v)

    @property
    def weighted_amount(self) -> Decimal:
        return money(self.amount * self.confidence)

    def sort_key(self) -> tuple[int, Decimal]:
        return (self.severity.rank, -self.amount)


class AuditReport(Base):
    supplier: str = ""
    currency: str = "INR"
    generated_at: _dt.datetime = Field(
        default_factory=lambda: _dt.datetime.now(_dt.timezone.utc)
    )
    invoices_examined: int = 0
    lines_examined: int = 0
    products_known: int = 0
    rules_run: list[str] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list)

    def of_category(self, *categories: Category) -> list[Finding]:
        return [f for f in self.findings if f.category in categories]

    def _total(self, *categories: Category) -> Decimal:
        return money(sum(
            (f.amount for f in self.findings if f.category in categories),
            Decimal("0"),
        ))

    @property
    def recoverable(self) -> Decimal:
        """Money to claim back from the supplier."""
        return self._total(Category.RECOVERABLE)

    @property
    def margin_at_risk(self) -> Decimal:
        """Margin that will be lost on sale unless the purchase price changes.

        Reported apart from recoverable money and never added to it: one is a
        debit note, the other is a negotiation.
        """
        return self._total(Category.MARGIN)

    @property
    def weighted_recoverable(self) -> Decimal:
        return money(sum(
            (f.weighted_amount for f in self.findings
             if f.category is Category.RECOVERABLE),
            Decimal("0"),
        ))

    @property
    def compliance_breaches(self) -> list[Finding]:
        return self.of_category(Category.COMPLIANCE)

    def sorted_findings(self) -> list[Finding]:
        return sorted(self.findings, key=lambda f: f.sort_key())
