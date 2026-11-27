"""Rules about schemes and discounts — price expressed as quantity.

A scheme short by one unit on a hundred-unit order never shows in the rate
column. It is a price increase that looks like a rounding decision, and because
it recurs on every order it compounds quietly for years.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Iterator

from ..models import Category, Finding, Severity, fmt_pct, fmt_qty, money, pct, rate, units
from .base import Rule, RuleContext, TermsRule, describe, register


@register
class SchemeShortfallRule(TermsRule):
    """Free goods below the agreed scheme entitlement."""

    id = "scheme_shortfall"
    title = "Scheme free goods not supplied in full"
    dimension = "scheme"
    requires = "agreed terms listing the supplier's schemes"

    def applicable(self, ctx: RuleContext) -> bool:
        return super().applicable(ctx) and bool(ctx.terms.schemes)

    def run(self, ctx: RuleContext) -> Iterator[Finding]:
        for inv, line in ctx.goods_lines():
            scheme = ctx.terms.scheme_for(line.product_code)
            if scheme is None:
                continue
            entitled = scheme.entitlement(line.qty_billed)
            if entitled <= 0 or line.qty_free >= entitled:
                continue

            missing = entitled - line.qty_free
            expected_total = line.qty_billed + entitled
            if expected_total <= 0:
                continue

            # The free units are worth what each unit should have cost: the same
            # money spread across the quantity that should have arrived.
            expected_landed = rate(line.taxable_value() / expected_total)
            amount = money(missing * expected_landed)
            actual_landed = line.landed_per_unit()

            yield ctx.finding(
                rule_id=self.id,
                title=(
                    f"{describe(line)}: {scheme.label()} scheme short by "
                    f"{units(missing)}"
                ),
                severity=Severity.HIGH,
                category=Category.RECOVERABLE,
                explanation=(
                    f"{fmt_qty(line.qty_billed)} units billed under a "
                    f"{scheme.label()} scheme earns {fmt_qty(entitled)} free; "
                    f"invoice {inv.number} supplied {fmt_qty(line.qty_free)}. The "
                    f"{units(missing)} missing raise landed "
                    f"cost from {expected_landed} to {actual_landed} each — the "
                    f"rate column is unchanged, so nothing on the invoice shows "
                    f"this."
                ),
                recommended_action=(
                    f"Claim {amount} {ctx.currency}, or the {units(missing)} in "
                    f"the next despatch. Check the supplier's other invoices for "
                    f"the same period: a scheme short once is usually a scheme "
                    f"set up wrongly, not a picking error."
                ),
                invoice=inv,
                line=line,
                amount=amount,
                evidence={
                    "scheme": scheme.label(),
                    "qty_billed": str(line.qty_billed),
                    "free_entitled": str(entitled),
                    "free_received": str(line.qty_free),
                    "free_missing": str(missing),
                    "landed_expected": str(expected_landed),
                    "landed_actual": str(actual_landed),
                },
            )


@register
class TradeDiscountRule(TermsRule):
    """Trade discount billed below the agreed percentage."""

    id = "trade_discount"
    title = "Trade discount below the agreed rate"
    dimension = "trade_discount"
    requires = "agreed terms stating a trade discount"

    def applicable(self, ctx: RuleContext) -> bool:
        return (
            super().applicable(ctx)
            and ctx.terms.trade_discount_pct is not None
        )

    def run(self, ctx: RuleContext) -> Iterator[Finding]:
        agreed = ctx.terms.trade_discount_pct
        for inv, line in ctx.goods_lines():
            if line.trade_discount_pct >= agreed:
                continue
            short_pct = agreed - line.trade_discount_pct
            amount = money(line.gross() * short_pct / 100)
            if amount <= 0:
                continue

            yield ctx.finding(
                rule_id=self.id,
                title=(
                    f"{describe(line)}: {line.trade_discount_pct}% trade discount "
                    f"against {agreed}% agreed"
                ),
                severity=Severity.HIGH,
                category=Category.RECOVERABLE,
                explanation=(
                    f"Invoice {inv.number} applies {line.trade_discount_pct}% to a "
                    f"gross of {line.gross()}. The agreed rate is {agreed}%, a "
                    f"shortfall of {short_pct} percentage points."
                ),
                recommended_action=(
                    f"Claim {amount} {ctx.currency} and have the discount "
                    f"corrected in the supplier's master, not just on this "
                    f"invoice."
                ),
                invoice=inv,
                line=line,
                amount=amount,
                evidence={
                    "gross": str(line.gross()),
                    "discount_billed_pct": str(line.trade_discount_pct),
                    "discount_agreed_pct": str(agreed),
                    "shortfall_pct": str(short_pct),
                },
            )


@register
class CashDiscountRule(TermsRule):
    """Cash discount missing, short, or computed on the wrong base.

    Cash discount applies to the post-trade-discount value. Applying it to the
    gross overstates it, which sounds like a gift until the taxable value moves
    with it and the tax follows.
    """

    id = "cash_discount"
    title = "Cash discount short or on the wrong base"
    dimension = "cash_discount"
    requires = "agreed terms stating a cash discount"

    def applicable(self, ctx: RuleContext) -> bool:
        return (
            super().applicable(ctx)
            and ctx.terms.cash_discount_pct is not None
        )

    def run(self, ctx: RuleContext) -> Iterator[Finding]:
        agreed = ctx.terms.cash_discount_pct
        for inv, line in ctx.goods_lines():
            if line.cash_discount_pct >= agreed:
                continue
            short_pct = agreed - line.cash_discount_pct
            base = line.after_trade_discount()
            amount = money(base * short_pct / 100)
            if amount <= 0:
                continue

            yield ctx.finding(
                rule_id=self.id,
                title=(
                    f"{describe(line)}: {line.cash_discount_pct}% cash discount "
                    f"against {agreed}% agreed"
                ),
                severity=Severity.MEDIUM,
                category=Category.RECOVERABLE,
                explanation=(
                    f"The agreed cash discount is {agreed}% of the "
                    f"post-trade-discount value ({base}); invoice {inv.number} "
                    f"applies {line.cash_discount_pct}%."
                ),
                recommended_action=(
                    f"Claim {amount} {ctx.currency}. If the discount is "
                    f"conditional on payment terms, confirm the invoice was paid "
                    f"within them before claiming."
                ),
                invoice=inv,
                line=line,
                amount=amount,
                evidence={
                    "base_after_trade_discount": str(base),
                    "cash_discount_billed_pct": str(line.cash_discount_pct),
                    "cash_discount_agreed_pct": str(agreed),
                },
            )


@register
class PtsBasisRule(TermsRule):
    """Rate above the agreed discount off PTS."""

    id = "pts_basis"
    title = "Rate above the agreed PTS basis"
    dimension = "unit_price"
    requires = "agreed terms stating a discount off PTS, and a master with PTS"

    def applicable(self, ctx: RuleContext) -> bool:
        return (
            super().applicable(ctx)
            and ctx.terms.pts_discount_pct is not None
            and bool(ctx.master.products)
        )

    def run(self, ctx: RuleContext) -> Iterator[Finding]:
        discount = ctx.terms.pts_discount_pct
        for inv, line in ctx.goods_lines():
            pts = ctx.pts(line)
            if pts is None or pts <= 0:
                continue
            agreed_rate = rate(pts * (Decimal("1") - discount / 100))
            if line.rate <= agreed_rate:
                continue

            over = rate(line.rate - agreed_rate)
            amount = money(over * line.qty_billed)
            yield ctx.finding(
                rule_id=self.id,
                title=(
                    f"{describe(line)}: billed {line.rate} against an agreed "
                    f"{agreed_rate}"
                ),
                severity=Severity.HIGH,
                category=Category.RECOVERABLE,
                explanation=(
                    f"Terms agree a rate of PTS less {discount}%. PTS is {pts}, "
                    f"so the rate should be {agreed_rate}; invoice {inv.number} "
                    f"bills {line.rate}, {over} more across {line.qty_billed} "
                    f"units."
                ),
                recommended_action=(
                    f"Claim {amount} {ctx.currency} and have the rate corrected "
                    f"before the next order."
                ),
                invoice=inv,
                line=line,
                amount=amount,
                evidence={
                    "pts": str(pts),
                    "agreed_discount_pct": str(discount),
                    "agreed_rate": str(agreed_rate),
                    "billed_rate": str(line.rate),
                    "excess_per_unit": str(over),
                },
            )
