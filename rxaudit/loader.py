"""Reading invoices, master data, terms and returns from disk.

Everything arrives as JSON in the shape of the models, which is what an ERP
export or a keying front-end can produce. Errors name the file and the field,
because the first run on real data always fails on something.
"""

from __future__ import annotations

import glob
import json
import os
from pathlib import Path
from typing import Any

from .models import (
    ExpiryReturn,
    ProductMaster,
    PurchaseInvoice,
    SupplierTerms,
)


class LoadError(ValueError):
    """A file that could not be read, with the reason."""


def _read_json(path: str | Path) -> Any:
    path = Path(path)
    if not path.exists():
        raise LoadError(f"not found: {path}")
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        raise LoadError(f"{path}: not valid JSON — {exc}") from exc


def load_master(path: str | Path | None) -> ProductMaster | None:
    """Load a product master, accepting either a wrapper or a bare list."""
    if path is None:
        return None
    raw = _read_json(path)
    if isinstance(raw, list):
        raw = {"products": raw}
    if not isinstance(raw, dict) or "products" not in raw:
        raise LoadError(
            f"{path}: expected a list of products, or an object with a "
            f"'products' key"
        )
    try:
        return ProductMaster(**raw)
    except Exception as exc:
        raise LoadError(f"{path}: not a valid product master — {exc}") from exc


def load_terms(path: str | Path | None) -> SupplierTerms | None:
    if path is None:
        return None
    raw = _read_json(path)
    if not isinstance(raw, dict):
        raise LoadError(f"{path}: expected a single terms object")
    try:
        return SupplierTerms(**raw)
    except Exception as exc:
        raise LoadError(f"{path}: not valid supplier terms — {exc}") from exc


def load_returns(path: str | Path | None) -> list[ExpiryReturn]:
    if path is None:
        return []
    raw = _read_json(path)
    items = raw if isinstance(raw, list) else raw.get("returns", [])
    out: list[ExpiryReturn] = []
    for i, item in enumerate(items, 1):
        try:
            out.append(ExpiryReturn(**item))
        except Exception as exc:
            raise LoadError(f"{path}: return #{i} is not valid — {exc}") from exc
    return out


def _looks_like_invoice(item: Any) -> bool:
    """Whether a JSON object plausibly is a purchase invoice."""
    return (
        isinstance(item, dict)
        and "number" in item
        and "lines" in item
    )


def load_invoices(patterns: list[str]) -> list[PurchaseInvoice]:
    """Load invoices from files, globs or directories.

    A directory is a *selection*, so files in it that are plainly not invoices
    — a product master, a terms file — are passed over rather than reported as
    broken invoices. A file named explicitly is different: naming it says it is
    meant to be an invoice, so a problem with it is an error rather than a
    filter.
    """
    #: (path, came_from_a_directory_scan)
    paths: list[tuple[str, bool]] = []
    for pattern in patterns:
        if os.path.isdir(pattern):
            paths += [
                (p, True)
                for p in sorted(glob.glob(os.path.join(pattern, "*.json")))
            ]
        elif any(ch in pattern for ch in "*?["):
            paths += [(p, True) for p in sorted(glob.glob(pattern))]
        else:
            paths.append((pattern, False))

    if not paths:
        raise LoadError(f"no invoice files matched: {' '.join(patterns)}")

    invoices: list[PurchaseInvoice] = []
    for path, scanned in paths:
        raw = _read_json(path)
        items = raw if isinstance(raw, list) else [raw]

        if scanned and not any(_looks_like_invoice(i) for i in items):
            continue  # not an invoice file; the directory simply contained it

        for i, item in enumerate(items, 1):
            if not isinstance(item, dict):
                if scanned:
                    continue
                raise LoadError(f"{path}: entry #{i} is not an object")
            if scanned and not _looks_like_invoice(item):
                continue
            item.setdefault("source_path", str(path))
            try:
                invoices.append(PurchaseInvoice(**item))
            except Exception as exc:
                raise LoadError(
                    f"{path}: invoice #{i} "
                    f"({item.get('number', 'no number')}) is not valid — {exc}"
                ) from exc

    if not invoices:
        raise LoadError(
            "no invoices found in: "
            + ", ".join(p for p, _ in paths)
            + ". An invoice needs at least a 'number' and a 'lines' list."
        )
    return invoices
