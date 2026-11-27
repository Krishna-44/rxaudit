"""Each rule, in isolation.

Two assertions per rule: it finds the money when the invoice breaches the term,
and it stays silent when it does not. The second matters more. A check that
fires on a correct invoice gets switched off within a week, and in this trade
the correct invoices are the majority.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from rxaudit.engine import audit
from rxaudit.models import Category, LineKind, Scheme, Severity
from tests.conftest import (
    expiry_return,
    invoice,
    line,
    master,
    product,
    terms,
)

TODAY = dt.date(2026, 11, 27)
INVOICE_DATE = dt.date(2026, 10, 29)


def run(*invoices, **kw):
    kw.setdefault("today", TODAY)
    return audit(list(invoices) or [invoice()], **kw)


def of(report, rule_id):
    return [f for f in report.findings if f.rule_id == rule_id]


def total(report, rule_id) -> Decimal:
    return sum((f.amount for f in of(report, rule_id)), Decimal("0"))


#: A plain line: 100 units at 100, no discounts, no scheme. Taxable 10,000.
def plain(**kw):
    defaults = dict(qty="100", free="0", rate="100", trade="0", cash="0")
    defaults.update(kw)
    return line(**defaults)


# --------------------------------------------------------------------------- #
# the price ladder
# --------------------------------------------------------------------------- #

class TestLandedAbovePts:
    def test_landed_cost_above_pts_is_flagged_as_margin(self):
        r = run(invoice("I1", plain(rate="25.00")), master=master(product()))
        f = of(r, "landed_above_pts")[0]
        assert f.category is Category.MARGIN
        assert f.amount == Decimal("160.00")   # (25.00 - 23.40) x 100
        assert f.severity is Severity.HIGH

    def test_a_rate_above_pts_that_a_scheme_rescues_is_silent(self):
        # The point of judging landed cost rather than the rate column: a
        # headline rate above PTS can still be a good purchase.
        r = run(
            invoice("I1", plain(qty="100", free="20", rate="25.00")),
            master=master(product()),
        )
        assert of(r, "landed_above_pts") == []

    def test_a_normal_purchase_is_silent(self):
        r = run(invoice("I1", plain(rate="21.53")), master=master(product()))
        assert of(r, "landed_above_pts") == []

    def test_landed_exactly_at_pts_is_still_flagged(self):
        r = run(invoice("I1", plain(rate="23.40")), master=master(product()))
        assert of(r, "landed_above_pts")[0].severity is Severity.MEDIUM

    def test_a_product_without_pts_cannot_be_judged(self):
        r = run(invoice("I1", plain(rate="999")), master=master(product(pts=None)))
        assert of(r, "landed_above_pts") == []


class TestDpcoCeiling:
    CEILING = master(product(code="MET500", name="Metformin 500mg Tablets",
                             mrp="24.00", ptr="19.20", pts="17.28",
                             ceiling="17.50", scheduled=True))

    def _line(self, rate: str):
        return plain(code="MET500", description="Metformin 500mg Tablets",
                     qty="200", rate=rate)

    def test_a_breach_is_compliance_not_a_claim(self):
        # Not netted off against a rebate; it reaches a different person.
        r = run(invoice("I1", self._line("17.90")), master=self.CEILING)
        f = of(r, "dpco_ceiling")[0]
        assert f.category is Category.COMPLIANCE
        assert f.amount == Decimal("80.00")    # 0.40 x 200
        assert f.severity is Severity.HIGH

    def test_at_the_ceiling_is_silent(self):
        r = run(invoice("I1", self._line("17.50")), master=self.CEILING)
        assert of(r, "dpco_ceiling") == []

    def test_an_unscheduled_product_has_no_ceiling_to_breach(self):
        r = run(invoice("I1", plain(rate="999")), master=master(product()))
        assert of(r, "dpco_ceiling") == []

    def test_the_finding_asks_for_the_notification_to_be_re_checked(self):
        # A ceiling in a master can be out of date, and acting on a stale one
        # would be its own kind of error.
        r = run(invoice("I1", self._line("17.90")), master=self.CEILING)
        assert "notification" in of(r, "dpco_ceiling")[0].recommended_action


class TestMarginFloor:
    def test_a_squeezed_margin_is_quantified_against_the_floor(self):
        r = run(
            invoice("I1", plain(rate="23.00")),
            master=master(product()), terms=terms(min_margin="18"),
        )
        f = of(r, "margin_floor")[0]
        assert f.category is Category.MARGIN
        # Needs landed 21.32 to clear 18% of PTR 26.00; billed 23.00.
        assert f.amount == Decimal("168.00")

    def test_a_healthy_margin_is_silent(self):
        r = run(
            invoice("I1", plain(rate="18.00")),
            master=master(product()), terms=terms(min_margin="18"),
        )
        assert of(r, "margin_floor") == []

    def test_without_a_stated_floor_the_check_is_skipped_not_passed(self):
        r = run(
            invoice("I1", plain(rate="25.00")),
            master=master(product()), terms=terms(min_margin=None),
        )
        assert of(r, "margin_floor") == []
        assert any("margin_floor" in s for s in r.skipped)


class TestLadderAndCoverage:
    def test_a_printed_ladder_that_disagrees_with_the_master_is_data(self):
        r = run(
            invoice("I1", plain(mrp="35.00")),
            master=master(product()),
        )
        f = of(r, "ladder_mismatch")[0]
        assert f.category is Category.DATA
        assert f.amount == Decimal("0")
        assert "MRP 35.00 vs 32.50" in str(f.evidence["differences"])

    def test_a_matching_ladder_is_silent(self):
        r = run(invoice("I1", plain(mrp="32.50", ptr="26.00", pts="23.40")),
                master=master(product()))
        assert of(r, "ladder_mismatch") == []

    def test_an_unknown_product_is_reported_as_unaudited(self):
        # Silently skipping the line would be worse than saying so.
        r = run(
            invoice("I1", plain(code="XYZ99", description="Mystery Syrup")),
            master=master(product()),
        )
        f = of(r, "unknown_product")[0]
        assert f.category is Category.DATA
        assert "unaudited rather than clean" in f.recommended_action

    def test_a_known_product_is_silent(self):
        r = run(invoice("I1", plain()), master=master(product()))
        assert of(r, "unknown_product") == []


# --------------------------------------------------------------------------- #
# schemes and discounts
# --------------------------------------------------------------------------- #

class TestSchemeShortfall:
    TERMS = terms(schemes=[Scheme(buy=10, free=1)])

    def test_a_short_scheme_is_valued_at_what_a_unit_should_have_cost(self):
        r = run(invoice("I1", plain(qty="100", free="9")), terms=self.TERMS)
        f = of(r, "scheme_shortfall")[0]
        # 10,000 should have bought 110 units, so each is worth 90.9091.
        assert f.amount == Decimal("90.91")
        assert f.category is Category.RECOVERABLE

    def test_a_scheme_honoured_in_full_is_silent(self):
        r = run(invoice("I1", plain(qty="100", free="10")), terms=self.TERMS)
        assert of(r, "scheme_shortfall") == []

    def test_extra_free_goods_are_not_a_finding(self):
        r = run(invoice("I1", plain(qty="100", free="12")), terms=self.TERMS)
        assert of(r, "scheme_shortfall") == []

    def test_a_quantity_below_one_lot_earns_nothing(self):
        r = run(invoice("I1", plain(qty="9", free="0")), terms=self.TERMS)
        assert of(r, "scheme_shortfall") == []

    def test_a_product_specific_scheme_overrides_the_general_one(self):
        specific = terms(schemes=[
            Scheme(buy=10, free=1),
            Scheme(buy=5, free=1, product_code="PCM650"),
        ])
        r = run(invoice("I1", plain(qty="50", free="9")), terms=specific)
        f = of(r, "scheme_shortfall")[0]
        assert "5+1" in f.title           # not the 10+1 default
        assert f.evidence["free_entitled"] == "10.00"

    def test_the_finding_says_the_rate_column_hides_it(self):
        r = run(invoice("I1", plain(qty="100", free="9")), terms=self.TERMS)
        assert "rate column is unchanged" in of(r, "scheme_shortfall")[0].explanation

    def test_without_recorded_schemes_the_check_is_skipped(self):
        r = run(invoice("I1", plain(qty="100", free="0")), terms=terms(schemes=[]))
        assert of(r, "scheme_shortfall") == []
        assert any("scheme_shortfall" in s for s in r.skipped)


class TestTradeDiscount:
    def test_a_short_discount_is_claimed_on_the_gross(self):
        r = run(invoice("I1", plain(trade="6")), terms=terms(trade="10"))
        assert total(r, "trade_discount") == Decimal("400.00")   # 4% of 10,000

    def test_the_agreed_discount_is_silent(self):
        r = run(invoice("I1", plain(trade="10")), terms=terms(trade="10"))
        assert of(r, "trade_discount") == []

    def test_a_better_discount_than_agreed_is_silent(self):
        r = run(invoice("I1", plain(trade="12")), terms=terms(trade="10"))
        assert of(r, "trade_discount") == []

    def test_the_action_asks_for_the_supplier_master_to_be_fixed(self):
        # A discount wrong once is usually a discount set up wrongly.
        r = run(invoice("I1", plain(trade="6")), terms=terms(trade="10"))
        assert "supplier's master" in of(r, "trade_discount")[0].recommended_action


class TestCashDiscount:
    def test_it_is_claimed_on_the_post_trade_discount_value(self):
        # 2% of 9,000, not of the 10,000 gross.
        r = run(invoice("I1", plain(trade="10", cash="0")),
                terms=terms(trade="10", cash="2"))
        assert total(r, "cash_discount") == Decimal("180.00")

    def test_the_agreed_discount_is_silent(self):
        r = run(invoice("I1", plain(trade="10", cash="2")),
                terms=terms(trade="10", cash="2"))
        assert of(r, "cash_discount") == []

    def test_the_action_notes_it_may_be_conditional_on_payment(self):
        r = run(invoice("I1", plain(cash="0")), terms=terms(cash="2"))
        assert "paid within" in of(r, "cash_discount")[0].recommended_action


class TestPtsBasis:
    TERMS = terms(pts_discount="8")

    def test_a_rate_above_the_agreed_basis_is_claimable(self):
        r = run(invoice("I1", plain(rate="25.00")),
                master=master(product()), terms=self.TERMS)
        f = of(r, "pts_basis")[0]
        # PTS 23.40 less 8% is 21.5280; billed 25.00.
        assert f.amount == Decimal("347.20")
        assert f.category is Category.RECOVERABLE

    def test_the_agreed_rate_is_silent(self):
        r = run(invoice("I1", plain(rate="21.5280")),
                master=master(product()), terms=self.TERMS)
        assert of(r, "pts_basis") == []

    def test_without_a_master_there_is_no_pts_to_work_from(self):
        r = run(invoice("I1", plain(rate="25.00")), terms=self.TERMS)
        assert of(r, "pts_basis") == []
        assert any("pts_basis" in s for s in r.skipped)


# --------------------------------------------------------------------------- #
# batch, expiry and returns
# --------------------------------------------------------------------------- #

class TestExpiredOnArrival:
    def test_stock_expiring_before_invoicing_is_claimed_in_full(self):
        r = run(invoice("I1", plain(expiry=dt.date(2026, 9, 30))))
        f = of(r, "expired_on_arrival")[0]
        assert f.amount == Decimal("10000.00")
        assert f.severity is Severity.HIGH

    def test_the_received_date_takes_precedence_when_known(self):
        r = run(invoice("I1", plain(expiry=dt.date(2026, 11, 1)),
                        received=dt.date(2026, 11, 20)))
        assert of(r, "expired_on_arrival")
        assert "quarantine" in of(r, "expired_on_arrival")[0] \
            .recommended_action.lower()

    def test_live_stock_is_silent(self):
        r = run(invoice("I1", plain(expiry=dt.date(2028, 6, 30))))
        assert of(r, "expired_on_arrival") == []

    def test_a_line_with_no_expiry_cannot_be_judged(self):
        r = run(invoice("I1", plain(expiry=None)))
        assert of(r, "expired_on_arrival") == []


class TestShortExpiry:
    TERMS = terms(min_shelf_life=18, short_expiry_discount="15")

    def test_short_dated_stock_earns_the_agreed_discount(self):
        r = run(invoice("I1", plain(expiry=dt.date(2027, 2, 28))),
                terms=self.TERMS)
        f = of(r, "short_expiry")[0]
        assert f.amount == Decimal("1500.00")     # 15% of 10,000
        assert f.category is Category.RECOVERABLE

    def test_sufficient_shelf_life_is_silent(self):
        r = run(invoice("I1", plain(expiry=dt.date(2029, 6, 30))),
                terms=self.TERMS)
        assert of(r, "short_expiry") == []

    def test_without_an_agreed_discount_it_is_margin_not_a_claim(self):
        # There is no agreed figure to put on a debit note.
        r = run(invoice("I1", plain(expiry=dt.date(2027, 2, 28))),
                terms=terms(min_shelf_life=18, short_expiry_discount=None))
        f = of(r, "short_expiry")[0]
        assert f.category is Category.MARGIN
        assert f.confidence == Decimal("0.6")

    def test_already_expired_stock_is_left_to_the_other_rule(self):
        r = run(invoice("I1", plain(expiry=dt.date(2026, 9, 30))),
                terms=self.TERMS)
        assert of(r, "short_expiry") == []
        assert of(r, "expired_on_arrival")


class TestExpiryReturnCredit:
    TERMS = terms(expiry_credit="100")

    def test_an_uncredited_return_is_claimed(self):
        r = run(invoice("I1", plain()), terms=self.TERMS,
                returns=[expiry_return(claimed="450.00", credited="0")])
        assert total(r, "expiry_return_credit") == Decimal("450.00")

    def test_a_part_credit_leaves_the_balance(self):
        r = run(invoice("I1", plain()), terms=self.TERMS,
                returns=[expiry_return(claimed="450.00", credited="200.00")])
        assert total(r, "expiry_return_credit") == Decimal("250.00")

    def test_a_settled_return_is_silent(self):
        r = run(invoice("I1", plain()), terms=self.TERMS,
                returns=[expiry_return(claimed="450.00", credited="450.00")])
        assert of(r, "expiry_return_credit") == []

    def test_a_partial_credit_term_is_honoured(self):
        r = run(invoice("I1", plain()), terms=terms(expiry_credit="80"),
                returns=[expiry_return(claimed="500.00", credited="0")])
        assert total(r, "expiry_return_credit") == Decimal("400.00")

    def test_the_finding_mentions_the_claim_window(self):
        r = run(invoice("I1", plain()), terms=self.TERMS,
                returns=[expiry_return()])
        assert "claim window" in of(r, "expiry_return_credit")[0] \
            .recommended_action

    def test_with_no_returns_the_check_is_skipped(self):
        r = run(invoice("I1", plain()), terms=self.TERMS)
        assert any("expiry_return_credit" in s for s in r.skipped)


class TestTraceability:
    def test_a_missing_batch_is_flagged(self):
        r = run(invoice("I1", plain(batch=None)))
        f = of(r, "traceability")[0]
        assert f.category is Category.DATA
        assert "batch number" in f.title

    def test_a_missing_expiry_is_flagged(self):
        r = run(invoice("I1", plain(expiry=None)))
        assert "expiry date" in of(r, "traceability")[0].title

    def test_both_missing_are_named_together(self):
        r = run(invoice("I1", plain(batch=None, expiry=None)))
        assert len(of(r, "traceability")) == 1
        assert "batch number or expiry date" in of(r, "traceability")[0].title

    def test_a_complete_line_is_silent(self):
        r = run(invoice("I1", plain()))
        assert of(r, "traceability") == []


# --------------------------------------------------------------------------- #
# tax
# --------------------------------------------------------------------------- #

class TestGstRate:
    def test_over_charged_tax_is_recoverable(self):
        r = run(invoice("I1", plain(gst_pct="18")), master=master(product()))
        f = of(r, "gst_rate")[0]
        assert f.category is Category.RECOVERABLE
        assert f.amount == Decimal("600.00")     # 18% - 12% of 10,000

    def test_under_charged_tax_is_our_liability_not_a_saving(self):
        r = run(invoice("I1", plain(gst_pct="5")), master=master(product()))
        f = of(r, "gst_rate")[0]
        assert f.category is Category.COMPLIANCE
        assert "with interest" in f.explanation

    def test_the_correct_rate_is_silent(self):
        r = run(invoice("I1", plain(gst_pct="12")), master=master(product()))
        assert of(r, "gst_rate") == []

    def test_a_product_with_no_recorded_rate_cannot_be_judged(self):
        r = run(invoice("I1", plain(gst_pct="18")),
                master=master(product(gst=None)))
        assert of(r, "gst_rate") == []

    def test_the_finding_asks_for_the_notification_to_be_verified(self):
        # The master's rate can be stale; the tool asserts nothing statutory.
        r = run(invoice("I1", plain(gst_pct="5")), master=master(product()))
        assert "notification" in of(r, "gst_rate")[0].recommended_action


class TestGstBase:
    def test_tax_on_the_gross_is_caught_and_diagnosed(self):
        r = run(invoice("I1", plain(trade="10", cash="2", gst_base="10000")))
        f = of(r, "gst_base")[0]
        assert f.amount == Decimal("141.60")     # 12% of (10,000 - 8,820)
        assert f.evidence["likely_base_used"] == "gross, before any discount"

    def test_tax_ignoring_the_cash_discount_is_diagnosed(self):
        r = run(invoice("I1", plain(trade="10", cash="2", gst_base="9000")))
        f = of(r, "gst_base")[0]
        assert "ignoring cash discount" in f.evidence["likely_base_used"]

    def test_the_correct_base_is_silent(self):
        r = run(invoice("I1", plain(trade="10", cash="2")))
        assert of(r, "gst_base") == []

    def test_rounding_is_not_a_finding(self):
        r = run(invoice("I1", plain(trade="10", cash="2", gst_amount="1058.60")))
        assert of(r, "gst_base") == []

    def test_the_real_exposure_named_is_the_input_credit(self):
        r = run(invoice("I1", plain(trade="10", cash="2", gst_base="10000")))
        assert "Input credit" in of(r, "gst_base")[0].explanation


class TestFreeGoodsTax:
    def test_tax_on_free_units_is_claimed(self):
        r = run(invoice("I1", plain(qty="100", free="10", gst_base="11000")))
        f = of(r, "free_goods_tax")[0]
        assert f.amount == Decimal("120.00")     # 12% of 10 free units at 100
        assert f.category is Category.RECOVERABLE

    def test_tax_on_the_billed_quantity_only_is_silent(self):
        r = run(invoice("I1", plain(qty="100", free="10")))
        assert of(r, "free_goods_tax") == []

    def test_a_line_with_no_free_goods_cannot_trigger_it(self):
        r = run(invoice("I1", plain(qty="100", free="0", gst_base="11000")))
        assert of(r, "free_goods_tax") == []


class TestFreightTax:
    def _invoice(self, freight_rate: str):
        return invoice(
            "I1",
            plain(gst_pct="12"),
            line("L2", description="Freight", kind=LineKind.FREIGHT, code=None,
                 qty="1", free="0", rate="500", trade="0", cash="0",
                 gst_pct=freight_rate, batch=None, expiry=None, hsn=None),
        )

    def test_a_charge_taxed_below_the_goods_is_flagged(self):
        r = run(self._invoice("5"))
        f = of(r, "freight_tax")[0]
        assert f.amount == Decimal("35.00")      # 12% - 5% of 500
        assert f.category is Category.COMPLIANCE

    def test_a_charge_matching_the_goods_is_silent(self):
        assert of(run(self._invoice("12")), "freight_tax") == []

    def test_the_finding_defers_on_the_composite_supply_question(self):
        # Fact-specific; the tool flags it rather than ruling on it.
        r = run(self._invoice("5"))
        assert "fact-specific" in of(r, "freight_tax")[0].recommended_action

    def test_without_goods_there_is_no_principal_rate_to_compare(self):
        only_freight = invoice("I1", line(
            "L1", description="Freight", kind=LineKind.FREIGHT, code=None,
            qty="1", free="0", rate="500", trade="0", cash="0", gst_pct="5",
            batch=None, expiry=None, hsn=None))
        assert of(run(only_freight), "freight_tax") == []


# --------------------------------------------------------------------------- #
# hygiene
# --------------------------------------------------------------------------- #

class TestLineMath:
    def test_an_overstated_line_is_claimed(self):
        r = run(invoice("I1", plain(amount="10500.00")))
        assert total(r, "line_math") == Decimal("500.00")

    def test_an_understated_line_is_reported_but_not_claimed(self):
        r = run(invoice("I1", plain(amount="9500.00")))
        f = of(r, "line_math")[0]
        assert f.category is Category.INFORMATIONAL
        assert f.amount == Decimal("0")

    def test_correct_arithmetic_is_silent(self):
        assert of(run(invoice("I1", plain())), "line_math") == []

    def test_rounding_is_tolerated(self):
        assert of(run(invoice("I1", plain(amount="10000.40"))), "line_math") == []


class TestInvoiceTotals:
    def test_an_overstated_taxable_total_is_claimed(self):
        r = run(invoice("I1", plain(), stated_taxable="11000.00"))
        assert total(r, "invoice_totals") == Decimal("1000.00")

    def test_an_overstated_tax_total_is_claimed(self):
        r = run(invoice("I1", plain(), stated_gst="1500.00"))
        assert total(r, "invoice_totals") == Decimal("300.00")

    def test_matching_totals_are_silent(self):
        r = run(invoice("I1", plain(), stated_taxable="10000.00",
                        stated_gst="1200.00"))
        assert of(r, "invoice_totals") == []

    def test_an_invoice_stating_no_totals_is_not_judged(self):
        assert of(run(invoice("I1", plain())), "invoice_totals") == []


class TestRoundOff:
    def test_round_off_beyond_rounding_is_flagged(self):
        r = run(invoice("I1", plain(), round_off="1.20"))
        assert total(r, "round_off") == Decimal("1.20")

    def test_genuine_rounding_is_silent(self):
        assert of(run(invoice("I1", plain(), round_off="0.40")), "round_off") == []

    def test_a_negative_round_off_is_not_claimed(self):
        r = run(invoice("I1", plain(), round_off="-1.20"))
        assert of(r, "round_off")[0].category is Category.INFORMATIONAL

    def test_the_action_notes_a_recurring_round_off_is_a_price_rise(self):
        r = run(invoice("I1", plain(), round_off="1.20"))
        assert "price increase" in of(r, "round_off")[0].recommended_action


class TestDuplicateInvoice:
    def _pair(self, n1: str, n2: str, date2=dt.date(2026, 11, 2)):
        a = invoice(n1, plain(), invoice_id="inv-a")
        b = invoice(n2, plain(), invoice_id="inv-b", invoice_date=date2)
        return a, b

    def test_a_reused_number_is_claimed_in_full(self):
        r = run(*self._pair("MC/1", "MC/1"))
        f = of(r, "duplicate_invoice")[0]
        assert f.amount == Decimal("11200.00")   # taxable plus tax
        assert f.severity is Severity.HIGH

    def test_the_suppliers_own_casing_is_quoted_back(self):
        r = run(*self._pair("MC/26-27/001", "MC/26-27/001"))
        assert "MC/26-27/001" in of(r, "duplicate_invoice")[0].title

    def test_distinct_invoices_are_silent(self):
        r = run(*self._pair("MC/1", "MC/2"))
        assert of(r, "duplicate_invoice") == []

    def test_an_identical_invoice_under_a_new_number_is_probable_only(self):
        r = run(*self._pair("MC/1", "MC/2", date2=INVOICE_DATE))
        f = of(r, "duplicate_invoice")[0]
        assert f.confidence == Decimal("0.7")
        assert f.severity is Severity.MEDIUM

    def test_the_batch_is_named_as_the_real_signal(self):
        r = run(*self._pair("MC/1", "MC/2", date2=INVOICE_DATE))
        assert "repeats the batch" in of(r, "duplicate_invoice")[0] \
            .recommended_action


class TestEveryRuleIsExercised:
    """Guard against a rule arriving with no test to hold it honest."""

    def test_all_registered_rules_appear_in_this_module(self):
        import re
        from pathlib import Path

        from rxaudit.rules import all_rules

        quoted = set(re.findall(r'"([a-z_]+)"', Path(__file__).read_text()))
        missing = [r.id for r in all_rules() if r.id not in quoted]
        assert not missing, f"rules with no assertions here: {missing}"
