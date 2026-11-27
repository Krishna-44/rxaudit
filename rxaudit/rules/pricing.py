"""Rules about the price ladder and what it leaves the distributor.

The invoice shows a rate. The rate alone cannot tell you whether the purchase
was any good, because a scheme and two discounts sit between it and the number
that matters. These rules work on landed cost per received unit and compare it
to the printed ladder.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Iterator

from ..models import (
    Category,
    Finding,
    Severity,
    article,
    fmt_pct,
    fmt_qty,
    money,
    pct,
    rate,
)
from .base import MasterRule, Rule, RuleContext, TermsRule, describe, register


@register
class RateAbovePtsRule(MasterRule):
    """Landed cost at or above PTS — the margin is gone before the first sale.

    Judged on landed cost rather than the billed rate, because a scheme can
    legitimately put a headline rate above PTS while the real cost sits below
    it. Comparing the rate column would produce a finding on every schemed
    line and get the tool ignored.
    """

    id = "landed_above_pts"
    title = "Landed cost at or above PTS"
    #: Shares the margin axis with `margin_floor` on purpose. Both measure the
    #: same gap on the same line against different benchmarks — PTS and the
    #: agreed floor — so adding them would count one squeezed margin twice.
    dimension = "margin"
    requires = "a product master with PTS"

    def run(self, ctx: RuleContext) -> Iterator[Finding]:
        for inv, line in ctx.goods_lines():
            pts = ctx.pts(line)
            landed = line.landed_per_unit()
            if pts is None or landed is None or pts <= 0:
                continue
            if landed < pts:
                continue

            excess = rate(landed - pts)
            exposure = money(excess * line.qty_total)
            inverted = landed > pts

            yield ctx.finding(
                rule_id=self.id,
                title=(
                    f"{describe(line)}: landed {landed} against PTS {pts}"
                ),
                severity=Severity.HIGH if inverted else Severity.MEDIUM,
                category=Category.MARGIN,
                explanation=(
                    f"After a scheme of {fmt_qty(line.qty_free)} free on "
                    f"{fmt_qty(line.qty_billed)}, "
                    f"{fmt_pct(line.trade_discount_pct)}% trade discount and "
                    f"{fmt_pct(line.cash_discount_pct)}% cash discount, each of "
                    f"the {fmt_qty(line.qty_total)} units received costs "
                    f"{landed}. PTS "
                    f"is {pts}, so there is "
                    + ("no margin left at all — the purchase is above the price "
                       "the ladder assumes you paid."
                       if inverted else
                       "exactly nothing left: landed cost equals PTS.")
                ),
                recommended_action=(
                    f"Do not sell this batch at PTR until the rate is corrected. "
                    f"Re-negotiate to at least PTS less the agreed discount, or "
                    f"return the stock: {exposure} {ctx.currency} of margin is at "
                    f"stake on this line alone."
                ),
                invoice=inv,
                line=line,
                amount=exposure,
                evidence={
                    "billed_rate": str(line.rate),
                    "landed_per_unit": str(landed),
                    "pts": str(pts),
                    "qty_billed": str(line.qty_billed),
                    "qty_free": str(line.qty_free),
                    "trade_discount_pct": str(line.trade_discount_pct),
                    "cash_discount_pct": str(line.cash_discount_pct),
                },
            )


@register
class DpcoCeilingRule(MasterRule):
    """Billed above a notified ceiling price.

    Reported as compliance rather than as money. A ceiling breach is not a
    commercial disagreement to be netted off against a rebate somewhere else,
    and it needs to reach a different person.
    """

    id = "dpco_ceiling"
    title = "Billed above the notified ceiling price"
    dimension = "ceiling"
    requires = "a product master with ceiling prices"

    def run(self, ctx: RuleContext) -> Iterator[Finding]:
        for inv, line in ctx.goods_lines():
            product = ctx.product(line)
            if product is None or product.dpco_ceiling is None:
                continue
            ceiling = product.dpco_ceiling
            if ceiling <= 0 or line.rate <= ceiling:
                continue

            over = rate(line.rate - ceiling)
            amount = money(over * line.qty_billed)
            yield ctx.finding(
                rule_id=self.id,
                title=(
                    f"{describe(line)}: billed {line.rate} above the "
                    f"{ceiling} ceiling"
                ),
                severity=Severity.HIGH,
                category=Category.COMPLIANCE,
                explanation=(
                    f"{product.name} is recorded as a scheduled formulation with "
                    f"a notified ceiling of {ceiling} per unit. Invoice "
                    f"{inv.number} bills {line.rate}, which is {over} above it "
                    f"across {line.qty_billed} units."
                ),
                recommended_action=(
                    "Raise this with the supplier in writing and with your own "
                    "compliance contact before the stock is sold on. A ceiling "
                    "breach travels down the chain with the goods, and the "
                    "ceiling in the master should be re-checked against the "
                    "current notification before acting."
                ),
                invoice=inv,
                line=line,
                amount=amount,
                confidence="0.9",
                evidence={
                    "billed_rate": str(line.rate),
                    "ceiling": str(ceiling),
                    "excess_per_unit": str(over),
                    "qty_billed": str(line.qty_billed),
                    "product": product.name,
                },
            )


@register
class MarginFloorRule(TermsRule):
    """Margin at PTR below the floor the distributor works to."""

    id = "margin_floor"
    title = "Margin below the agreed floor"
    dimension = "margin"
    requires = "agreed terms stating a minimum margin"

    def applicable(self, ctx: RuleContext) -> bool:
        return (
            super().applicable(ctx)
            and ctx.terms is not None
            and ctx.terms.min_margin_pct is not None
        )

    def run(self, ctx: RuleContext) -> Iterator[Finding]:
        floor = ctx.terms.min_margin_pct
        for inv, line in ctx.goods_lines():
            ptr = ctx.ptr(line)
            margin = line.margin_at_ptr(ptr)
            landed = line.landed_per_unit()
            if margin is None or landed is None or ptr is None:
                continue
            if margin >= floor:
                continue

            # What the landed cost would have to be to clear the floor.
            target = rate(ptr * (Decimal("1") - floor / 100))
            shortfall = money((landed - target) * line.qty_total)
            if shortfall <= 0:
                continue

            yield ctx.finding(
                rule_id=self.id,
                title=(
                    f"{describe(line)}: {fmt_pct(margin)}% margin against "
                    f"{article(floor)} {fmt_pct(floor)}% floor"
                ),
                severity=Severity.MEDIUM,
                category=Category.MARGIN,
                explanation=(
                    f"Landed cost is {landed} per unit and PTR is {ptr}, a margin "
                    f"of {fmt_pct(margin)}%. The agreed floor is {fmt_pct(floor)}%, "
                    f"which needs a "
                    f"landed cost of {target} or better — {shortfall} "
                    f"{ctx.currency} across the {line.qty_total} units received."
                ),
                recommended_action=(
                    f"Ask for the gap as a rate reduction or a larger scheme. "
                    f"Quantified per unit it is a small number, which is why it "
                    f"survives: {rate(landed - target)} a unit, every order."
                ),
                invoice=inv,
                line=line,
                amount=shortfall,
                evidence={
                    "landed_per_unit": str(landed),
                    "ptr": str(ptr),
                    "margin_pct": str(margin),
                    "floor_pct": str(floor),
                    "landed_needed": str(target),
                },
            )


@register
class LadderMismatchRule(MasterRule):
    """Printed MRP, PTR or PTS on the invoice differs from the master.

    A data finding rather than a money one. Every other check here is computed
    against the ladder, so a disagreement about the ladder has to be settled
    before any of the figures mean anything.
    """

    id = "ladder_mismatch"
    title = "Invoice ladder disagrees with the product master"
    dimension = "ladder"
    requires = "a product master"

    def run(self, ctx: RuleContext) -> Iterator[Finding]:
        for inv, line in ctx.goods_lines():
            product = ctx.product(line)
            if product is None:
                continue

            differences: list[str] = []
            for label, invoiced, mastered in (
                ("MRP", line.mrp, product.mrp),
                ("PTR", line.ptr, product.ptr),
                ("PTS", line.pts, product.pts),
            ):
                if invoiced is not None and mastered is not None \
                        and invoiced != mastered:
                    differences.append(f"{label} {invoiced} vs {mastered}")
            if not differences:
                continue

            yield ctx.finding(
                rule_id=self.id,
                title=f"{describe(line)}: ladder differs from master",
                severity=Severity.MEDIUM,
                category=Category.DATA,
                explanation=(
                    f"Invoice {inv.number} prints {'; '.join(differences)} "
                    f"(invoice versus master). One of the two is out of date, and "
                    f"until that is settled every margin figure for this product "
                    f"is computed on a disputed basis."
                ),
                recommended_action=(
                    "Check the physical pack. The printed MRP on the carton is "
                    "the authority; update the master or query the invoice to "
                    "match it."
                ),
                invoice=inv,
                line=line,
                amount=Decimal("0"),
                evidence={
                    "differences": differences,
                    "product": product.name,
                },
            )


@register
class UnknownProductRule(MasterRule):
    """Billed a product that is not in the master.

    Not an accusation — new lines get added all the time. It is reported
    because an unknown product is silently exempt from every ladder, ceiling
    and tax check, and an audit that quietly skips lines is worse than one that
    says which.
    """

    id = "unknown_product"
    title = "Product not in the master"
    dimension = "coverage"
    requires = "a product master"

    def run(self, ctx: RuleContext) -> Iterator[Finding]:
        for inv, line in ctx.goods_lines():
            if ctx.product(line) is not None:
                continue
            yield ctx.finding(
                rule_id=self.id,
                title=f"{describe(line)}: not in the product master",
                severity=Severity.LOW,
                category=Category.DATA,
                explanation=(
                    f"Invoice {inv.number} bills {line.qty_billed} of "
                    f"{line.description!r} at {line.rate}, and the code "
                    f"{line.product_code or '(none)'} matches nothing in the "
                    f"master. No ladder, ceiling or tax check ran against this "
                    f"line."
                ),
                recommended_action=(
                    "Add the pack to the master with its printed MRP, PTR, PTS, "
                    "HSN and tax rate, then re-run — this line is currently "
                    "unaudited rather than clean."
                ),
                invoice=inv,
                line=line,
                amount=Decimal("0"),
                evidence={
                    "product_code": line.product_code,
                    "line_value": str(line.taxable_value()),
                },
            )
