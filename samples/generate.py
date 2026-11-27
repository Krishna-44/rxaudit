"""Generate the sample data.

    python samples/generate.py

Every derived figure here is *computed* rather than typed, so the invoices are
internally consistent except where an error is planted deliberately — and each
planted error is commented with what it is meant to trigger. That matters for a
tool whose whole claim is that it finds real discrepancies: if the fixtures
contained accidental arithmetic errors, the demo would be finding its own
mistakes and calling them leakage.

Re-running this must leave `git status` clean. `tests/test_samples.py` pins the
figures the README quotes, so a change here that moves them fails the build.
"""
import json
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

HERE = Path(__file__).resolve().parent

D = Decimal
def m(v): return D(str(v)).quantize(D("0.01"), rounding=ROUND_HALF_UP)
def r4(v): return D(str(v)).quantize(D("0.0001"), rounding=ROUND_HALF_UP)

MASTER = [
    # code, name, pack, hsn, mrp, ptr, pts, gst, ceiling, scheduled
    ("PCM650", "Paracetamol 650mg Tablets", "15 tab", "3004", "32.50", "26.00", "23.40", "12", None, False),
    ("AMX500", "Amoxicillin 500mg Capsules", "10 cap", "3004", "98.00", "78.40", "70.56", "12", None, False),
    ("MET500", "Metformin 500mg Tablets", "20 tab", "3004", "24.00", "19.20", "17.28", "12", "17.50", True),
    ("ORS200", "ORS Sachet 21.8g", "1 sachet", "3004", "22.00", "17.60", "15.84", "5", None, False),
    ("VITD60", "Cholecalciferol 60000 IU", "4 sachet", "3004", "85.00", "68.00", "61.20", "12", None, False),
    ("INSGL", "Insulin Glargine 100IU/mL", "3 mL vial", "3004", "850.00", "680.00", "612.00", "5", None, False),
    ("CEF1G", "Ceftriaxone 1g Injection", "1 vial", "3004", "145.00", "116.00", "104.40", "12", None, False),
]
PTS = {c: D(p) for c, _, _, _, _, _, p, _, _, _ in MASTER}
GST = {c: D(g) for c, _, _, _, _, _, _, g, _, _ in MASTER}

PTS_DISC = D("8")      # agreed: rate = PTS less 8%
def agreed_rate(code): return r4(PTS[code] * (1 - PTS_DISC / 100))

def line(lid, code, desc, qty, free, rate, td, cd, gst_pct, batch, expiry,
         *, kind="goods", amount=None, gst_amount=None, gst_base=None):
    """Compute a line; `amount`/`gst_amount` override to plant an error."""
    rate = D(str(rate)); qty = D(str(qty)); free = D(str(free))
    td = D(str(td)); cd = D(str(cd)); gst_pct = D(str(gst_pct))
    gross = m(qty * rate)
    after_td = m(gross * (1 - td / 100))
    taxable = m(after_td * (1 - cd / 100))
    if gst_amount is None:
        base = taxable if gst_base is None else D(str(gst_base))
        gst_amount = m(base * gst_pct / 100)
    else:
        gst_amount = m(gst_amount)
    out = {
        "id": lid, "product_code": code, "description": desc, "kind": kind,
        "qty_billed": str(qty), "qty_free": str(free), "rate": str(rate),
        "trade_discount_pct": str(td), "cash_discount_pct": str(cd),
        "gst_pct": str(gst_pct), "gst_amount": str(gst_amount),
        "amount": str(m(amount) if amount is not None else taxable),
        "hsn": "3004" if kind == "goods" else None,
    }
    if batch: out["batch"] = batch
    if expiry: out["expiry"] = expiry
    out["_taxable"] = taxable
    return out

def invoice(iid, number, date, lines, *, round_off=None, received=None, paid=None):
    taxable = m(sum(l.pop("_taxable") for l in lines))
    gst = m(sum(D(l["gst_amount"]) for l in lines))
    total = m(taxable + gst + (D(str(round_off)) if round_off else 0))
    inv = {
        "id": iid, "supplier": "Medicorp Healthcare Pvt Ltd", "number": number,
        "invoice_date": date, "currency": "INR", "lines": lines,
        "stated_taxable": str(taxable), "stated_gst": str(gst),
        "stated_total": str(total),
    }
    if round_off is not None: inv["round_off"] = str(round_off)
    if received: inv["received_date"] = received
    if paid: inv["paid_date"] = paid
    return inv

# --------------------------------------------------------------------------- #
invoices = []

# INV 1 — clean baseline. Scheme honoured, discounts correct, long expiry.
invoices.append(invoice("inv-001", "MC/26-27/001", "2026-09-12", [
    line("L1", "PCM650", "Paracetamol 650mg Tablets", 100, 10, agreed_rate("PCM650"),
         10, 2, 12, "PCM/2601", "2028-06-30"),
    line("L2", "ORS200", "ORS Sachet 21.8g", 50, 5, agreed_rate("ORS200"),
         10, 2, 5, "ORS/2603", "2028-03-31"),
], received="2026-09-14", paid="2026-10-05"))

# INV 2 — PLANTED: 5+1 scheme short by 1 unit; trade discount 6% not 10%.
invoices.append(invoice("inv-002", "MC/26-27/014", "2026-10-08", [
    line("L1", "AMX500", "Amoxicillin 500mg Capsules", 50, 9, agreed_rate("AMX500"),
         10, 2, 12, "AMX/2605", "2028-09-30"),
    line("L2", "VITD60", "Cholecalciferol 60000 IU", 40, 4, agreed_rate("VITD60"),
         6, 2, 12, "VIT/2602", "2028-12-31"),
], received="2026-10-10"))

