"""Rules about tax.

Two distinct failures live here, and only one of them is a saving.

Tax charged at the wrong *rate* against the master is recoverable if
over-charged — and a liability, not a windfall, if under-charged, because the
shortfall resurfaces at assessment with interest attached.

Tax charged on the wrong *base* is the subtler one. It applies to the value
after trade and cash discount; computing it on the gross, or on a quantity that
includes free goods, inflates both the tax and the credit claimed against it.
That is an input-credit problem, which is worse than an overpayment.

No rate is asserted here. Every expected figure comes from the product master.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Iterator

from ..models import Category, Finding, LineKind, Severity, money, pct
from .base import MasterRule, Rule, RuleContext, describe, register, tolerance


@register
class GstRateRule(MasterRule):
    """Tax rate billed differs from the rate recorded for the product."""

    id = "gst_rate"
    title = "Tax rate differs from the product master"
    dimension = "tax_rate"
    requires = "a product master with tax rates"

    def run(self, ctx: RuleContext) -> Iterator[Finding]:
        for inv, line in ctx.goods_lines():
            product = ctx.product(line)
            if product is None or product.gst_pct is None:
                continue
            if line.gst_pct is None or line.gst_pct == product.gst_pct:
                continue

            expected = money(line.taxable_value() * product.gst_pct / 100)
            charged = (
                line.gst_amount
                if line.gst_amount is not None
                else money(line.taxable_value() * line.gst_pct / 100)
            )
            difference = money(charged - expected)
            over = difference > 0

            yield ctx.finding(
                rule_id=self.id,
                title=(
                    f"{describe(line)}: tax at {line.gst_pct}%, master says "
                    f"{product.gst_pct}%"
                ),
                severity=Severity.HIGH,
                category=Category.RECOVERABLE if over else Category.COMPLIANCE,
                explanation=(
                    f"Invoice {inv.number} applies {line.gst_pct}% to a taxable "
                    f"value of {line.taxable_value()}, giving {charged}. The "
                    f"master records {product.gst_pct}% for "
                    f"{product.hsn or 'this HSN'}, which gives {expected}."
                    + ("" if over else
                       " Under-collected tax is our liability rather than a "
                       "saving: it is recoverable from us at assessment, with "
                       "interest.")
                ),
                recommended_action=(
                    f"Ask for a corrected invoice and claim {abs(difference)} "
                    f"{ctx.currency}."
                    if over else
                    f"Ask for a corrected invoice before claiming input credit, "
                    f"and provision {abs(difference)} {ctx.currency}. Verify the "
                    f"master's rate against the current notification for this "
                    f"HSN before raising it."
                ),
                invoice=inv,
                line=line,
                amount=money(abs(difference)),
                confidence="0.9",
                evidence={
                    "taxable_value": str(line.taxable_value()),
                    "rate_billed_pct": str(line.gst_pct),
                    "rate_master_pct": str(product.gst_pct),
                    "tax_charged": str(charged),
                    "tax_expected": str(expected),
                    "hsn_invoice": line.hsn,
                    "hsn_master": product.hsn,
                },
            )


@register
class GstBaseRule(Rule):
    """Tax computed on something other than the post-discount taxable value."""

    id = "gst_base"
    title = "Tax computed on the wrong base"
    dimension = "tax_base"
    requires = "invoice lines stating both a tax rate and a tax amount"

    def run(self, ctx: RuleContext) -> Iterator[Finding]:
        for inv, line in ctx.goods_lines():
            if line.gst_pct is None or line.gst_amount is None \
                    or line.gst_pct <= 0:
                continue

            correct_base = line.taxable_value()
            expected = money(correct_base * line.gst_pct / 100)
            difference = money(line.gst_amount - expected)
            if abs(difference) <= tolerance(expected):
                continue

            # Work out which wrong base the supplier actually used, so the
            # finding names the mistake instead of just the discrepancy.
            implied_base = money(line.gst_amount / line.gst_pct * 100)
            candidates = {
                "gross, before any discount": line.gross(),
                "post-trade-discount, ignoring cash discount":
                    line.after_trade_discount(),
                "gross including free goods":
                    money(line.qty_total * line.rate),
            }
            diagnosis = next(
                (why for why, base in candidates.items()
                 if abs(base - implied_base) <= tolerance(base)),
                None,
            )

            over = difference > 0
            yield ctx.finding(
                rule_id=self.id,
                title=(
                    f"{describe(line)}: tax of {line.gst_amount} implies a base "
                    f"of {implied_base}, not {correct_base}"
                ),
                severity=Severity.HIGH,
                category=Category.RECOVERABLE if over else Category.COMPLIANCE,
                explanation=(
                    f"At {line.gst_pct}% the taxable value should be "
                    f"{correct_base} (after {line.trade_discount_pct}% trade and "
                    f"{line.cash_discount_pct}% cash discount), giving "
                    f"{expected}. Invoice {inv.number} charges "
                    f"{line.gst_amount}, which works back to a base of "
                    f"{implied_base}"
                    + (f" — the {diagnosis}." if diagnosis else ".")
                    + (" Input credit claimed on an inflated base is the real "
                       "exposure here, not the overpayment."
                       if over else "")
                ),
                recommended_action=(
                    "Ask for a corrected invoice before this is filed. Correcting "
                    "the tax after the credit has been claimed is considerably "
                    "more work than rejecting the invoice now."
                ),
                invoice=inv,
                line=line,
                amount=money(abs(difference)),
                evidence={
                    "taxable_value_correct": str(correct_base),
                    "implied_base": str(implied_base),
                    "likely_base_used": diagnosis,
                    "tax_charged": str(line.gst_amount),
                    "tax_expected": str(expected),
                    "rate_pct": str(line.gst_pct),
                },
            )


@register
class FreightTaxRule(Rule):
    """Freight or handling taxed at a different rate from the goods.

    A charge incidental to a supply of goods generally follows the rate of that
    supply. A freight line taxed at its own lower rate is a common and easily
    missed difference, and the credit taken on it inherits the error.
    """

    id = "freight_tax"
    title = "Freight taxed at a different rate from the goods"
    dimension = "tax_rate"
    requires = "a freight or charge line alongside goods"

    def run(self, ctx: RuleContext) -> Iterator[Finding]:
        for inv in ctx.invoices:
            charges = inv.of_kind(LineKind.FREIGHT, LineKind.OTHER_CHARGE)
            if not charges:
                continue
            principal = self._principal_rate(inv)
            if principal is None:
                continue

            for line in charges:
                if line.gst_pct is None or line.gst_pct == principal:
                    continue
                base = line.taxable_value()
                charged = (
                    line.gst_amount
                    if line.gst_amount is not None
                    else money(base * line.gst_pct / 100)
                )
                expected = money(base * principal / 100)
                difference = money(charged - expected)
                if abs(difference) <= tolerance(expected, floor="0.50"):
                    continue

                yield ctx.finding(
                    rule_id=self.id,
                    title=(
                        f"{line.description}: taxed at {line.gst_pct}% against "
                        f"{principal}% on the goods"
                    ),
                    severity=Severity.MEDIUM,
                    category=(
                        Category.RECOVERABLE if difference > 0
                        else Category.COMPLIANCE
                    ),
                    explanation=(
                        f"Invoice {inv.number} taxes {line.description!r} "
                        f"({base}) at {line.gst_pct}%, while the goods on the "
                        f"same invoice are taxed at {principal}%. A charge "
                        f"incidental to the supply generally follows the rate of "
                        f"the supply, which would give {expected} rather than "
                        f"{charged}."
                    ),
                    recommended_action=(
                        "Query the rate on the charge line. Confirm the treatment "
                        "with whoever files the return before adjusting the "
                        "credit — the composite-supply question is fact-specific."
                    ),
                    invoice=inv,
                    line=line,
                    amount=money(abs(difference)),
                    confidence="0.7",
                    evidence={
                        "charge_base": str(base),
                        "charge_rate_pct": str(line.gst_pct),
                        "goods_rate_pct": str(principal),
                        "tax_charged": str(charged),
                        "tax_expected": str(expected),
                    },
                )

    @staticmethod
    def _principal_rate(inv) -> Decimal | None:
        """The rate on the largest goods value, as the principal supply."""
        best: tuple[Decimal, Decimal] | None = None
        for line in inv.goods():
            if line.gst_pct is None:
                continue
            value = line.taxable_value()
            if best is None or value > best[0]:
                best = (value, line.gst_pct)
        return best[1] if best else None


@register
class FreeGoodsTaxRule(Rule):
    """Tax charged on free goods.

    Free units carry no consideration, so charging tax on them inflates the
    invoice and the credit together. Detected where the tax works back to a
    base that includes the free quantity.
    """

    id = "free_goods_tax"
    title = "Tax charged on free goods"
    dimension = "tax_base"
    requires = "lines with free quantities, a tax rate and a tax amount"

    def run(self, ctx: RuleContext) -> Iterator[Finding]:
        for inv, line in ctx.goods_lines():
            if line.qty_free <= 0 or line.gst_pct is None \
                    or line.gst_amount is None or line.gst_pct <= 0:
                continue

            correct = money(line.taxable_value() * line.gst_pct / 100)
            with_free = money(
                line.qty_total * line.rate
                * (Decimal("1") - line.trade_discount_pct / 100)
                * (Decimal("1") - line.cash_discount_pct / 100)
                * line.gst_pct / 100
            )
            if abs(line.gst_amount - with_free) > tolerance(with_free):
                continue
            difference = money(line.gst_amount - correct)
            if difference <= 0:
                continue

            yield ctx.finding(
                rule_id=self.id,
                title=(
                    f"{describe(line)}: tax includes the {line.qty_free} free "
                    f"unit(s)"
                ),
                severity=Severity.HIGH,
                category=Category.RECOVERABLE,
                explanation=(
                    f"The tax of {line.gst_amount} on invoice {inv.number} "
                    f"matches a base of all {line.qty_total} units, including the "
                    f"{line.qty_free} supplied free. Free units carry no "
                    f"consideration, so the correct tax on the {line.qty_billed} "
                    f"billed units is {correct} — a difference of {difference}."
                ),
                recommended_action=(
                    f"Claim {difference} {ctx.currency} and reject the invoice "
                    f"for correction. Credit claimed on free goods is the kind of "
                    f"error that is found later rather than sooner."
                ),
                invoice=inv,
                line=line,
                amount=difference,
                confidence="0.85",
                evidence={
                    "qty_billed": str(line.qty_billed),
                    "qty_free": str(line.qty_free),
                    "tax_charged": str(line.gst_amount),
                    "tax_correct": str(correct),
                    "tax_if_free_included": str(with_free),
                },
            )
