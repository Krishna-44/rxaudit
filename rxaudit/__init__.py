"""RxAudit — purchase-invoice audit for pharmaceutical distribution.

Generic payables tools match an invoice to a purchase order. In this trade the
leakage is somewhere else: in a scheme short by one unit, a rate a rupee above
PTS, tax computed on the gross instead of the discounted value, or an expiry
credit nobody asked for. None of those show in the rate column, and all of them
recur every order until someone works out the landed cost per unit.

Nothing statutory is asserted here. Tax rates and ceiling prices come from a
product master the distributor supplies, and the engine checks the invoice
against that.
"""

from .engine import audit, audit_suppliers, portfolio_summary
from .loader import (
    LoadError,
    load_invoices,
    load_master,
    load_returns,
    load_terms,
)
from .models import (
    AuditReport,
    Category,
    ExpiryReturn,
    Finding,
    LineKind,
    Product,
    ProductMaster,
    PurchaseInvoice,
    PurchaseLine,
    Scheme,
    Severity,
    SupplierTerms,
)
from .report import (
    render_console,
    render_debit_note,
    render_html,
    render_json,
    render_markdown,
)

__version__ = "0.1.0"

__all__ = [
    "audit", "audit_suppliers", "portfolio_summary",
    "load_invoices", "load_master", "load_terms", "load_returns", "LoadError",
    "render_console", "render_debit_note", "render_markdown", "render_html",
    "render_json",
    "AuditReport", "Category", "ExpiryReturn", "Finding", "LineKind",
    "Product", "ProductMaster", "PurchaseInvoice", "PurchaseLine", "Scheme",
    "Severity", "SupplierTerms",
    "__version__",
]
