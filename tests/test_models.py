"""The economics: the price ladder, landed cost and scheme entitlement."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from rxaudit.models import (
    AuditReport,
    Category,
    Finding,
    LineKind,
    Scheme,
    Severity,
    article,
    fmt_pct,
    fmt_qty,
    money,
    units,
)
from tests.conftest import invoice, line, product


class TestMoney:
    def test_float_error_does_not_survive(self):
        assert money(0.1) + money(0.2) == Decimal("0.30")

    def test_rounds_half_up(self):
        assert money("2.345") == Decimal("2.35")

    def test_accepts_strings_and_ints(self):
        assert money("1250") == money(1250) == Decimal("1250.00")


class TestFormatters:
    @pytest.mark.parametrize("raw,expected", [
        ("1.00", "1"), ("1.50", "1.5"), ("10", "10"), ("0.00", "0"),
        ("220.00", "220"),
    ])
    def test_quantities_lose_trailing_zeros(self, raw, expected):
        # "short by 1.00 unit(s)" reads like a bug, not a claim.
        assert fmt_qty(raw) == expected

    def test_units_pluralise(self):
        assert units("1") == "1 unit"
        assert units("2") == "2 units"

    def test_percentages_cap_at_two_decimals(self):
        assert fmt_pct("7.7941") == "7.79"

    @pytest.mark.parametrize("raw,expected", [
        ("18", "an"), ("8", "an"), ("11", "an"), ("10", "a"), ("15", "a"),
    ])
    def test_article_agrees_with_the_spoken_number(self, raw, expected):
        assert article(raw) == expected


class TestPriceLadder:
    def test_a_consistent_ladder_passes(self):
        assert product().ladder_is_consistent()

    def test_pts_above_ptr_is_inconsistent(self):
        assert not product(pts="30.00", ptr="26.00").ladder_is_consistent()

    def test_margins_come_from_the_ladder(self):
        p = product()
        assert p.retail_margin_pct() == Decimal("20.0000")
        assert p.stockist_margin_pct() == Decimal("10.0000")

    def test_a_missing_rung_yields_no_margin_rather_than_a_guess(self):
        assert product(ptr=None).stockist_margin_pct() is None
        assert product(mrp=None).retail_margin_pct() is None


class TestScheme:
    SCHEME = Scheme(buy=10, free=1)

    @pytest.mark.parametrize("billed,expected", [
        ("100", "10"), ("105", "10"), ("109", "10"), ("110", "11"), ("9", "0"),
    ])
    def test_entitlement_counts_completed_lots(self, billed, expected):
        assert self.SCHEME.entitlement(Decimal(billed)) == Decimal(expected)

    def test_pro_rata_schemes_pay_partial_lots(self):
        pro = Scheme(buy=10, free=1, pro_rata=True)
        assert pro.entitlement(Decimal("105")) == Decimal("10.50")

    def test_a_scheme_with_no_free_goods_earns_nothing(self):
        assert Scheme(buy=10, free=0).entitlement(Decimal("100")) == Decimal("0")

    def test_label_reads_as_the_trade_writes_it(self):
        assert self.SCHEME.label() == "10+1"


class TestLandedCost:
    def test_discounts_apply_in_order(self):
        # Cash discount is on the post-trade-discount value, not the gross.
        l = line(qty="100", free="0", rate="100", trade="10", cash="2")
        assert l.gross() == Decimal("10000.00")
        assert l.after_trade_discount() == Decimal("9000.00")
        assert l.taxable_value() == Decimal("8820.00")

    def test_free_goods_lower_the_landed_cost(self):
        # This is how a scheme becomes a price.
        without = line(qty="100", free="0", rate="100", trade="0", cash="0")
        with_free = line(qty="100", free="10", rate="100", trade="0", cash="0")
        assert without.landed_per_unit() == Decimal("100.0000")
        assert with_free.landed_per_unit() == Decimal("90.9091")

    def test_landed_cost_excludes_tax(self):
        # Tax is recoverable as input credit; including it would make every
        # purchase look worse than it is.
        l = line(qty="100", free="0", rate="100", trade="0", cash="0", gst_pct="12")
        assert l.landed_per_unit() == Decimal("100.0000")

    def test_a_line_with_no_units_has_no_landed_cost(self):
        assert line(qty="0", free="0").landed_per_unit() is None

    def test_margin_at_ptr(self):
        l = line(qty="100", free="0", rate="20.80", trade="0", cash="0")
        assert l.margin_at_ptr(Decimal("26.00")) == Decimal("20.0000")

    def test_margin_needs_a_ptr(self):
        assert line().margin_at_ptr(None) is None


class TestInvoiceTotals:
    def test_taxable_sums_the_lines(self):
        inv = invoice(
            "I1",
            line("L1", qty="100", free="0", rate="100", trade="0", cash="0"),
            line("L2", qty="10", free="0", rate="50", trade="0", cash="0"),
        )
        assert inv.computed_taxable() == Decimal("10500.00")

    def test_tax_sums_separately_from_value(self):
        inv = invoice(
            "I1",
            line("L1", qty="100", free="0", rate="100", trade="0", cash="0",
                 gst_pct="12"),
        )
        assert inv.computed_gst() == Decimal("1200.00")

    def test_goods_excludes_charges(self):
        inv = invoice(
            "I1",
            line("L1"),
            line("L2", description="Freight", kind=LineKind.FREIGHT, code=None,
                 qty="1", free="0", rate="500", trade="0", cash="0", gst_pct="5",
                 batch=None, expiry=None),
        )
        assert [l.id for l in inv.goods()] == ["L1"]


class TestReportTotals:
    def _report(self):
        mk = lambda rule, cat, amount, conf="1.0": Finding(
            rule_id=rule, title="t", severity=Severity.HIGH, category=cat,
            explanation="e", amount=amount, confidence=conf,
        )
        return AuditReport(findings=[
            mk("a", Category.RECOVERABLE, "1000", "0.5"),
            mk("b", Category.MARGIN, "500"),
            mk("c", Category.COMPLIANCE, "80"),
            mk("d", Category.DATA, "0"),
            mk("e", Category.INFORMATIONAL, "999"),
        ])

    def test_recoverable_counts_only_recoverable(self):
        assert self._report().recoverable == Decimal("1000.00")

    def test_margin_is_reported_apart_and_never_added(self):
        # One is a debit note, the other is a negotiation.
        r = self._report()
        assert r.margin_at_risk == Decimal("500.00")
        assert r.recoverable != r.recoverable + r.margin_at_risk

    def test_compliance_is_counted_not_summed_into_money(self):
        r = self._report()
        assert len(r.compliance_breaches) == 1
        assert Decimal("80") not in (r.recoverable, r.margin_at_risk)

    def test_informational_contributes_to_nothing(self):
        r = self._report()
        assert Decimal("999") not in (r.recoverable, r.margin_at_risk)

    def test_weighted_applies_confidence(self):
        assert self._report().weighted_recoverable == Decimal("500.00")
