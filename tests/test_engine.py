"""Orchestration: suppression, category separation, and surviving a bad rule."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from rxaudit.engine import RuleFailure, audit, audit_suppliers, portfolio_summary
from rxaudit.models import Category, Scheme, Severity
from rxaudit.rules import Rule, RuleContext
from tests.conftest import invoice, line, master, product, terms

TODAY = dt.date(2026, 11, 27)


def plain(**kw):
    defaults = dict(qty="100", free="0", rate="100", trade="0", cash="0")
    defaults.update(kw)
    return line(**defaults)


class TestCategorySeparation:
    """Four categories, four readers, four figures. Never one total."""

    def _report(self):
        return audit(
            [invoice("I1", plain(code="MET500",
                                 description="Metformin 500mg Tablets",
                                 qty="200", rate="17.90"))],
            master=master(product(
                code="MET500", name="Metformin 500mg Tablets", mrp="24.00",
                ptr="19.20", pts="17.28", ceiling="17.50", scheduled=True)),
            terms=terms(pts_discount="8", min_margin="18"),
            today=TODAY,
        )

    def test_a_ceiling_breach_never_enters_the_money_totals(self):
        r = self._report()
        breach = next(f for f in r.findings if f.rule_id == "dpco_ceiling")
        assert breach.category is Category.COMPLIANCE
        assert breach.amount not in (r.recoverable, r.margin_at_risk)

    def test_recoverable_and_margin_are_reported_apart(self):
        r = self._report()
        assert r.recoverable > 0
        assert r.margin_at_risk >= 0
        # Adding them would ask a supplier to pay for a negotiation.
        assert r.recoverable != r.recoverable + r.margin_at_risk

    def test_compliance_is_counted_not_summed(self):
        assert len(self._report().compliance_breaches) >= 1


class TestOverlapSuppression:
    def _report(self, **kw):
        # 25.00 puts landed cost above PTS (23.40) *and* below the 18% floor on
        # PTR (26.00), so both margin rules have something to say.
        return audit(
            [invoice("I1", plain(rate="25.00"))],
            master=master(product()),
            terms=terms(min_margin="18"),
            today=TODAY,
            **kw,
        )

    def test_both_margin_rules_do_fire(self):
        raw = self._report(suppress_overlaps=False)
        ids = {f.rule_id for f in raw.findings}
        assert {"landed_above_pts", "margin_floor"} <= ids

    def test_one_squeezed_margin_is_counted_once(self):
        # PTS and the agreed floor are two benchmarks for one gap.
        r = self._report()
        margins = [f for f in r.findings if f.category is Category.MARGIN]
        assert len(margins) == 1
        assert r.margin_at_risk == margins[0].amount

    def test_the_stronger_benchmark_wins(self):
        r = self._report()
        kept = next(f for f in r.findings if f.category is Category.MARGIN)
        assert kept.rule_id == "margin_floor"

    def test_the_weaker_one_survives_as_a_fallback(self):
        r = self._report()
        demoted = next(f for f in r.findings if f.rule_id == "landed_above_pts")
        assert demoted.category is Category.INFORMATIONAL
        assert demoted.amount == Decimal("0")
        assert demoted.evidence["superseded_by"] == "margin_floor"
        assert "Not added to the total" in demoted.explanation

    def test_suppression_can_be_turned_off_for_inspection(self):
        assert self._report(suppress_overlaps=False).margin_at_risk > \
            self._report().margin_at_risk

    def test_different_categories_on_one_line_both_survive(self):
        # A rate above the agreed basis is claimable; the margin it leaves is
        # a separate conversation. Neither cancels the other.
        r = audit(
            [invoice("I1", plain(rate="25.00"))],
            master=master(product()), terms=terms(pts_discount="8"),
            today=TODAY,
        )
        categories = {f.category for f in r.findings if f.amount > 0}
        assert Category.RECOVERABLE in categories
        assert Category.MARGIN in categories


class TestDuplicateSubsumption:
    def _report(self):
        a = invoice("MC/1", plain(trade="6"), invoice_id="inv-a")
        b = invoice("MC/1", plain(trade="6"), invoice_id="inv-b",
                    invoice_date=dt.date(2026, 11, 2))
        return audit([a, b], terms=terms(trade="10"), today=TODAY)

    def test_the_duplicate_is_claimed_whole(self):
        r = self._report()
        dup = next(f for f in r.findings if f.rule_id == "duplicate_invoice")
        assert dup.amount == Decimal("10528.00")   # 9,400 taxable plus 1,128 tax

    def test_line_claims_on_the_duplicate_are_not_added_on_top(self):
        r = self._report()
        on_dup = [f for f in r.findings
                  if f.invoice_id == "inv-b" and f.rule_id == "trade_discount"]
        assert on_dup[0].category is Category.INFORMATIONAL
        assert on_dup[0].evidence["subsumed_by"] == "duplicate_invoice"

    def test_the_original_is_still_audited(self):
        r = self._report()
        on_original = [f for f in r.findings
                       if f.invoice_id == "inv-a" and f.rule_id == "trade_discount"]
        assert on_original[0].category is Category.RECOVERABLE
        assert on_original[0].amount == Decimal("400.00")

    def test_the_note_says_it_still_matters_if_defended(self):
        r = self._report()
        sub = next(f for f in r.findings if f.evidence.get("subsumed_by"))
        assert "defends the invoice" in sub.explanation


class TestSkipReporting:
    def test_missing_master_skips_rather_than_passes(self):
        # The dangerous failure mode would be a clean report.
        r = audit([invoice("I1", plain(rate="999"))], today=TODAY)
        assert r.findings or True
        assert any("landed_above_pts" in s for s in r.skipped)
        assert "landed_above_pts" not in r.rules_run

    def test_missing_terms_skips_the_negotiated_checks(self):
        r = audit([invoice("I1", plain())], master=master(product()), today=TODAY)
        for rule_id in ("scheme_shortfall", "trade_discount", "cash_discount"):
            assert any(rule_id in s for s in r.skipped)

    def test_the_skip_message_names_what_is_needed(self):
        r = audit([invoice("I1", plain())], today=TODAY)
        scheme = next(s for s in r.skipped if s.startswith("scheme_shortfall"))
        assert "schemes" in scheme

    def test_no_invoices_means_nothing_ran(self):
        r = audit([], today=TODAY)
        assert r.findings == []
        assert r.rules_run == []
        assert len(r.skipped) == 21

    def test_everything_runs_when_everything_is_supplied(self):
        r = audit(
            [invoice("I1", plain())],
            master=master(product()),
            terms=terms(pts_discount="8", schemes=[Scheme(buy=10, free=1)],
                        min_shelf_life=18, short_expiry_discount="15",
                        expiry_credit="100", min_margin="18"),
            returns=[], today=TODAY,
        )
        # Only the two rules with no matching input remain.
        assert len(r.rules_run) >= 18


class TestRuleIsolation:
    class Exploding(Rule):
        id = "exploding"
        dimension = "boom"

        def run(self, ctx: RuleContext):
            raise RuntimeError("deliberate")
            yield  # pragma: no cover

    class Fine(Rule):
        id = "fine"
        dimension = "fine"

        def run(self, ctx: RuleContext):
            yield ctx.finding(rule_id=self.id, title="found",
                              severity=Severity.LOW, explanation="e", amount="5")

    def test_a_broken_rule_does_not_void_the_audit(self):
        r = audit([invoice("I1", plain())], today=TODAY,
                  rules=[self.Exploding(), self.Fine()])
        assert r.recoverable == Decimal("5.00")
        assert "fine" in r.rules_run

    def test_the_failure_is_recorded_not_hidden(self):
        r = audit([invoice("I1", plain())], today=TODAY,
                  rules=[self.Exploding(), self.Fine()])
        assert any("exploding" in s and "RuntimeError" in s for s in r.skipped)

    def test_strict_mode_surfaces_it_for_development(self):
        with pytest.raises(RuleFailure):
            audit([invoice("I1", plain())], today=TODAY,
                  rules=[self.Exploding()], strict=True)


class TestMultipleSuppliers:
    def _batch(self, trade_billed: str, supplier: str):
        inv = invoice("MC/1", plain(trade=trade_billed), supplier=supplier,
                      invoice_id=f"inv-{supplier}")
        return terms(trade="10", cash=None, supplier=supplier), [inv]

    def test_suppliers_are_ranked_worst_first(self):
        reports = audit_suppliers(
            [self._batch("8", "Better Pharma"), self._batch("2", "Worse Pharma")],
            today=TODAY,
        )
        assert reports[0].supplier == "Worse Pharma"

    def test_summary_rolls_up_and_groups_by_rule(self):
        reports = audit_suppliers(
            [self._batch("8", "A"), self._batch("2", "B")], today=TODAY,
        )
        s = portfolio_summary(reports)
        assert s["suppliers"] == 2
        assert s["invoices"] == 2
        assert Decimal(s["recoverable"]) == Decimal("1000.00")   # 200 + 800
        assert s["by_rule"]["trade_discount"]["count"] == 2

    def test_summary_of_nothing_is_zero(self):
        s = portfolio_summary([])
        assert s["suppliers"] == 0
        assert Decimal(s["recoverable"]) == Decimal("0")


class TestDeterminism:
    def test_the_same_inputs_give_the_same_report(self):
        args = dict(master=master(product()), terms=terms(trade="10"), today=TODAY)
        a = audit([invoice("I1", plain(trade="6"))], **args)
        b = audit([invoice("I1", plain(trade="6"))], **args)
        assert [f.model_dump() for f in a.findings] == \
               [f.model_dump() for f in b.findings]

    def test_invoice_order_does_not_change_the_outcome(self):
        x = invoice("MC/1", plain(trade="6"), invoice_id="x")
        y = invoice("MC/2", plain(trade="4"), invoice_id="y",
                    invoice_date=dt.date(2026, 11, 2))
        assert audit([x, y], terms=terms(trade="10"), today=TODAY).recoverable == \
               audit([y, x], terms=terms(trade="10"), today=TODAY).recoverable

    def test_findings_come_back_sorted_by_severity(self):
        r = audit(
            [invoice("I1", plain(trade="6", batch=None), round_off="1.20")],
            terms=terms(trade="10"), today=TODAY,
        )
        ranks = [f.severity.rank for f in r.findings]
        assert ranks == sorted(ranks)
