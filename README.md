# RxAudit

**Purchase-invoice audit for pharmaceutical distribution.** Finds scheme
shortfalls, rate and ceiling breaches, tax on the wrong base, short-dated stock
and uncredited expiry returns — by working out what each received unit actually
cost.

[![tests](https://github.com/Krishna-44/rxaudit/actions/workflows/ci.yml/badge.svg)](https://github.com/Krishna-44/rxaudit/actions/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.11%2B-blue)
![license](https://img.shields.io/badge/license-MIT-green)

```
$ rxaudit demo
────────────────────────────────────────────────────────────────────────────────────────
RxAudit — Medicorp Healthcare Pvt Ltd
5 invoice(s) · 15 line(s) · 7 product(s) in master · 21 of 21 check(s) run
────────────────────────────────────────────────────────────────────────────────────────
Claim from the supplier (16)
!!     2,801.41 INR  Invoice number MC/26-27/001 received 2 times
      MC/26-27/001 · duplicate_invoice
!!       969.60 INR  Insulin Glargine 100IU/mL batch INS/2607: billed 660.00 against an agreed 563.0400
      MC/26-27/027 · pts_basis
!!       570.00 INR  Insulin Glargine 100IU/mL batch INS/2607: 10+1 scheme short by 1 unit
      MC/26-27/027 · scheme_shortfall
!!       473.63 INR  Metformin 500mg Tablets batch MET/2604: 15.0 months' shelf life, 15% discount not applied
      MC/26-27/027 · short_expiry
!!       450.00 INR  Metformin 500mg Tablets RET-0041: 450.00 credit outstanding
      — · expiry_return_credit
!!       400.48 INR  Metformin 500mg Tablets batch MET/2604: billed 17.90 against an agreed 15.8976
      MC/26-27/027 · pts_basis
 ...

Compliance — not a negotiation (2)
!!        80.00 INR  Metformin 500mg Tablets batch MET/2604: billed 17.90 above the 17.50 ceiling
      MC/26-27/027 · dpco_ceiling · confidence 0.9
 !        35.00 INR  Freight: taxed at 5% against 12% on the goods
      MC/26-27/041 · freight_tax · confidence 0.7

Margin at risk on sale (1)
 !       694.00 INR  Insulin Glargine 100IU/mL batch INS/2607: 7.79% margin against an 18% floor
      MC/26-27/027 · margin_floor

Data to correct first (2)
 !            —      ORS Sachet 21.8g: no batch number or expiry date
 ·            —      Cetirizine 10mg Tablets batch CTZ/2601: not in the product master
────────────────────────────────────────────────────────────────────────────────────────
Recoverable                             6,867.18 INR
  confidence-weighted                   6,851.09 INR
Margin at risk                            694.00 INR
Compliance breaches                            2   ← review before selling on
────────────────────────────────────────────────────────────────────────────────────────
```

---

## Why generic payables tools miss this

They match an invoice to a purchase order. In this trade the leakage is
somewhere else, and **none of it shows in the rate column**.

**Schemes are price expressed as quantity.** "10+1" means eleven units for the
price of ten. A scheme short by one unit on a hundred-unit order is a real price
increase that looks like a rounding decision — and because it recurs on every
order, it compounds quietly for years. The rate is identical either way.

**The price ladder is the business.** Every pack carries a printed MRP, a Price
to Retailer and a Price to Stockist. You buy at or below PTS and sell at PTR;
the gap is the whole margin. A supplier a rupee above PTS does not dent that
margin, it inverts it, and the invoice says nothing about it.

**Only landed cost can be compared to PTS.** Scheme, trade discount and cash
discount all sit between the rate and the real number:

```
  gross            100 units × 660.00                        =  66,000.00
  − trade discount  5%                                       =  62,700.00
  − cash discount   0%  (agreed 2%)                          =  62,700.00
  ÷ units received  100  (+0 free; a 10+1 scheme earns 10)   =     627.00 per unit
                                                                ───────────
  PTS                                                              612.00   ← above it
  margin at PTR 680.00                                               7.79%  ← floor is 18%
```

**Order of operations changes the tax.** Cash discount applies to the
post-trade-discount value, and tax to the post-discount taxable value. Compute
it on the gross and both the tax *and the input credit claimed against it* are
wrong — which is worse than an overpayment, because it is found later.

---

## Quickstart

```bash
git clone https://github.com/Krishna-44/rxaudit.git
cd rxaudit
pip install -e ".[dev]"
```

```bash
rxaudit demo
```

On your own data:

```bash
rxaudit audit --invoices invoices/ --master product_master.json --terms supplier_terms.json --returns expiry_returns.json
```

The daily number, audit aside — landed cost and margin per line:

```bash
rxaudit margins --invoices invoices/ --master product_master.json
```

```
Invoice         Code     Item                          Qty+free       Rate     Landed       PTS   Margin%
─────────────────────────────────────────────────────────────────────────────────────────────────────────
MC/26-27/001    PCM650   Paracetamol 650mg Tablets       100+10    21.5280    17.2615     23.40     33.61
MC/26-27/014    AMX500   Amoxicillin 500mg Capsules        50+9    64.9152    48.5214     70.56     38.11
MC/26-27/027    MET500   Metformin 500mg Tablets         200+20      17.90    14.3525     17.28     25.25
MC/26-27/027    INSGL    Insulin Glargine 100IU/mL         10+0     660.00   627.0000    612.00      7.79  ← at or above PTS
```

A debit note you can send:

```bash
rxaudit audit --invoices invoices/ --master product_master.json --terms supplier_terms.json --format note --out debit-note.md
```

What it checks, read from the rules themselves:

```bash
rxaudit checks
```

---

## The 21 checks

| | Check | Finds |
|---|---|---|
| **Ladder** | `landed_above_pts` | Landed cost at or above PTS — margin gone before the first sale |
| | `margin_floor` | Margin at PTR below the floor you work to |
| | `pts_basis` | Rate above the agreed discount off PTS |
| | `ladder_mismatch` | Printed MRP/PTR/PTS disagrees with the master |
| | `unknown_product` | Billed something absent from the master, so unaudited |
| **Schemes** | `scheme_shortfall` | Free goods below the agreed entitlement |
| | `trade_discount` | Trade discount below the agreed rate |
| | `cash_discount` | Cash discount short, or on the wrong base |
| **Tax** | `gst_rate` | Rate billed differs from the master's rate for that HSN |
| | `gst_base` | Tax computed on the gross, or on a base including free goods |
| | `free_goods_tax` | Tax charged on units supplied free |
| | `freight_tax` | A charge taxed at a different rate from the goods |
| **Stock** | `expired_on_arrival` | Stock already expired when invoiced |
| | `short_expiry` | Short-dated stock billed without the shelf-life discount |
| | `expiry_return_credit` | Expiry returns credited short, or not at all |
| | `traceability` | Batch or expiry missing, so the line cannot be traced or claimed |
| **Hygiene** | `line_math` | Line total does not add up |
| | `invoice_totals` | Stated totals disagree with the lines |
| | `round_off` | Round-off larger than rounding can explain |
| | `duplicate_invoice` | The same purchase arriving twice |
| **Compliance** | `dpco_ceiling` | Billed above a notified ceiling price |

---

## Design decisions that matter

**Nothing statutory is asserted.** Tax rates and ceiling prices come from a
product master *you* supply, and the engine checks the invoice against that. A
tool that hardcoded a rate would be wrong the month it changed and confidently
wrong for years after. Every statutory finding asks for the current
notification to be confirmed before it is acted on, and carries reduced
confidence for the same reason.

**Four categories, four readers, four figures — never one total.**

- **Recoverable** — a debit note.
- **Compliance** — a ceiling breach or an under-collected tax. Reaches a
  different person and is *never* netted off against a commercial claim.
- **Margin at risk** — nothing to claim back; margin lost on sale unless the
  purchase price changes. Adding it to the debit note would ask the supplier to
  pay for a negotiation.
- **Data** — lines that could not be checked properly, so they are *unaudited
  rather than clean*.

**Under-collected tax is a liability, not a saving.** It is recoverable from you
at assessment, with interest, so it is filed under compliance rather than
counted as a win.

**It refuses to double-count.** PTS and the agreed margin floor are two
benchmarks for one squeezed margin on one line. The engine keeps the stronger
claim per (category, axis, line) and demotes the rest to informational with a
note naming what superseded them — so the fallback argument survives without
inflating the total. A duplicate invoice is disputed in full, so line-level
claims on that same document are folded into it.

**The tax finding names the mistake, not just the gap.** It works the charged
tax back to the base the supplier actually used and says which one it was:
*gross, before any discount*; *post-trade-discount, ignoring cash discount*; or
*gross including free goods*.

**Landed cost excludes tax**, because tax is recoverable as input credit.
Including it would make every purchase look worse than it is and bury the real
findings.

**A check that could not run is not a check that passed.** Without a master,
every ladder, ceiling and tax check appears under *Not checked* with the input
it needed. Silence is never allowed to read as a clean bill of health.

**Money is `Decimal` throughout**, and JSON output serialises amounts as exact
strings. An auditor that accumulates float error is an auditor nobody can take
to a supplier.

---

## Honest limits

- **Input is JSON** in the shape of the models (see `samples/`). No PDF or OCR
  layer — bring your own extraction, or key from an ERP export.
- **Quality depends entirely on the master and the terms.** The printed ladder
  on the carton is the authority; a stale master produces confident nonsense,
  which is why `ladder_mismatch` and `unknown_product` exist and why they are
  reported first.
- **Months are approximated at 30.44 days.** Shelf-life terms are negotiated in
  months, and day-level precision would invite arguments the number cannot win.
- **`freight_tax` flags, it does not rule.** Whether a charge follows the rate
  of the principal supply is fact-specific; the finding says so and defers to
  whoever files the return.
- **This is not tax or legal advice.** Every figure cites the invoice line and
  the master or terms entry it came from, precisely so a human checks it.
- The bundled sample is **synthetic**, and its ladder, tax and ceiling values
  are illustrative. Every figure above is reproducible from `rxaudit demo`.

The sample invoices are *generated*, not typed:

```bash
python samples/generate.py
```

Every derived figure — taxable value, tax, invoice totals — is computed, so the
fixtures are internally consistent except where an error is planted on purpose,
and each planted error carries a comment saying what it should trigger. CI
re-runs the generator and fails if the committed data differs, because a tool
claiming to find real discrepancies must not be finding accidental ones in its
own fixtures.

---

## Input format

A product master — the authority everything is checked against:

```json
{"products": [
  {"code": "PCM650", "name": "Paracetamol 650mg Tablets", "pack": "15 tab",
   "hsn": "3004", "mrp": "32.50", "ptr": "26.00", "pts": "23.40",
   "gst_pct": "12", "dpco_ceiling": null, "scheduled": false}
]}
```

Supplier terms — what you negotiated:

```json
{
  "supplier": "Medicorp Healthcare Pvt Ltd",
  "trade_discount_pct": "10",
  "cash_discount_pct": "2",
  "pts_discount_pct": "8",
  "schemes": [
    {"buy": 10, "free": 1},
    {"buy": 5, "free": 1, "product_code": "AMX500"}
  ],
  "min_shelf_life_months": 18,
  "short_expiry_discount_pct": "15",
  "expiry_return_credit_pct": "100",
  "min_margin_pct": "18"
}
```

An invoice line keeps `qty_billed` and `qty_free` **separate**. Collapsing them
into one quantity is the mistake that hides every scheme shortfall:

```json
{"id": "L1", "product_code": "AMX500", "description": "Amoxicillin 500mg Capsules",
 "batch": "AMX/2605", "expiry": "2028-09-30",
 "qty_billed": "50", "qty_free": "9", "rate": "64.9152",
 "trade_discount_pct": "10", "cash_discount_pct": "2",
 "gst_pct": "12", "gst_amount": "343.56", "amount": "2862.97"}
```

---

## Library use

```python
from rxaudit import audit, load_invoices, load_master, load_terms, render_debit_note

report = audit(
    load_invoices(["invoices/"]),
    master=load_master("product_master.json"),
    terms=load_terms("supplier_terms.json"),
    today=date(2026, 11, 27),
)

print(report.recoverable)             # Decimal('6867.18')  — the debit note
print(report.margin_at_risk)          # Decimal('694.00')   — the negotiation
print(report.compliance_breaches)     # reaches a different person

print(render_debit_note(report, our_name="Shree Medical Agencies"))
```

Several suppliers, ranked worst first:

```python
from rxaudit import audit_suppliers, portfolio_summary

reports = audit_suppliers([(terms_a, invoices_a), (terms_b, invoices_b)], master=master)
portfolio_summary(reports)
```

---

## Running after invoice entry

A scheme set up wrongly is cheap to fix this month and expensive to reconstruct
next March, which is the whole argument for auditing continuously. `--fail-over`
exits `2` past a threshold and `--fail-on-compliance` exits `3` on any statutory
breach:

```bash
rxaudit audit --invoices today/ --master master.json --terms terms.json --fail-over 500 --fail-on-compliance --format html --out audit.html
```

---

## Tests

```bash
pytest
```

235 tests. Every rule has two assertions: it finds the money when the invoice
breaches the term, **and it stays silent when it does not**. The second matters
more — in this trade most invoices are correct, and a check that fires on a
correct one gets switched off within a week.

`tests/test_samples.py` pins the figures quoted in this README.

---

## Licence

MIT
