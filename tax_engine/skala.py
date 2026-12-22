from __future__ import annotations

from decimal import Decimal

from tax_engine.common import ZERO, MonthlyTaxResult, round_pln

THRESHOLD = Decimal("120000")
RATE_LOW = Decimal("0.12")
RATE_HIGH = Decimal("0.32")
TAX_FREE_REDUCTION = Decimal("3600")  # 30 000 * 12%


def calculate_skala_advance(
    month: int,
    revenue_ytd: Decimal,
    costs_ytd: Decimal,
    zus_social_ytd: Decimal,
    previous_advances_paid: Decimal,
) -> MonthlyTaxResult:
    """Oblicza miesięczną zaliczkę na PIT wg skali podatkowej (narastająco)."""
    raw_base = revenue_ytd - costs_ytd - zus_social_ytd
    tax_base = round_pln(max(ZERO, raw_base))

    if tax_base <= THRESHOLD:
        tax_due = max(ZERO, (tax_base * RATE_LOW) - TAX_FREE_REDUCTION)
    else:
        tax_low = (THRESHOLD * RATE_LOW) - TAX_FREE_REDUCTION  # 10 800 PLN
        tax_high = (tax_base - THRESHOLD) * RATE_HIGH
        tax_due = tax_low + tax_high

    tax_due_rounded = round_pln(tax_due)
    advance_to_pay = max(ZERO, tax_due_rounded - previous_advances_paid)

    return MonthlyTaxResult(
        month=month,
        revenue_ytd=revenue_ytd,
        costs_ytd=costs_ytd,
        zus_social_ytd=zus_social_ytd,
        health_deduction_ytd=ZERO,  # na skali składka zdrowotna nie podlega odliczeniu
        tax_base_ytd=tax_base,
        tax_due_ytd=tax_due_rounded,
        previous_advances_paid=previous_advances_paid,
        advance_to_pay=advance_to_pay,
    )
