"""Audit orchestration.

Two disciplines separate a debit note a supplier will honour from a long list
they will argue with.

**Competing claims are not additive.** If the scheme shortfall and the trade
discount shortfall are both measured on the same line along the same axis, they
are two descriptions of one overcharge. The engine keeps the strongest claim
per (category, axis, line) and demotes the rest to informational, carrying a
note naming what superseded them.

**Categories are not netted.** Recoverable money, margin at risk, compliance
breaches and data problems go to four different people and are reported as four
figures. Adding margin at risk to a debit note would be asking the supplier to
pay for a negotiation.
"""

from __future__ import annotations

import datetime as _dt
from collections import defaultdict
from decimal import Decimal
from typing import Iterable, Sequence

from .models import (
    AuditReport,
    Category,
    ExpiryReturn,
    Finding,
    ProductMaster,
    PurchaseInvoice,
    Severity,
    SupplierTerms,
    money,
)
from .rules import Rule, RuleContext, all_rules

#: Categories whose findings compete for the same money and so may suppress
#: one another. Data and compliance findings never do: two data problems on one
#: line are two things to fix.
_COMPETING = (Category.RECOVERABLE, Category.MARGIN)


class RuleFailure(Exception):
    """A rule raised. Recorded in the report rather than aborting the audit."""


def audit(
    invoices: Iterable[PurchaseInvoice],
    *,
    master: ProductMaster | None = None,
    terms: SupplierTerms | None = None,
    returns: Iterable[ExpiryReturn] | None = None,
    today: _dt.date | None = None,
    currency: str = "INR",
    rules: Sequence[Rule] | None = None,
    suppress_overlaps: bool = True,
    strict: bool = False,
) -> AuditReport:
    """Audit purchase invoices and return the report.

    Parameters
    ----------
    master:
        Product master. Without it every ladder, ceiling and tax check is
        reported as skipped rather than passing.
    terms:
        The supplier's negotiated terms. Likewise.
    today:
        Fixes "now" so reports are reproducible.
    strict:
        Re-raise rule errors instead of recording them as skips.
    """
    invoices = list(invoices)
    ruleset = list(rules) if rules is not None else all_rules()
    ctx = RuleContext(
        invoices, master=master, terms=terms, returns=returns,
        today=today, currency=currency,
    )

    findings: list[Finding] = []
    ran: list[str] = []
    skipped: list[str] = []

    for rule in ruleset:
        if not rule.applicable(ctx):
            skipped.append(rule.skip_reason(ctx))
            continue
        try:
            produced = list(rule.run(ctx))
        except Exception as exc:
            if strict:
                raise RuleFailure(f"{rule.id} failed: {exc}") from exc
            skipped.append(f"{rule.id}: errored ({exc.__class__.__name__}: {exc})")
            continue
        ran.append(rule.id)
        findings.extend(produced)

    dimensions = {r.id: r.dimension for r in ruleset}
    whole_invoice = {r.id for r in ruleset if r.claims_whole_invoice}
    if suppress_overlaps:
        findings = _suppress_overlaps(findings, dimensions)
        findings = _subsume_whole_invoice(findings, whole_invoice)

    suppliers = {i.supplier for i in invoices}
    return AuditReport(
        supplier=suppliers.pop() if len(suppliers) == 1 else ", ".join(sorted(suppliers)),
        currency=currency,
        invoices_examined=len(invoices),
        lines_examined=sum(len(i.lines) for i in invoices),
        products_known=len(ctx.master.products),
        rules_run=ran,
        findings=sorted(findings, key=lambda f: f.sort_key()),
        skipped=skipped,
    )


