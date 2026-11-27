"""Rule framework.

A rule is a pure function from (invoices, master, terms) to findings. No rule
touches the network, so the same documents always produce the same debit note.

Every rule declares what it needs. A check that cannot run because the product
master is missing a PTS, or because the supplier's scheme was never recorded,
says so in the report's ``skipped`` list. Silence is never allowed to pass for
a clean audit — in a trade where the leakage is three percent of turnover, an
unexplained clean bill of health is the least likely outcome.
"""

from __future__ import annotations

import datetime as _dt
from abc import ABC, abstractmethod
from decimal import Decimal
from typing import Any, Iterable, Iterator

from ..models import (
    Category,
    ExpiryReturn,
    Finding,
    LineKind,
    Product,
    ProductMaster,
    PurchaseInvoice,
    PurchaseLine,
    Severity,
    SupplierTerms,
    money,
)

_REGISTRY: list[type["Rule"]] = []


def register(cls: type["Rule"]) -> type["Rule"]:
    _REGISTRY.append(cls)
    return cls


def all_rules() -> list["Rule"]:
    return [cls() for cls in _REGISTRY]


class RuleContext:
    """Everything a rule may see."""

    def __init__(
        self,
        invoices: Iterable[PurchaseInvoice],
        *,
        master: ProductMaster | None = None,
        terms: SupplierTerms | None = None,
        returns: Iterable[ExpiryReturn] | None = None,
        today: _dt.date | None = None,
        currency: str = "INR",
    ) -> None:
        self.invoices: list[PurchaseInvoice] = sorted(
            invoices, key=lambda i: (i.invoice_date, i.number)
        )
        self.master = master or ProductMaster()
        self.terms = terms
        self.returns: list[ExpiryReturn] = list(returns or [])
        self.today = today or _dt.date.today()
        self.currency = currency

    # -- lookups ---------------------------------------------------------- #

    def product(self, line: PurchaseLine) -> Product | None:
        return self.master.lookup(line.product_code, line.description)

    def pts(self, line: PurchaseLine) -> Decimal | None:
        """PTS for a line, preferring the master over the invoice's own print.

        A supplier's own stated PTS is the number being audited, so it cannot
        also be the benchmark.
        """
        product = self.product(line)
        if product and product.pts is not None:
            return product.pts
        return line.pts

    def ptr(self, line: PurchaseLine) -> Decimal | None:
        product = self.product(line)
        if product and product.ptr is not None:
            return product.ptr
        return line.ptr

    def goods_lines(self) -> Iterator[tuple[PurchaseInvoice, PurchaseLine]]:
        for inv in self.invoices:
            for line in inv.goods():
                yield inv, line

    # -- finding construction --------------------------------------------- #

    def finding(
        self,
        *,
        rule_id: str,
        title: str,
        explanation: str,
        invoice: PurchaseInvoice | None = None,
        line: PurchaseLine | None = None,
        **kw: Any,
    ) -> Finding:
        data: dict[str, Any] = {
            "rule_id": rule_id,
            "title": title,
            "explanation": explanation,
            "currency": self.currency,
        }
        if invoice is not None:
            data.update(
                invoice_id=invoice.id,
                invoice_number=invoice.number,
                supplier=invoice.supplier,
            )
        if line is not None:
            data.update(
                line_ids=[line.id],
                product_code=line.product_code,
                batch=line.batch,
            )
        data.update(kw)
        return Finding(**data)


class Rule(ABC):
    """Base class for all checks."""

    id: str = "rule"
    title: str = ""
    #: What the rule measures, so the engine can suppress competing claims on
    #: the same line along the same axis.
    dimension: str = ""
    #: Human description of the inputs the rule needs, used in skip messages.
    requires: str = ""
    #: True when a finding disputes an entire invoice rather than lines on it.
    #: Everything else found there is then inside the claim already.
    claims_whole_invoice: bool = False

    def applicable(self, ctx: RuleContext) -> bool:
        return bool(ctx.invoices)

    def skip_reason(self, ctx: RuleContext) -> str:
        if not ctx.invoices:
            return f"{self.id}: no invoices supplied"
        return f"{self.id}: needs {self.requires or 'inputs not present'}"

    @abstractmethod
    def run(self, ctx: RuleContext) -> Iterator[Finding]:
        """Yield findings. Must not raise on ordinary bad data."""


class TermsRule(Rule):
    """A rule that cannot run without the supplier's negotiated terms."""

    requires = "the supplier's agreed terms"

    def applicable(self, ctx: RuleContext) -> bool:
        return bool(ctx.invoices) and ctx.terms is not None


class MasterRule(Rule):
    """A rule that cannot run without product master data."""

    requires = "a product master"

    def applicable(self, ctx: RuleContext) -> bool:
        return bool(ctx.invoices) and bool(ctx.master.products)


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #

def months_between(earlier: _dt.date, later: _dt.date) -> Decimal:
    """Whole-ish months between two dates, to one decimal place.

    Approximate by design: shelf-life terms are negotiated in months, and
    pretending to day-level precision on a 30.44-day month would invite
    arguments the number cannot win.
    """
    days = (later - earlier).days
    return (Decimal(days) / Decimal("30.44")).quantize(Decimal("0.1"))


def describe(line: PurchaseLine) -> str:
    bits = [line.description.strip()]
    if line.batch:
        bits.append(f"batch {line.batch}")
    return " ".join(bits)


def tolerance(value: Decimal, *, floor: str = "1.00", relative: str = "0.005") -> Decimal:
    """A material tolerance: the larger of a floor and a share of the value.

    Pharmaceutical billing rounds per line and per tax component, so a few
    paise on a lakh-rupee invoice is arithmetic, not overbilling.
    """
    return max(Decimal(floor), (value.copy_abs() * Decimal(relative)))
