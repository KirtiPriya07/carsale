"""Illustrative finance maths, computed by code from tenant config (ASSUMPTIONS A8). Never personal advice."""

from __future__ import annotations

from typing import Any

from app.protocol.ui import FinanceExample


def _monthly_rate(apr_percent: float) -> float:
    return float((1 + apr_percent / 100) ** (1 / 12) - 1)  # APR -> effective monthly rate


def annuity_factor(apr_percent: float, term_months: int) -> float:
    r = _monthly_rate(apr_percent)
    return term_months if r == 0 else (1 - (1 + r) ** -term_months) / r


def example(price_gbp: int, policy: dict[str, Any]) -> FinanceExample:
    apr, term, dep_pct = policy["apr_percent"], policy["term_months"], policy["deposit_percent"]
    deposit = round(price_gbp * dep_pct / 100)
    financed = price_gbp - deposit
    monthly = round(financed / annuity_factor(apr, term))
    return FinanceExample(
        label=policy.get("label", "Representative example"), price_gbp=price_gbp, deposit_gbp=deposit,
        term_months=term, apr_percent=apr, monthly_gbp=monthly, total_payable_gbp=deposit + monthly * term,
        disclaimer=policy.get("disclaimer", "Illustrative only."),
    )


def max_price_for_monthly(monthly_gbp: int, policy: dict[str, Any]) -> int:
    """Monthly budget -> max cash price under the representative terms (rounded down to £500)."""
    financed = monthly_gbp * annuity_factor(policy["apr_percent"], policy["term_months"])
    price = financed / (1 - policy["deposit_percent"] / 100)
    return int(price // 500 * 500)
