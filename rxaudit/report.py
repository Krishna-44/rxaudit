"""Presenting an audit.

Findings are grouped by who acts on them, not by size. A tax rate charged
wrongly goes to whoever files the return; a ceiling breach goes to compliance;
a squeezed margin goes to whoever negotiates; a missing batch number goes to
whoever keys the invoice. One undifferentiated list sends all four to nobody.

The debit note is the point of the exercise. Everything else is context for it.
"""

from __future__ import annotations

import datetime as _dt
import html
import json
from decimal import Decimal

from .models import AuditReport, Category, Finding, Severity, money

_MARK = {
    Severity.HIGH: "!!",
    Severity.MEDIUM: " !",
    Severity.LOW: " ·",
    Severity.INFO: " i",
}

_CATEGORY_TITLES = {
    Category.RECOVERABLE: "Claim from the supplier",
    Category.COMPLIANCE: "Compliance — not a negotiation",
    Category.MARGIN: "Margin at risk on sale",
    Category.DATA: "Data to correct first",
    Category.INFORMATIONAL: "Not counted",
}

_CATEGORY_NOTES = {
    Category.RECOVERABLE:
        "Money to recover by debit note or credit against the next settlement.",
    Category.COMPLIANCE:
        "Statutory matters. These reach a different person and are never netted "
        "off against a commercial claim.",
    Category.MARGIN:
        "No money to claim back — margin that will be lost on sale unless the "
        "purchase price changes. Reported apart from the debit note and never "
        "added to it.",
    Category.DATA:
        "Nothing is being claimed. These lines could not be checked properly, "
        "so they are unaudited rather than clean.",
    Category.INFORMATIONAL:
        "Excluded from the totals: already covered by a stronger claim above, or "
        "in the supplier's favour. Listed so the audit is complete rather than "
        "flattering.",
}

_ORDER = (
    Category.RECOVERABLE,
    Category.COMPLIANCE,
    Category.MARGIN,
    Category.DATA,
    Category.INFORMATIONAL,
)


# --------------------------------------------------------------------------- #
# console
# --------------------------------------------------------------------------- #

def render_console(report: AuditReport, *, width: int = 100) -> str:
    bar = "─" * width
    cur = report.currency
    out = [bar, f"RxAudit — {report.supplier or 'purchase invoices'}"]
    out.append(
        f"{report.invoices_examined} invoice(s) · {report.lines_examined} line(s) · "
        f"{report.products_known} product(s) in master · "
        f"{len(report.rules_run)} of {len(report.rules_run) + len(report.skipped)} "
        f"check(s) run"
    )
    out.append(bar)

    for category in _ORDER:
        found = [f for f in report.sorted_findings() if f.category is category]
        if not found:
            continue
        out.append(f"{_CATEGORY_TITLES[category]} ({len(found)})")
        for f in found:
            amount = (
                f"{f.amount:>12,.2f} {cur}" if f.amount
                else f"{'—':>12} {' ' * len(cur)}"
            )
            out.append(f"{_MARK[f.severity]} {amount}  {f.title}")
            bits = [f.invoice_number or "—", f.rule_id]
            if f.confidence < Decimal("1"):
                bits.append(f"confidence {f.confidence}")
            out.append(f"      {' · '.join(bits)}")
        out.append("")

    if report.skipped:
        out.append(f"Not checked ({len(report.skipped)})")
        out.append("  Inputs were missing, so nothing was verified.")
        for s in report.skipped:
            out.append(f"  · {s}")
        out.append("")

    out.append(bar)
    out.append(f"{'Recoverable':<30}{report.recoverable:>16,.2f} {cur}")
    out.append(f"{'  confidence-weighted':<30}{report.weighted_recoverable:>16,.2f} {cur}")
    out.append(f"{'Margin at risk':<30}{report.margin_at_risk:>16,.2f} {cur}")
    breaches = len(report.compliance_breaches)
    out.append(
        f"{'Compliance breaches':<30}{breaches:>16}"
        + ("   ← review before selling on" if breaches else "")
    )
    out.append(bar)
    return "\n".join(out)


# --------------------------------------------------------------------------- #
# debit note
# --------------------------------------------------------------------------- #

