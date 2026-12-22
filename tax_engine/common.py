from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

ZERO = Decimal("0.00")
ONE_PLN = Decimal("1")
TWO_DECIMALS = Decimal("0.01")


def round_pln(value: Decimal) -> Decimal:
    """Zaokrągla kwotę do pełnych złotych (Art. 63 § 1 Ordynacji podatkowej)."""
    return value.quantize(ONE_PLN, rounding=ROUND_HALF_UP)


def round_grosz(value: Decimal) -> Decimal:
    """Zaokrągla kwotę do 2 miejsc po przecinku (składki ZUS, kwoty na fakturach)."""
    return value.quantize(TWO_DECIMALS, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class MonthlyTaxResult:
    """Wynik rozliczenia podatku dochodowego dla pojedynczego miesiąca."""
    month: int
    revenue_ytd: Decimal
    costs_ytd: Decimal
    zus_social_ytd: Decimal
    health_deduction_ytd: Decimal
    tax_base_ytd: Decimal
    tax_due_ytd: Decimal
    previous_advances_paid: Decimal
    advance_to_pay: Decimal
