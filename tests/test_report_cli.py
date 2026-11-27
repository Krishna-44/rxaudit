"""Renderers, the loader and the CLI's exit codes."""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path

import pytest

from rxaudit.cli import main
from rxaudit.engine import audit
from rxaudit.loader import (
    LoadError,
    load_invoices,
    load_master,
    load_returns,
    load_terms,
)
from rxaudit.models import AuditReport, Category, Finding, Scheme, Severity
from rxaudit.report import (
    render_console,
    render_debit_note,
    render_html,
    render_json,
)
from tests.conftest import expiry_return, invoice, line, master, product, terms

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "samples"
HAS_SAMPLES = (SAMPLES / "invoices.json").exists()
TODAY = dt.date(2026, 11, 27)

BASE = [
    "--invoices", str(SAMPLES / "invoices.json"),
    "--master", str(SAMPLES / "product_master.json"),
    "--terms", str(SAMPLES / "supplier_terms.json"),
    "--returns", str(SAMPLES / "expiry_returns.json"),
    "--today", "2026-11-27",
]


def plain(**kw):
    defaults = dict(qty="100", free="0", rate="100", trade="6", cash="0")
    defaults.update(kw)
    return line(**defaults)


@pytest.fixture
def report():
    return audit(
        [invoice("MC/1", plain(code="MET500",
                               description="Metformin 500mg Tablets",
                               qty="200", rate="17.90", batch=None))],
        master=master(product(
            code="MET500", name="Metformin 500mg Tablets", mrp="24.00",
            ptr="19.20", pts="17.28", ceiling="17.50", scheduled=True)),
        terms=terms(trade="10", pts_discount="8", min_margin="18",
                    expiry_credit="100"),
        returns=[expiry_return()],
        today=TODAY,
    )


# --------------------------------------------------------------------------- #
# renderers
# --------------------------------------------------------------------------- #

class TestConsole:
    def test_groups_by_who_acts_on_it(self, report):
        out = render_console(report)
        assert "Claim from the supplier" in out
        assert "Compliance — not a negotiation" in out
        assert "Margin at risk on sale" in out

    def test_reports_the_four_figures_separately(self, report):
        out = render_console(report)
        assert "Recoverable" in out
        assert "Margin at risk" in out
        assert "Compliance breaches" in out

    def test_a_compliance_breach_is_called_out(self, report):
        assert "review before selling on" in render_console(report)

    def test_a_clean_audit_does_not_imply_findings(self):
        clean = audit([invoice("MC/1", plain(trade="10"))],
                      terms=terms(trade="10", cash=None), today=TODAY)
        assert "No recoverable" in render_console(clean) or \
            clean.recoverable == Decimal("0")


class TestDebitNote:
    def test_has_a_claim_table_with_a_total(self, report):
        note = render_debit_note(report, our_name="Shree Medical Agencies")
        assert "## Claim" in note
        assert "| # | Invoice | Item | Issue |" in note
        assert "**Total**" in note

    def test_names_the_sender(self, report):
        assert "Shree Medical Agencies" in render_debit_note(
            report, our_name="Shree Medical Agencies")

    def test_shows_the_working_for_each_claim(self, report):
        note = render_debit_note(report)
        assert "<details><summary>Calculation</summary>" in note

    def test_keeps_compliance_out_of_the_claim(self, report):
        note = render_debit_note(report)
        claim_section = note.split("## Compliance")[0]
        assert "ceiling" not in claim_section.lower()

    def test_says_margin_is_not_claimable(self, report):
        assert "never added to it" in render_debit_note(report)

    def test_closes_with_the_statutory_caveat(self, report):
        assert "current notification" in render_debit_note(report)

    def test_a_clean_audit_says_so_plainly(self):
        clean = audit([invoice("MC/1", plain(trade="10"))],
                      terms=terms(trade="10", cash=None), today=TODAY)
        assert "No recoverable discrepancies" in render_debit_note(clean)