def render_debit_note(
    report: AuditReport,
    *,
    our_name: str = "[Your firm]",
    dated: _dt.date | None = None,
    reference: str | None = None,
) -> str:
    """A claim letter with one line per finding and the working attached."""
    dated = dated or _dt.date.today()
    cur = report.currency
    claims = [
        f for f in report.sorted_findings()
        if f.category is Category.RECOVERABLE and f.amount > 0
    ]

    out = [
        f"# Debit note — {report.supplier}",
        "",
        f"**From** {our_name}  ",
        f"**Date** {dated.isoformat()}  ",
        f"**Reference** {reference or f'RXA/{dated.strftime(chr(37) + chr(89) + chr(109))}'}  ",
        f"**Invoices reviewed** {report.invoices_examined}  ",
        f"**Amount claimed** {report.recoverable:,.2f} {cur}",
        "",
    ]

    if not claims:
        out += [
            "## Claim", "",
            "No recoverable discrepancies were found in the invoices reviewed.",
            "",
        ]
    else:
        out += [
            "## Claim", "",
            f"| # | Invoice | Item | Issue | Amount ({cur}) |",
            "|---|---|---|---|---|",
        ]
        for i, f in enumerate(claims, 1):
            item = f.product_code or "—"
            out.append(
                f"| {i} | {f.invoice_number or '—'} | {item} | {f.title} | "
                f"{f.amount:,.2f} |"
            )
        out.append(f"| | | | **Total** | **{report.recoverable:,.2f}** |")
        out += ["", "## Working", ""]
        for i, f in enumerate(claims, 1):
            out.append(f"### {i}. {f.title}")
            out.append("")
            out.append(f"- **Amount:** {f.amount:,.2f} {cur}")
            if f.invoice_number:
                out.append(f"- **Invoice:** {f.invoice_number}")
            if f.product_code:
                out.append(f"- **Product:** {f.product_code}")
            if f.batch:
                out.append(f"- **Batch:** {f.batch}")
            if f.line_ids:
                out.append(f"- **Line(s):** {', '.join(f.line_ids)}")
            if f.confidence < Decimal("1"):
                out.append(
                    f"- **Confidence:** {f.confidence} — verify before sending"
                )
            out += ["", f.explanation, ""]
            if f.recommended_action:
                out += [f"**Action:** {f.recommended_action}", ""]
            if f.evidence:
                out += [
                    "<details><summary>Calculation</summary>", "", "```json",
                    json.dumps(f.evidence, indent=2, default=str), "```", "",
                    "</details>", "",
                ]

    for category in (Category.COMPLIANCE, Category.MARGIN, Category.DATA):
        found = [f for f in report.sorted_findings() if f.category is category]
        if not found:
            continue
        out += [f"## {_CATEGORY_TITLES[category]}", "", _CATEGORY_NOTES[category], ""]
        for f in found:
            amount = f" — {f.amount:,.2f} {cur}" if f.amount else ""
            out.append(f"- **{f.title}**{amount}  ")
            out.append(f"  {f.explanation}")
            if f.recommended_action:
                out.append(f"  *{f.recommended_action}*")
        out.append("")

    notes = [f for f in report.sorted_findings()
             if f.category is Category.INFORMATIONAL]
    if notes:
        out += ["## Not claimed", "", _CATEGORY_NOTES[Category.INFORMATIONAL], ""]
        for f in notes:
            was = f.evidence.get("original_amount")
            out.append(
                f"- {f.title} (`{f.rule_id}`"
                + (f", {was} {cur} before suppression" if was else "")
                + ")"
            )
        out.append("")

    if report.skipped:
        out += [
            "## Not checked", "",
            "Inputs were missing, so nothing was verified. A check that could "
            "not run is not a check that passed.", "",
        ]
        out += [f"- {s}" for s in report.skipped]
        out.append("")

    out += [
        "---", "",
        "*Prepared with RxAudit. Every figure traces to an invoice line and to "
        "the product master or the agreed terms; the working is shown so it can "
        "be checked rather than taken on trust. Statutory rates and ceiling "
        "prices are those recorded in the master and should be confirmed against "
        "the current notification before the compliance items are acted on.*",
    ]
    return "\n".join(out)


def render_markdown(report: AuditReport, **kw) -> str:
    """Alias: the debit note is the Markdown rendering."""
    return render_debit_note(report, **kw)


# --------------------------------------------------------------------------- #
# HTML
# --------------------------------------------------------------------------- #

