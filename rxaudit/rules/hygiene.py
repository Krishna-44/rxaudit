"""Arithmetic and document integrity.

Unglamorous, and historically the largest recovered bucket in any payables
audit. These need no master and no terms, so they run on whatever arrives.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Iterator

from ..models import Category, Finding, LineKind, Severity, money
from .base import Rule, RuleContext, describe, register, tolerance


@register
class LineMathRule(Rule):
    """Stated line amount disagrees with the computed taxable value."""

    id = "line_math"
    title = "Line total does not add up"
    dimension = "arithmetic"
    requires = "invoice lines with stated amounts"

    def run(self, ctx: RuleContext) -> Iterator[Finding]:
        for inv in ctx.invoices:
            for line in inv.lines:
                if line.kind is LineKind.CREDIT or line.amount == 0:
                    continue
                expected = line.taxable_value()
                if line.amount_includes_gst and line.gst_amount is not None:
                    expected = money(expected + line.gst_amount)
                difference = money(line.amount - expected)
                if abs(difference) <= tolerance(expected):
                    continue

                over = difference > 0
                yield ctx.finding(
                    rule_id=self.id,
                    title=f"{describe(line)}: line total off by {difference}",
                    severity=Severity.HIGH,
                    category=(
                        Category.RECOVERABLE if over else Category.INFORMATIONAL
                    ),
                    explanation=(
                        f"{line.qty_billed} x {line.rate}, less "
                        f"{line.trade_discount_pct}% trade and "
                        f"{line.cash_discount_pct}% cash discount, is "
                        f"{expected}. Invoice {inv.number} states {line.amount}."
                    ),
                    recommended_action=(
                        f"Request a corrected invoice; claim {abs(difference)} "
                        f"{ctx.currency}."
                        if over else
                        "Flagged for completeness — this one is in our favour."
                    ),
                    invoice=inv,
                    line=line,
                    amount=money(abs(difference)) if over else Decimal("0"),
                    evidence={
                        "qty_billed": str(line.qty_billed),
                        "rate": str(line.rate),
                        "trade_discount_pct": str(line.trade_discount_pct),
                        "cash_discount_pct": str(line.cash_discount_pct),
                        "expected_amount": str(expected),
                        "stated_amount": str(line.amount),
                    },
                )


@register
class InvoiceTotalsRule(Rule):
    """Stated invoice totals disagree with the lines."""

    id = "invoice_totals"
    title = "Invoice totals do not match the lines"
    dimension = "arithmetic"
    requires = "invoices stating their own totals"

    def run(self, ctx: RuleContext) -> Iterator[Finding]:
        for inv in ctx.invoices:
            for label, stated, computed in (
                ("taxable value", inv.stated_taxable, inv.computed_taxable()),
                ("tax", inv.stated_gst, inv.computed_gst()),
            ):
                if stated is None:
                    continue
                difference = money(stated - computed)
                if abs(difference) <= tolerance(computed):
                    continue
                over = difference > 0
                yield ctx.finding(
                    rule_id=self.id,
                    title=(
                        f"Invoice {inv.number}: stated {label} off by "
                        f"{difference}"
                    ),
                    severity=Severity.HIGH,
                    category=(
                        Category.RECOVERABLE if over else Category.INFORMATIONAL
                    ),
                    explanation=(
                        f"The lines sum to {computed} but the invoice states "
                        f"{stated} as its {label}."
                    ),
                    recommended_action=(
                        "Withhold payment until the supplier reissues. A total "
                        "that does not match its own lines will not reconcile at "
                        "either end."
                    ),
                    invoice=inv,
                    amount=money(abs(difference)) if over else Decimal("0"),
                    evidence={
                        "component": label,
                        "stated": str(stated),
                        "computed": str(computed),
                    },
                )


@register
class RoundOffRule(Rule):
    """Round-off beyond what rounding can explain."""

    id = "round_off"
    title = "Round-off larger than rounding"
    dimension = "arithmetic"
    requires = "invoices stating a round-off"

    LIMIT = Decimal("0.50")

    def run(self, ctx: RuleContext) -> Iterator[Finding]:
        for inv in ctx.invoices:
            if inv.round_off is None:
                continue
            if abs(inv.round_off) <= self.LIMIT:
                continue
            over = inv.round_off > 0
            yield ctx.finding(
                rule_id=self.id,
                title=f"Invoice {inv.number}: round-off of {inv.round_off}",
                severity=Severity.LOW,
                category=(
                    Category.RECOVERABLE if over else Category.INFORMATIONAL
                ),
                explanation=(
                    f"Rounding to the nearest rupee cannot exceed "
                    f"{self.LIMIT} in either direction. Invoice {inv.number} "
                    f"carries {inv.round_off}, so something else is being "
                    f"absorbed into that line."
                ),
                recommended_action=(
                    "Small on one invoice; worth asking about if it recurs, since "
                    "a systematic round-off is a price increase nobody negotiated."
                ),
                invoice=inv,
                amount=money(abs(inv.round_off)) if over else Decimal("0"),
                confidence="0.7",
                evidence={
                    "round_off": str(inv.round_off),
                    "limit": str(self.LIMIT),
                },
            )


@register
class DuplicateInvoiceRule(Rule):
    """The same purchase arriving twice."""

    id = "duplicate_invoice"
    title = "Duplicate invoice"
    dimension = "duplicate"
    requires = "two or more invoices"
    claims_whole_invoice = True

    def run(self, ctx: RuleContext) -> Iterator[Finding]:
        by_number: dict[tuple[str, str], list] = defaultdict(list)
        by_shape: dict[tuple, list] = defaultdict(list)

        for inv in ctx.invoices:
            by_number[(inv.supplier.strip().lower(),
                       inv.number.strip().lower())].append(inv)
            by_shape[(
                inv.supplier.strip().lower(),
                inv.invoice_date,
                str(inv.computed_taxable()),
                tuple(sorted(
                    (l.description.strip().lower(), str(l.batch), str(l.amount))
                    for l in inv.lines
                )),
            )].append(inv)

        seen: set[tuple[str, str]] = set()

        for (_supplier, number), group in by_number.items():
            if len(group) < 2:
                continue
            for dup in group[1:]:
                seen.add(tuple(sorted((group[0].id, dup.id))))
                value = money(dup.computed_taxable() + dup.computed_gst())
                yield ctx.finding(
                    rule_id=self.id,
                    title=(
                        f"Invoice number {dup.number} received "
                        f"{len(group)} times"
                    ),
                    severity=Severity.HIGH,
                    category=Category.RECOVERABLE,
                    explanation=(
                        f"Invoice number {dup.number!r} appears {len(group)} "
                        f"times for {dup.supplier}. The repeat dated "
                        f"{dup.invoice_date.isoformat()} totals {value}."
                    ),
                    recommended_action=(
                        f"Block payment, and recover {value} {ctx.currency} if it "
                        f"has already gone out."
                    ),
                    invoice=dup,
                    amount=value,
                    evidence={
                        "invoice_number": dup.number,
                        "occurrences": [i.invoice_date.isoformat() for i in group],
                    },
                )

        for group in by_shape.values():
            if len(group) < 2:
                continue
            for dup in group[1:]:
                if tuple(sorted((group[0].id, dup.id))) in seen:
                    continue
                value = money(dup.computed_taxable() + dup.computed_gst())
                yield ctx.finding(
                    rule_id=self.id,
                    title=(
                        f"Invoice {dup.number} looks like a re-issue of "
                        f"{group[0].number}"
                    ),
                    severity=Severity.MEDIUM,
                    category=Category.RECOVERABLE,
                    explanation=(
                        f"Invoices {group[0].number} and {dup.number} share a "
                        f"date ({dup.invoice_date.isoformat()}), a value "
                        f"({value}) and identical lines and batches under "
                        f"different numbers."
                    ),
                    recommended_action=(
                        "Confirm with the supplier before paying the second. "
                        "Identical batches on the same date is the strong signal "
                        "here — a genuine repeat order rarely repeats the batch."
                    ),
                    invoice=dup,
                    amount=value,
                    confidence="0.7",
                    evidence={"matches_invoice": group[0].number},
                )