class TestHtml:
    def test_is_self_contained(self, report):
        html = render_html(report)
        assert html.startswith("<!doctype html>")
        # A note that will be emailed must not fetch anything.
        assert "http://" not in html and "https://" not in html

    def test_declares_a_dark_mode(self, report):
        assert "prefers-color-scheme:dark" in render_html(report)

    def test_escapes_a_supplier_name(self):
        rep = AuditReport(supplier="<script>alert(1)</script>", findings=[
            Finding(rule_id="r", title="<b>x</b>", severity=Severity.HIGH,
                    explanation="e", amount="1"),
        ])
        html = render_html(rep)
        assert "<script>alert" not in html
        assert "&lt;script&gt;" in html

    def test_categories_get_their_own_styling(self, report):
        html = render_html(report)
        assert "cat-compliance" in html
        assert "cat-margin" in html


class TestJson:
    def test_parses_with_totals(self, report):
        data = json.loads(render_json(report))
        assert Decimal(data["totals"]["recoverable"]) == report.recoverable
        assert data["totals"]["compliance_breaches"] == \
            len(report.compliance_breaches)

    def test_money_is_an_exact_string(self, report):
        # Serialising through a float would reintroduce the error the package
        # exists to avoid.
        for f in json.loads(render_json(report))["findings"]:
            assert isinstance(f["amount"], str)


# --------------------------------------------------------------------------- #
# loader
# --------------------------------------------------------------------------- #

@pytest.mark.skipif(not HAS_SAMPLES, reason="sample data absent")
class TestLoader:
    def test_loads_the_sample_set(self):
        assert len(load_invoices([str(SAMPLES / "invoices.json")])) == 5
        assert len(load_master(SAMPLES / "product_master.json").products) == 7
        assert load_terms(SAMPLES / "supplier_terms.json").trade_discount_pct == \
            Decimal("10")
        assert len(load_returns(SAMPLES / "expiry_returns.json")) == 2

    def test_a_directory_scan_selects_only_the_invoices(self):
        # The samples folder also holds the master, the terms and the returns.
        # A directory is a selection, so those are passed over rather than
        # reported as broken invoices.
        invoices = load_invoices([str(SAMPLES)])
        assert len(invoices) == 5
        assert all(i.number.startswith("MC/") for i in invoices)

    def test_naming_a_non_invoice_file_explicitly_is_an_error(self):
        # Naming it says it was meant to be an invoice.
        with pytest.raises(LoadError, match="not valid"):
            load_invoices([str(SAMPLES / "product_master.json")])

    def test_a_directory_with_nothing_invoice_shaped_says_what_is_needed(self, tmp_path):
        (tmp_path / "notes.json").write_text(json.dumps({"hello": "world"}))
        with pytest.raises(LoadError, match="'number' and a 'lines' list"):
            load_invoices([str(tmp_path)])

    def test_a_bare_list_is_accepted_as_a_master(self, tmp_path):
        p = tmp_path / "m.json"
        p.write_text(json.dumps([{"code": "X", "name": "X", "pts": "10"}]))
        assert len(load_master(p).products) == 1

    def test_omitting_optional_inputs_is_fine(self):
        assert load_master(None) is None
        assert load_terms(None) is None
        assert load_returns(None) == []

    def test_a_missing_file_says_so(self):
        with pytest.raises(LoadError, match="not found"):
            load_invoices(["/nope/invoices.json"])

    def test_an_unmatched_glob_is_an_empty_selection(self):
        with pytest.raises(LoadError, match="no invoice files matched"):
            load_invoices(["/nope/*.json"])

    def test_malformed_json_names_the_file(self, tmp_path):
        bad = tmp_path / "bad.json"
        bad.write_text("{not json")
        with pytest.raises(LoadError, match="bad.json"):
            load_invoices([str(bad)])

    def test_an_invalid_invoice_names_its_number(self, tmp_path):
        bad = tmp_path / "inv.json"
        bad.write_text(json.dumps({"id": "x", "number": "MC/99"}))
        with pytest.raises(LoadError, match="MC/99"):
            load_invoices([str(bad)])

    def test_a_master_of_the_wrong_shape_is_rejected(self, tmp_path):
        bad = tmp_path / "m.json"
        bad.write_text(json.dumps({"items": []}))
        with pytest.raises(LoadError, match="products"):
            load_master(bad)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

