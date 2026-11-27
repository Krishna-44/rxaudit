"""Audit rules.

Importing this package registers the default rule set. Rules are grouped by
what they reason about, so adding a check touches one module.
"""

from .base import MasterRule, Rule, RuleContext, TermsRule, all_rules, register
from . import hygiene, pricing, schemes, stock, tax  # noqa: F401,E402

__all__ = [
    "Rule", "MasterRule", "TermsRule", "RuleContext", "all_rules", "register",
]