_CSS = """
:root{--bg:#fbfbfa;--panel:#fff;--fg:#1b1b19;--muted:#6b6b66;--line:#e3e2dd;
--high:#b3261e;--med:#9a6700;--low:#55606e;--info:#8b8b85;--accent:#1b4965;
--compliance:#7b1fa2;--margin:#0b6b5f;--data:#55606e;--code:#f4f4f1;}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){
--bg:#1a1a18;--panel:#222220;--fg:#eceae4;--muted:#9a978f;--line:#33322e;
--high:#f2998f;--med:#e3b341;--low:#9aa7b4;--info:#6f6e68;--accent:#7fb3d3;
--compliance:#d4a0e8;--margin:#5ec9b4;--data:#9aa7b4;--code:#1f1f1d;}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);
font:15px/1.55 ui-sans-serif,-apple-system,"Segoe UI",Roboto,sans-serif}
.wrap{max-width:960px;margin:0 auto;padding:40px 24px 80px}
h1{font-size:25px;margin:0 0 4px;letter-spacing:-.01em}
h2{font-size:16px;margin:36px 0 6px;padding-bottom:6px;border-bottom:1px solid var(--line)}
.sub{color:var(--muted);font-size:13px;margin-bottom:22px}
.note{font-size:13px;color:var(--muted);margin:0 0 14px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));
gap:12px;margin-bottom:20px}
.tile{background:var(--panel);border:1px solid var(--line);border-radius:10px;
padding:12px 14px}
.tile .k{font-size:10.5px;text-transform:uppercase;letter-spacing:.07em;color:var(--muted)}
.tile .v{font-size:22px;font-weight:650;margin-top:3px;font-variant-numeric:tabular-nums}
.tile .u{font-size:11px;color:var(--muted)}
.f{background:var(--panel);border:1px solid var(--line);border-left-width:3px;
border-radius:8px;padding:13px 15px;margin-bottom:10px}
.f.high{border-left-color:var(--high)}.f.medium{border-left-color:var(--med)}
.f.low{border-left-color:var(--low)}.f.info{border-left-color:var(--info);opacity:.82}
.f.cat-compliance{border-left-color:var(--compliance)}
.f.cat-margin{border-left-color:var(--margin)}
.f.cat-data{border-left-color:var(--data)}
.f .top{display:flex;gap:12px;align-items:baseline;flex-wrap:wrap}
.f .ttl{font-weight:600;flex:1;min-width:220px}
.f .amt{font-weight:650;font-variant-numeric:tabular-nums;white-space:nowrap}
.meta{font-size:11.5px;color:var(--muted);margin-top:5px}
.meta span+span:before{content:"·";margin:0 6px}
.f p{margin:8px 0 0;font-size:13.5px}
details{margin-top:8px;font-size:12px}summary{cursor:pointer;color:var(--muted)}
pre{background:var(--code);border:1px solid var(--line);border-radius:6px;
padding:9px 11px;overflow:auto;font-size:11.5px;margin:6px 0 0}
table{width:100%;border-collapse:collapse;font-size:13.5px;margin:8px 0}
th,td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line)}
th{font-size:10.5px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted)}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
tr.tot td{font-weight:650;border-top:2px solid var(--fg);border-bottom:none}
footer{margin-top:44px;padding-top:16px;border-top:1px solid var(--line);
font-size:12px;color:var(--muted)}
@media print{body{background:#fff}.f,.tile{break-inside:avoid}}
"""