# INV 3 — PLANTED: MET500 above its ceiling and above the agreed PTS basis;
#         CEF1G taxed at 18% not 12% and only ~4 months' shelf life;
#         INSGL billed above PTS with a half discount and no scheme.
invoices.append(invoice("inv-003", "MC/26-27/027", "2026-10-29", [
    line("L1", "MET500", "Metformin 500mg Tablets", 200, 20, "17.90",
         10, 2, 12, "MET/2604", "2028-01-31"),
    line("L2", "CEF1G", "Ceftriaxone 1g Injection", 30, 3, agreed_rate("CEF1G"),
         10, 2, 18, "CEF/2606", "2027-02-28"),
    line("L3", "INSGL", "Insulin Glargine 100IU/mL", 10, 0, "660.00",
         5, 0, 5, "INS/2607", "2029-06-30"),
], received="2026-10-31"))

# INV 4 — PLANTED: tax on the gross (L1); tax including free goods (L2);
#         no batch or expiry (L2); a stated amount that does not add up (L4);
#         a product absent from the master (L5); freight at 5% beside 12% goods;
#         a round-off larger than rounding.
l1 = line("L1", "PCM650", "Paracetamol 650mg Tablets", 100, 10, agreed_rate("PCM650"),
          10, 2, 12, "PCM/2608", "2028-07-31",
          gst_base=m(D("100") * agreed_rate("PCM650")))        # gross, pre-discount
l2 = line("L2", "ORS200", "ORS Sachet 21.8g", 50, 5, agreed_rate("ORS200"),
          10, 2, 5, None, None,
          gst_base=m(D("55") * agreed_rate("ORS200") * D("0.90") * D("0.98")))
l3 = line("L3", None, "Delivery handling charges", 1, 0, "200.00", 0, 0, 12,
          None, None, kind="other_charge")
l4 = line("L4", "PCM650", "Paracetamol 650mg Tablets", 20, 2, agreed_rate("PCM650"),
          10, 2, 12, "PCM/2607", "2028-08-31", amount="420.00")   # overstated
l5 = line("L5", "CTZ10", "Cetirizine 10mg Tablets", 60, 6, "8.50",
          10, 2, 12, "CTZ/2601", "2028-11-30")
l6 = line("L6", None, "Freight", 1, 0, "500.00", 0, 0, 5, None, None, kind="freight")
invoices.append(invoice("inv-004", "MC/26-27/041", "2026-11-14",
                        [l1, l2, l3, l4, l5, l6],
                        round_off="1.20", received="2026-11-16"))

# INV 5 — PLANTED: invoice number MC/26-27/001 submitted a second time.
dup = json.loads(json.dumps(invoices[0]))
dup["id"] = "inv-005"
dup["invoice_date"] = "2026-09-28"
dup.pop("paid_date", None)
dup["received_date"] = "2026-09-30"
invoices.append(dup)

# --------------------------------------------------------------------------- #
master = {"products": [
    {"code": c, "name": n, "pack": p, "hsn": h, "mrp": mrp, "ptr": ptr,
     "pts": pts, "gst_pct": g, "dpco_ceiling": ceil, "scheduled": sch}
    for c, n, p, h, mrp, ptr, pts, g, ceil, sch in MASTER
]}

terms = {
    "supplier": "Medicorp Healthcare Pvt Ltd",
    "trade_discount_pct": "10",
    "cash_discount_pct": "2",
    "pts_discount_pct": "8",
    "schemes": [
        {"buy": 10, "free": 1, "note": "standard scheme, all lines"},
        {"buy": 5, "free": 1, "product_code": "AMX500",
         "note": "negotiated separately for the antibiotic range"},
    ],
    "min_shelf_life_months": 18,
    "short_expiry_discount_pct": "15",
    "expiry_return_window_months": 6,
    "expiry_return_credit_pct": "100",
    "credit_days": 30,
    "min_margin_pct": "18",
    "source_note": "Annual supply letter, illustrative values",
}

returns = [
    # PLANTED: credited nothing against a 100%-credit term.
    {"id": "RET-0041", "supplier": "Medicorp Healthcare Pvt Ltd",
     "product_code": "MET500", "description": "Metformin 500mg Tablets",
     "batch": "MET/2401", "expiry": "2026-07-31", "qty": "30",
     "claimed_value": "450.00", "returned_on": "2026-08-20",
     "credited_value": "0"},
    # Settled in full — must produce no finding.
    {"id": "RET-0038", "supplier": "Medicorp Healthcare Pvt Ltd",
     "product_code": "PCM650", "description": "Paracetamol 650mg Tablets",
     "batch": "PCM/2502", "expiry": "2026-06-30", "qty": "50",
     "claimed_value": "820.00", "returned_on": "2026-09-05",
     "credited_value": "820.00"},
]

for name, data in (("product_master.json", master), ("supplier_terms.json", terms),
                   ("expiry_returns.json", returns), ("invoices.json", invoices)):
    (HERE / name).write_text(json.dumps(data, indent=2))
    print(f"wrote {name}")

print("\nagreed rates (PTS less 8%):")
for c in PTS: print(f"  {c:7} PTS {PTS[c]:>7} -> {agreed_rate(c)}")
