"""Command line interface.

``audit --fail-over`` exits non-zero once recoverable leakage crosses a
threshold, so this belongs in the nightly run that follows invoice entry. The
whole argument for auditing continuously rather than at year end is that a
scheme set up wrongly is cheap to fix this month and expensive to reconstruct
next March.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .engine import audit
from .models import fmt_pct, fmt_qty
from .loader import (
    LoadError,
    load_invoices,
    load_master,
    load_returns,
    load_terms,
)
from .report import (
    render_console,
    render_debit_note,
    render_html,
    render_json,
)

HERE = Path(__file__).resolve().parent
SAMPLES = HERE.parent / "samples"

RENDERERS = {
    "console": render_console,
    "note": render_debit_note,
    "markdown": render_debit_note,
    "html": render_html,
    "json": render_json,
}
#: Renderers that take the reader's own name.
_NAMED = {"note", "markdown", "html"}


def _date(text: str | None, flag: str) -> _dt.date | None:
    if not text:
        return None
    try:
        return _dt.date.fromisoformat(text)
    except ValueError:
        raise SystemExit(f"{flag} must be YYYY-MM-DD, got {text!r}")


def _inputs(args: argparse.Namespace):
    try:
        return (
            load_invoices(args.invoices),
            load_master(getattr(args, "master", None)),
            load_terms(getattr(args, "terms", None)),
            load_returns(getattr(args, "returns", None)),
        )
    except LoadError as exc:
        raise SystemExit(str(exc)) from exc


def cmd_audit(args: argparse.Namespace) -> int:
    invoices, master, terms, returns = _inputs(args)
    report = audit(
        invoices, master=master, terms=terms, returns=returns,
        today=_date(args.today, "--today"), currency=args.currency,
    )

    kw = {"our_name": args.our_name} if args.format in _NAMED else {}
    output = RENDERERS[args.format](report, **kw)

    if args.out:
        Path(args.out).write_text(output)
        print(f"wrote {args.format} report to {args.out}", file=sys.stderr)
        print(
            f"{report.recoverable:,.2f} {report.currency} recoverable, "
            f"{report.margin_at_risk:,.2f} margin at risk, "
            f"{len(report.compliance_breaches)} compliance breach(es)",
            file=sys.stderr,
        )
    else:
        print(output)

    if args.fail_over is not None:
        try:
            threshold = Decimal(str(args.fail_over))
        except InvalidOperation:
            raise SystemExit(f"--fail-over must be a number, got {args.fail_over!r}")
        if report.recoverable > threshold:
            print(
                f"FAIL: recoverable {report.recoverable:,.2f} exceeds "
                f"{threshold:,.2f}",
                file=sys.stderr,
            )
            return 2
    if args.fail_on_compliance and report.compliance_breaches:
        print(
            "FAIL: "
            + "; ".join(f.title for f in report.compliance_breaches),
            file=sys.stderr,
        )
        return 3
    return 0


def cmd_margins(args: argparse.Namespace) -> int:
    """Landed cost and margin per line — the daily number, audit aside.

    Printed for every line whether or not it triggers a finding, because a line
    sitting just inside the floor is worth seeing before it crosses it.
    """
    invoices, master, _terms, _returns = _inputs(args)
    if master is None:
        raise SystemExit("--master is required to compute margins against PTS/PTR")

    rows: list[tuple] = []
    for inv in invoices:
        for line in inv.goods():
            product = master.lookup(line.product_code, line.description)
            landed = line.landed_per_unit()
            ptr = product.ptr if product and product.ptr is not None else line.ptr
            pts = product.pts if product and product.pts is not None else line.pts
            rows.append((
                inv.number,
                line.product_code or "—",
                line.description[:26],
                f"{line.qty_billed:g}+{line.qty_free:g}",
                line.rate,
                landed,
                pts,
                line.margin_at_ptr(ptr),
            ))

    if args.format == "json":
        print(json.dumps([
            {
                "invoice": r[0], "product_code": r[1], "description": r[2],
                "qty": r[3], "rate": str(r[4]),
                "landed_per_unit": str(r[5]) if r[5] is not None else None,
                "pts": str(r[6]) if r[6] is not None else None,
                "margin_at_ptr_pct": str(r[7]) if r[7] is not None else None,
            }
            for r in rows
        ], indent=2))
        return 0

    head = ("Invoice", "Code", "Item", "Qty+free", "Rate", "Landed", "PTS",
            "Margin%")
    print(f"{head[0]:<16}{head[1]:<9}{head[2]:<28}{head[3]:>10}"
          f"{head[4]:>11}{head[5]:>11}{head[6]:>10}{head[7]:>10}")
    print("─" * 105)
    for inv_no, code, desc, qty, rate, landed, pts, margin in rows:
        flag = ""
        if landed is not None and pts is not None and landed >= pts:
            flag = "  ← at or above PTS"
        print(
            f"{inv_no:<16}{code:<9}{desc:<28}{qty:>10}"
            f"{rate:>11}{(landed if landed is not None else '—'):>11}"
            f"{(pts if pts is not None else '—'):>10}"
            f"{(fmt_pct(margin) if margin is not None else '—'):>10}{flag}"
        )
    print("─" * 105)
    print("Landed cost excludes tax, which is recoverable as input credit, and "
          "spreads the free quantity across the units received.")
    return 0


def cmd_checks(args: argparse.Namespace) -> int:
    """What this tool actually checks, read from the rules themselves."""
    from .rules import all_rules

    rules = all_rules()
    if args.format == "json":
        print(json.dumps([
            {
                "id": r.id, "title": r.title, "measures": r.dimension,
                "requires": r.requires,
                "doc": (r.__doc__ or "").strip().split("\n")[0],
            }
            for r in rules
        ], indent=2))
        return 0

    print(f"{len(rules)} checks\n")
    for r in rules:
        print(f"  {r.id:22} {r.title}")
        print(f"  {'':22} needs {r.requires or 'nothing beyond the invoices'}")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    if not (SAMPLES / "invoices.json").exists():
        raise SystemExit(
            "sample data not found — run from a source checkout, or use "
            "`rxaudit audit --invoices <file>`"
        )
    args.invoices = [str(SAMPLES / "invoices.json")]
    args.master = str(SAMPLES / "product_master.json")
    args.terms = str(SAMPLES / "supplier_terms.json")
    args.returns = str(SAMPLES / "expiry_returns.json")
    args.today = args.today or "2026-11-27"
    args.currency = "INR"
    return cmd_audit(args)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="rxaudit",
        description=(
            "Audit pharmaceutical purchase invoices: scheme shortfalls, rate and "
            "ceiling breaches, tax on the wrong base, short-dated stock and "
            "uncredited expiry returns — with landed cost worked out per unit."
        ),
    )
    sub = p.add_subparsers(dest="command", required=True)

    def data_args(sp: argparse.ArgumentParser, *, invoices_required: bool = True) -> None:
        sp.add_argument("--invoices", nargs="+", required=invoices_required,
                        help="invoice JSON files, globs, or a directory")
        sp.add_argument("--master", default=None, help="product master JSON")
        sp.add_argument("--terms", default=None, help="supplier terms JSON")
        sp.add_argument("--returns", default=None, help="expiry returns JSON")
        sp.add_argument("--currency", default="INR")

    a = sub.add_parser("audit", help="audit purchase invoices")
    data_args(a)
    a.add_argument("--today", default=None, help="YYYY-MM-DD; fixes 'now'")
    a.add_argument("--format", choices=list(RENDERERS), default="console")
    a.add_argument("--out", default=None)
    a.add_argument("--our-name", default="[Your firm]")
    a.add_argument("--fail-over", default=None, metavar="AMOUNT",
                   help="exit 2 if recoverable exceeds AMOUNT")
    a.add_argument("--fail-on-compliance", action="store_true",
                   help="exit 3 if any compliance breach is found")
    a.set_defaults(func=cmd_audit)

    m = sub.add_parser("margins", help="landed cost and margin per line")
    data_args(m)
    m.add_argument("--format", choices=["console", "json"], default="console")
    m.set_defaults(func=cmd_margins)

    c = sub.add_parser("checks", help="list what this tool checks")
    c.add_argument("--format", choices=["console", "json"], default="console")
    c.set_defaults(func=cmd_checks)

    d = sub.add_parser("demo", help="audit the bundled sample data")
    d.add_argument("--today", default=None)
    d.add_argument("--format", choices=list(RENDERERS), default="console")
    d.add_argument("--out", default=None)
    d.add_argument("--our-name", default="[Your firm]")
    d.add_argument("--fail-over", default=None)
    d.add_argument("--fail-on-compliance", action="store_true")
    d.set_defaults(func=cmd_demo)

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