def render_html(report: AuditReport, *, our_name: str = "[Your firm]") -> str:
    """A self-contained HTML audit. Print to PDF from any browser."""
    e = html.escape
    cur = e(report.currency)
    claims = [
        f for f in report.sorted_findings()
        if f.category is Category.RECOVERABLE and f.amount > 0
    ]

    p = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width,initial-scale=1'>",
        f"<title>RxAudit — {e(report.supplier)}</title>",
        f"<style>{_CSS}</style></head><body><div class='wrap'>",
        f"<h1>Purchase audit — {e(report.supplier)}</h1>",
        f"<div class='sub'>Prepared for {e(our_name)} · "
        f"{report.generated_at.date().isoformat()} · "
        f"{report.invoices_examined} invoice(s) · {report.lines_examined} line(s) · "
        f"{report.products_known} product(s) in master · "
        f"{len(report.rules_run)} check(s) run</div>",
        "<div class='tiles'>",
        f"<div class='tile'><div class='k'>Recoverable</div>"
        f"<div class='v'>{report.recoverable:,.2f}</div>"
        f"<div class='u'>{cur}, claim by debit note</div></div>",
        f"<div class='tile'><div class='k'>Confidence-weighted</div>"
        f"<div class='v'>{report.weighted_recoverable:,.2f}</div>"
        f"<div class='u'>{cur}</div></div>",
        f"<div class='tile'><div class='k'>Margin at risk</div>"
        f"<div class='v'>{report.margin_at_risk:,.2f}</div>"
        f"<div class='u'>{cur}, not claimable</div></div>",
        f"<div class='tile'><div class='k'>Compliance</div>"
        f"<div class='v'>{len(report.compliance_breaches)}</div>"
        f"<div class='u'>breach(es) to review</div></div>",
        "</div>",
    ]

    if claims:
        p.append("<h2>Claim from the supplier</h2>")
        p.append("<table><thead><tr><th>#</th><th>Invoice</th><th>Item</th>"
                 f"<th>Issue</th><th class='n'>Amount ({cur})</th></tr></thead>"
                 "<tbody>")
        for i, f in enumerate(claims, 1):
            p.append(
                f"<tr><td>{i}</td><td>{e(f.invoice_number or '—')}</td>"
                f"<td>{e(f.product_code or '—')}</td><td>{e(f.title)}</td>"
                f"<td class='n'>{f.amount:,.2f}</td></tr>"
            )
        p.append(
            f"<tr class='tot'><td></td><td></td><td></td><td>Total</td>"
            f"<td class='n'>{report.recoverable:,.2f}</td></tr></tbody></table>"
        )
        for i, f in enumerate(claims, 1):
            p.append(_card(f, cur, index=i))
    else:
        p.append("<h2>Claim from the supplier</h2><p>No recoverable discrepancies "
                 "in the invoices reviewed.</p>")

    for category in (Category.COMPLIANCE, Category.MARGIN, Category.DATA,
                     Category.INFORMATIONAL):
        found = [f for f in report.sorted_findings() if f.category is category]
        if not found:
            continue
        p.append(f"<h2>{_CATEGORY_TITLES[category]} ({len(found)})</h2>")
        p.append(f"<p class='note'>{e(_CATEGORY_NOTES[category])}</p>")
        for f in found:
            p.append(_card(f, cur, compact=category is Category.INFORMATIONAL))

    if report.skipped:
        p.append(f"<h2>Not checked ({len(report.skipped)})</h2>")
        p.append("<p class='note'>Inputs were missing, so nothing was verified. "
                 "A check that could not run is not a check that passed.</p><ul>")
        for s in report.skipped:
            p.append(f"<li class='note'>{e(s)}</li>")
        p.append("</ul>")

    p.append(
        "<footer>Prepared with RxAudit. Every figure traces to an invoice line "
        "and to the product master or the agreed terms. Statutory rates and "
        "ceiling prices are those recorded in the master and should be confirmed "
        "against the current notification before the compliance items are acted "
        "on.</footer></div></body></html>"
    )
    return "".join(p)


def _card(f: Finding, cur: str, *, index: int | None = None,
          compact: bool = False) -> str:
    e = html.escape
    classes = f"f {f.severity.value} cat-{f.category.value}"
    num = f"{index}. " if index is not None else ""
    out = [f"<div class='{classes}'>", "<div class='top'>",
           f"<span class='ttl'>{num}{e(f.title)}</span>"]
    if f.amount:
        out.append(f"<span class='amt'>{f.amount:,.2f} {cur}</span>")
    out.append("</div>")

    meta = []
    if f.invoice_number:
        meta.append(f"invoice {e(f.invoice_number)}")
    if f.product_code:
        meta.append(e(f.product_code))
    if f.batch:
        meta.append(f"batch {e(f.batch)}")
    if f.line_ids:
        meta.append(f"line{'s' if len(f.line_ids) > 1 else ''} "
                    f"{e(', '.join(f.line_ids))}")
    if f.confidence < Decimal("1"):
        meta.append(f"confidence {f.confidence}")
    meta.append(f"<code>{e(f.rule_id)}</code>")
    out.append(f"<div class='meta'>{''.join(f'<span>{m}</span>' for m in meta)}</div>")

    if not compact:
        out.append(f"<p>{e(f.explanation)}</p>")
        if f.recommended_action:
            out.append(f"<p><strong>Action:</strong> {e(f.recommended_action)}</p>")
        if f.evidence:
            out.append("<details><summary>Calculation</summary><pre>")
            out.append(e(json.dumps(f.evidence, indent=2, default=str)))
            out.append("</pre></details>")
    out.append("</div>")
    return "".join(out)


def render_json(report: AuditReport) -> str:
    payload = json.loads(report.model_dump_json())
    payload["totals"] = {
        "recoverable": str(report.recoverable),
        "weighted_recoverable": str(report.weighted_recoverable),
        "margin_at_risk": str(report.margin_at_risk),
        "compliance_breaches": len(report.compliance_breaches),
        "findings": len(report.findings),
    }
    return json.dumps(payload, indent=2, default=str)