def _suppress_overlaps(
    findings: list[Finding],
    dimensions: dict[str, str],
) -> list[Finding]:
    """Keep the largest competing claim per (category, axis, line set)."""
    groups: dict[tuple, list[Finding]] = defaultdict(list)
    passthrough: list[Finding] = []

    for f in findings:
        if f.category not in _COMPETING or not f.line_ids:
            passthrough.append(f)
            continue
        axis = dimensions.get(f.rule_id, f.rule_id)
        groups[(f.category, axis, f.invoice_id or "", tuple(sorted(f.line_ids)))]\
            .append(f)

    kept: list[Finding] = []
    for group in groups.values():
        if len(group) == 1:
            kept.append(group[0])
            continue
        group.sort(key=lambda f: (-f.amount, f.rule_id))
        winner, *losers = group
        kept.append(winner)
        for loser in losers:
            kept.append(loser.model_copy(update={
                "category": Category.INFORMATIONAL,
                "severity": Severity.INFO,
                "amount": Decimal("0"),
                "explanation": (
                    f"{loser.explanation} [Not added to the total: the same "
                    f"amount on this line is already claimed under "
                    f"'{winner.rule_id}' at {winner.amount}, which is the "
                    f"stronger argument. Kept as a fallback position.]"
                ),
                "evidence": {
                    **loser.evidence,
                    "superseded_by": winner.rule_id,
                    "original_amount": str(loser.amount),
                },
            }))
    return passthrough + kept


def _subsume_whole_invoice(
    findings: list[Finding],
    whole_invoice_rules: set[str],
) -> list[Finding]:
    """Fold line-level claims into a claim against the whole invoice."""
    claimed = {
        f.invoice_id for f in findings
        if f.rule_id in whole_invoice_rules
        and f.category is Category.RECOVERABLE
        and f.invoice_id
    }
    if not claimed:
        return findings

    out: list[Finding] = []
    for f in findings:
        subsumed = (
            f.invoice_id in claimed
            and f.rule_id not in whole_invoice_rules
            and f.category is Category.RECOVERABLE
            and f.amount > 0
        )
        if not subsumed:
            out.append(f)
            continue
        out.append(f.model_copy(update={
            "category": Category.INFORMATIONAL,
            "severity": Severity.INFO,
            "amount": Decimal("0"),
            "explanation": (
                f"{f.explanation} [Not added to the total: invoice "
                f"{f.invoice_number} is already disputed in full as a duplicate, "
                f"so this is inside that claim. It still matters if the supplier "
                f"defends the invoice as genuine.]"
            ),
            "evidence": {
                **f.evidence,
                "subsumed_by": "duplicate_invoice",
                "original_amount": str(f.amount),
            },
        }))
    return out


def audit_suppliers(
    batches: Iterable[tuple[SupplierTerms | None, Sequence[PurchaseInvoice]]],
    *,
    master: ProductMaster | None = None,
    returns: Iterable[ExpiryReturn] | None = None,
    today: _dt.date | None = None,
    currency: str = "INR",
) -> list[AuditReport]:
    """Audit several suppliers, worst first."""
    all_returns = list(returns or [])
    reports = []
    for terms, invoices in batches:
        supplier = terms.supplier.strip().lower() if terms else None
        mine = [
            r for r in all_returns
            if supplier is None or r.supplier.strip().lower() == supplier
        ]
        reports.append(audit(
            invoices, master=master, terms=terms, returns=mine,
            today=today, currency=currency,
        ))
    return sorted(reports, key=lambda r: -(r.recoverable + r.margin_at_risk))


def portfolio_summary(reports: Sequence[AuditReport]) -> dict:
    """Roll several supplier audits into the numbers a proprietor asks for."""
    by_rule: dict[str, dict] = defaultdict(
        lambda: {"count": 0, "amount": Decimal("0")}
    )
    for r in reports:
        for f in r.findings:
            if f.category not in _COMPETING:
                continue
            slot = by_rule[f.rule_id]
            slot["count"] += 1
            slot["amount"] += f.amount

    total = lambda attr: money(sum(
        (getattr(r, attr) for r in reports), Decimal("0")
    ))
    return {
        "suppliers": len(reports),
        "invoices": sum(r.invoices_examined for r in reports),
        "lines": sum(r.lines_examined for r in reports),
        "findings": sum(len(r.findings) for r in reports),
        "recoverable": str(total("recoverable")),
        "weighted_recoverable": str(total("weighted_recoverable")),
        "margin_at_risk": str(total("margin_at_risk")),
        "compliance_breaches": sum(len(r.compliance_breaches) for r in reports),
        "by_rule": {
            rule_id: {"count": v["count"], "amount": str(money(v["amount"]))}
            for rule_id, v in sorted(by_rule.items(),
                                     key=lambda kv: -kv[1]["amount"])
        },
    }
