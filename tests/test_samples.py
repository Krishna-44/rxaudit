"""The bundled sample, pinned.

These are the figures quoted in the README. A rule change that moves them fails
here, so the README is updated with the change rather than drifting out of date.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path

import pytest

from rxaudit.engine import audit
from rxaudit.loader import (
    load_invoices,
    load_master,
    load_returns,
    load_terms,
)
from rxaudit.models import Category

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "samples"
AS_AT = dt.date(2026, 11, 27)

pytestmark = pytest.mark.skipif(
    not (SAMPLES / "invoices.json").exists(), reason="sample data absent"
)


@pytest.fixture(scope="module")
def report():
    return audit(
        load_invoices([str(SAMPLES / "invoices.json")]),
        master=load_master(SAMPLES / "product_master.json"),
        terms=load_terms(SAMPLES / "supplier_terms.json"),
        returns=load_returns(SAMPLES / "expiry_returns.json"),
        today=AS_AT,
    )


class TestHeadlineFigures:
    #: Pinned. Quoted in the README.
    RECOVERABLE = Decimal("6867.18")
    WEIGHTED = Decimal("6851.09")
    MARGIN = Decimal("694.00")
    COMPLIANCE = 2

    def test_recoverable_is_pinned(self, report):
        assert report.recoverable == self.RECOVERABLE

    def test_weighted_recoverable_is_pinned(self, report):
        assert report.weighted_recoverable == self.WEIGHTED

    def test_margin_at_risk_is_pinned(self, report):
        assert report.margin_at_risk == self.MARGIN

    def test_compliance_breach_count_is_pinned(self, report):
        assert len(report.compliance_breaches) == self.COMPLIANCE

    def test_the_weighted_total_never_exceeds_the_headline(self, report):
        assert report.weighted_recoverable <= report.recoverable

    def test_margin_is_not_inside_the_recoverable_total(self, report):
        claimed = sum(
            (f.amount for f in report.findings
             if f.category is Category.RECOVERABLE),
            Decimal("0"),
        )
        assert claimed == report.recoverable
        assert report.margin_at_risk > 0


class TestScope:
    def test_every_check_ran(self, report):
        # The sample supplies a master, terms and returns, so nothing is skipped.
        assert len(report.rules_run) == 21
        assert report.skipped == []

    def test_the_scope_is_as_described(self, report):
        assert report.invoices_examined == 5
        assert report.lines_examined == 15
        assert report.products_known == 7
        assert report.supplier == "Medicorp Healthcare Pvt Ltd"

    def test_findings_are_spread_across_the_categories(self, report):
        counts = {c.value: len(report.of_category(c)) for c in Category}
        assert counts == {
            "recoverable": 16, "compliance": 2, "margin": 1, "data": 2,
            "informational": 2,
        }


class TestEachRuleRecoversWhatItShould:
    @pytest.mark.parametrize("rule_id,expected", [
        ("duplicate_invoice", Decimal("2801.41")),
        ("pts_basis", Decimal("1370.08")),       # Metformin and the insulin
        ("short_expiry", Decimal("854.84")),     # Metformin and ceftriaxone
        ("margin_floor", Decimal("694.00")),
        ("scheme_shortfall", Decimal("617.71")), # amoxicillin and the insulin
        ("expiry_return_credit", Decimal("450.00")),
        ("trade_discount", Decimal("420.09")),
        ("gst_rate", Decimal("152.49")),
        ("cash_discount", Decimal("125.40")),
        ("dpco_ceiling", Decimal("80.00")),
        ("line_math", Decimal("40.25")),
        ("freight_tax", Decimal("35.00")),
        ("gst_base", Decimal("30.49")),
        ("free_goods_tax", Decimal("3.22")),
        ("round_off", Decimal("1.20")),
        # Reported, never priced.
        ("traceability", Decimal("0")),
        ("unknown_product", Decimal("0")),
        # Superseded by margin_floor on the same line.
        ("landed_above_pts", Decimal("0")),
    ])
    def test_amount(self, report, rule_id, expected):
        got = sum(
            (f.amount for f in report.findings if f.rule_id == rule_id),
            Decimal("0"),
        )
        assert got == expected


class TestTheCleanInvoiceStaysClean:
    def test_the_baseline_invoice_produces_no_claim_of_its_own(self, report):
        # MC/26-27/001 honours the scheme, both discounts and the agreed rate.
        # Its only finding is that it was submitted twice.
        rules = {
            f.rule_id for f in report.findings
            if f.invoice_number == "MC/26-27/001" and f.amount > 0
        }
        assert rules == {"duplicate_invoice"}

    def test_a_settled_expiry_return_produces_nothing(self, report):
        claimed = {
            f.evidence.get("return_id") for f in report.findings
            if f.rule_id == "expiry_return_credit"
        }
        assert claimed == {"RET-0041"}      # RET-0038 was credited in full


class TestEveryClaimIsTraceable:
    def test_each_claim_names_a_document_and_shows_its_working(self, report):
        for f in report.findings:
            if f.amount <= 0:
                continue
            assert f.invoice_number or f.evidence.get("return_id"), f.rule_id
            assert f.explanation
            assert f.recommended_action
            assert f.evidence

    def test_the_tax_base_finding_names_the_mistake_not_just_the_gap(self, report):
        f = next(f for f in report.findings
                 if f.rule_id == "gst_base" and f.amount > 0)
        assert f.evidence["likely_base_used"] == "gross, before any discount"

    def test_the_more_specific_tax_diagnosis_wins(self, report):
        # Both gst_base and free_goods_tax describe the ORS line; the one that
        # names the free goods is the better explanation.
        kept = next(f for f in report.findings if f.rule_id == "free_goods_tax")
        demoted = next(f for f in report.findings
                       if f.rule_id == "gst_base"
                       and f.evidence.get("superseded_by"))
        assert kept.amount > 0
        assert demoted.evidence["superseded_by"] == "free_goods_tax"

    def test_statutory_findings_ask_for_the_notification_to_be_checked(self, report):
        for f in report.compliance_breaches:
            assert f.confidence < Decimal("1")
