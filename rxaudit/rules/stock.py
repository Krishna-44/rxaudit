"""Rules about batch, expiry and returns.

Shelf life is price. Stock arriving with four months left is worth less than
stock with twenty-four, and the difference is rarely argued at the time because
the rate column looks identical. Expiry credits are the mirror image: money
already agreed that simply has to be asked for.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Iterator

from ..models import Category, Finding, Severity, money, pct
from .base import (
    Rule,
    RuleContext,
    TermsRule,
    describe,
    months_between,
    register,
)


@register
class ExpiredOnArrivalRule(Rule):
    """Stock billed with an expiry at or before the invoice date."""

    id = "expired_on_arrival"
    title = "Stock already expired when invoiced"
    dimension = "expiry"
    requires = "invoice lines carrying expiry dates"

    def run(self, ctx: RuleContext) -> Iterator[Finding]:
        for inv, line in ctx.goods_lines():
            if line.expiry is None:
                continue
            reference = inv.received_date or inv.invoice_date
            if line.expiry > reference:
                continue

            value = line.taxable_value()
            yield ctx.finding(
                rule_id=self.id,
                title=(
                    f"{describe(line)}: expired {line.expiry.isoformat()}, "
                    f"invoiced {inv.invoice_date.isoformat()}"
                ),
                severity=Severity.HIGH,
                category=Category.RECOVERABLE,
                explanation=(
                    f"Batch {line.batch or '(none)'} of {line.description} "
                    f"expires {line.expiry.isoformat()}, on or before the "
                    f"{reference.isoformat()} it was invoiced. The stock cannot "
                    f"be sold, so the whole line value of {value} is in question."
                ),
                recommended_action=(
                    f"Reject the line and claim {value} {ctx.currency}. Quarantine "
                    f"the physical stock so it cannot be picked, and check whether "
                    f"any of it has already gone out."
                ),
                invoice=inv,
                line=line,
                amount=value,
                evidence={
                    "expiry": line.expiry.isoformat(),
                    "invoice_date": inv.invoice_date.isoformat(),
                    "reference_date": reference.isoformat(),
                    "line_value": str(value),
                },
            )


@register
class ShortExpiryRule(TermsRule):
    """Short-dated stock billed without the agreed shelf-life discount."""

    id = "short_expiry"
    title = "Short-dated stock billed at full rate"
    dimension = "expiry"
    requires = "agreed terms stating a minimum shelf life"

    def applicable(self, ctx: RuleContext) -> bool:
        return (
            super().applicable(ctx)
            and ctx.terms.min_shelf_life_months is not None
        )

    def run(self, ctx: RuleContext) -> Iterator[Finding]:
        minimum = Decimal(str(ctx.terms.min_shelf_life_months))
        discount = ctx.terms.short_expiry_discount_pct

        for inv, line in ctx.goods_lines():
            if line.expiry is None:
                continue
            reference = inv.received_date or inv.invoice_date
            if line.expiry <= reference:
                continue  # handled by expired_on_arrival
            remaining = months_between(reference, line.expiry)
            if remaining >= minimum:
                continue

            value = line.taxable_value()
            if discount is None:
                yield ctx.finding(
                    rule_id=self.id,
                    title=(
                        f"{describe(line)}: {remaining} months' shelf life "
                        f"against {minimum} agreed"
                    ),
                    severity=Severity.MEDIUM,
                    category=Category.MARGIN,
                    explanation=(
                        f"Batch {line.batch or '(none)'} expires "
                        f"{line.expiry.isoformat()}, leaving {remaining} months "
                        f"from {reference.isoformat()}. Terms require at least "
                        f"{minimum} months, and no short-expiry discount is "
                        f"recorded, so there is no agreed figure to claim — only "
                        f"the {value} of stock that may not sell through."
                    ),
                    recommended_action=(
                        "Either refuse the batch or agree a discount now and add "
                        "it to the supplier's terms, so the next short-dated "
                        "delivery has a number attached to it."
                    ),
                    invoice=inv,
                    line=line,
                    amount=value,
                    confidence="0.6",
                    evidence={
                        "expiry": line.expiry.isoformat(),
                        "months_remaining": str(remaining),
                        "months_required": str(minimum),
                        "line_value": str(value),
                    },
                )
                continue

            amount = money(value * discount / 100)
            yield ctx.finding(
                rule_id=self.id,
                title=(
                    f"{describe(line)}: {remaining} months' shelf life, "
                    f"{discount}% discount not applied"
                ),
                severity=Severity.HIGH,
                category=Category.RECOVERABLE,
                explanation=(
                    f"Batch {line.batch or '(none)'} expires "
                    f"{line.expiry.isoformat()}, leaving {remaining} months from "
                    f"{reference.isoformat()} against the {minimum} months terms "
                    f"require. Stock accepted short earns a {discount}% discount, "
                    f"which on {value} is {amount}."
                ),
                recommended_action=(
                    f"Claim {amount} {ctx.currency}, and sell this batch before "
                    f"longer-dated stock of the same product."
                ),
                invoice=inv,
                line=line,
                amount=amount,
                evidence={
                    "expiry": line.expiry.isoformat(),
                    "months_remaining": str(remaining),
                    "months_required": str(minimum),
                    "discount_pct": str(discount),
                    "line_value": str(value),
                },
            )


@register
class ExpiryReturnCreditRule(TermsRule):
    """Expiry returns credited short, or not credited at all."""

    id = "expiry_return_credit"
    title = "Expiry return not credited in full"
    dimension = "returns"
    requires = "expiry returns and terms stating a credit percentage"

    def applicable(self, ctx: RuleContext) -> bool:
        return (
            ctx.terms is not None
            and ctx.terms.expiry_return_credit_pct is not None
            and bool(ctx.returns)
        )

    def skip_reason(self, ctx: RuleContext) -> str:
        if ctx.terms is None or ctx.terms.expiry_return_credit_pct is None:
            return f"{self.id}: terms state no expiry-return credit"
        return f"{self.id}: no expiry returns supplied"

    def run(self, ctx: RuleContext) -> Iterator[Finding]:
        credit_pct = ctx.terms.expiry_return_credit_pct
        for ret in ctx.returns:
            if ret.claimed_value <= 0:
                continue
            due = money(ret.claimed_value * credit_pct / 100)
            shortfall = money(due - ret.credited_value)
            if shortfall <= 0:
                continue

            waiting = (
                f" Returned {ret.returned_on.isoformat()}, "
                f"{(ctx.today - ret.returned_on).days} days ago."
                if ret.returned_on else ""
            )
            yield ctx.finding(
                rule_id=self.id,
                title=(
                    f"{ret.description or ret.product_code or 'Return'} "
                    f"{ret.id}: {shortfall} credit outstanding"
                ),
                severity=Severity.HIGH,
                category=Category.RECOVERABLE,
                explanation=(
                    f"{ret.qty} unit(s) returned with a claimed value of "
                    f"{ret.claimed_value}. Terms credit {credit_pct}%, which is "
                    f"{due}; {ret.credited_value} has been received.{waiting}"
                ),
                recommended_action=(
                    f"Chase {shortfall} {ctx.currency}. Expiry credits usually "
                    f"have their own claim window, so check it before the next "
                    f"settlement rather than at year end."
                ),
                supplier=ret.supplier,
                product_code=ret.product_code,
                batch=ret.batch,
                amount=shortfall,
                evidence={
                    "return_id": ret.id,
                    "qty": str(ret.qty),
                    "claimed_value": str(ret.claimed_value),
                    "credit_pct": str(credit_pct),
                    "credit_due": str(due),
                    "credit_received": str(ret.credited_value),
                    "returned_on": ret.returned_on.isoformat() if ret.returned_on
                    else None,
                },
            )


@register
class TraceabilityRule(Rule):
    """Goods lines missing a batch number or expiry date.

    A data finding, but not a trivial one: without batch and expiry the stock
    cannot be recalled, cannot be returned on expiry, and cannot be checked by
    any of the rules above.
    """

    id = "traceability"
    title = "Batch or expiry missing"
    dimension = "traceability"
    requires = "goods lines"

    def run(self, ctx: RuleContext) -> Iterator[Finding]:
        for inv, line in ctx.goods_lines():
            missing = [
                label for label, value in
                (("batch number", line.batch), ("expiry date", line.expiry))
                if not value
            ]
            if not missing:
                continue

            yield ctx.finding(
                rule_id=self.id,
                title=f"{line.description}: no {' or '.join(missing)}",
                severity=Severity.MEDIUM,
                category=Category.DATA,
                explanation=(
                    f"Invoice {inv.number} bills {line.qty_billed} of "
                    f"{line.description!r} ({line.taxable_value()}) without a "
                    f"{' or '.join(missing)}. The stock cannot be traced for a "
                    f"recall or claimed on expiry, and the shelf-life checks "
                    f"could not run against this line."
                ),
                recommended_action=(
                    "Ask for a corrected invoice before the goods are put away. "
                    "Reconstructing batch numbers from a shelf afterwards is "
                    "guesswork."
                ),
                invoice=inv,
                line=line,
                amount=Decimal("0"),
                evidence={
                    "missing": missing,
                    "line_value": str(line.taxable_value()),
                },
            )