@pytest.mark.skipif(not HAS_SAMPLES, reason="sample data absent")
class TestCli:
    def test_demo_runs(self, capsys):
        assert main(["demo"]) == 0
        out = capsys.readouterr().out
        assert "Medicorp Healthcare Pvt Ltd" in out
        assert "Recoverable" in out

    @pytest.mark.parametrize("fmt", ["console", "note", "markdown", "html", "json"])
    def test_every_format_renders(self, capsys, fmt):
        assert main(["demo", "--format", fmt]) == 0
        assert capsys.readouterr().out.strip()

    def test_json_carries_the_pinned_totals(self, capsys):
        main(["demo", "--format", "json"])
        data = json.loads(capsys.readouterr().out)
        assert data["totals"]["recoverable"] == "6867.18"
        assert data["totals"]["margin_at_risk"] == "694.00"

    def test_audit_with_explicit_paths(self, capsys):
        assert main(["audit", *BASE]) == 0
        assert "6,867.18" in capsys.readouterr().out

    def test_writes_to_a_file(self, tmp_path, capsys):
        out = tmp_path / "note.html"
        assert main(["audit", *BASE, "--format", "html", "--out", str(out)]) == 0
        assert out.read_text().startswith("<!doctype html>")
        assert "recoverable" in capsys.readouterr().err

    def test_omitting_the_master_skips_rather_than_passes(self, capsys):
        argv = ["audit", "--invoices", str(SAMPLES / "invoices.json"),
                "--today", "2026-11-27"]
        assert main(argv) == 0
        assert "Not checked" in capsys.readouterr().out

    def test_margins_shows_landed_cost_per_line(self, capsys):
        argv = ["margins", "--invoices", str(SAMPLES / "invoices.json"),
                "--master", str(SAMPLES / "product_master.json")]
        assert main(argv) == 0
        out = capsys.readouterr().out
        assert "Landed" in out
        assert "at or above PTS" in out        # the insulin line

    def test_margins_needs_a_master(self):
        with pytest.raises(SystemExit, match="--master is required"):
            main(["margins", "--invoices", str(SAMPLES / "invoices.json")])

    def test_checks_lists_the_rules_from_the_code(self, capsys):
        assert main(["checks"]) == 0
        out = capsys.readouterr().out
        assert "21 checks" in out
        assert "scheme_shortfall" in out

    def test_checks_as_json(self, capsys):
        assert main(["checks", "--format", "json"]) == 0
        data = json.loads(capsys.readouterr().out)
        assert len(data) == 21
        for r in data:
            assert r["doc"], f"{r['id']} has no description"


@pytest.mark.skipif(not HAS_SAMPLES, reason="sample data absent")
class TestCliExitCodes:
    def test_fail_over_exits_two(self, capsys):
        assert main(["demo", "--fail-over", "1000"]) == 2
        assert "FAIL" in capsys.readouterr().err

    def test_under_the_threshold_exits_zero(self, capsys):
        assert main(["demo", "--fail-over", "100000"]) == 0

    def test_a_non_numeric_threshold_is_rejected(self):
        with pytest.raises(SystemExit, match="must be a number"):
            main(["demo", "--fail-over", "lots"])

    def test_fail_on_compliance_exits_three(self, capsys):
        assert main(["demo", "--fail-on-compliance"]) == 3
        assert "FAIL" in capsys.readouterr().err

    def test_a_bad_date_states_the_format(self):
        with pytest.raises(SystemExit, match="YYYY-MM-DD"):
            main(["audit", *BASE[:-2], "--today", "27/11/2026"])

    def test_a_missing_invoice_file_fails_clearly(self):
        with pytest.raises(SystemExit, match="not found"):
            main(["audit", "--invoices", "/nope.json"])
