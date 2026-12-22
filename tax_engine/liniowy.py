from __future__ import annotations

from decimal import Decimal

from tax_engine.common import ZERO, MonthlyTaxResult, round_pln

FLAT_RATE = Decimal("0.19")
HEALTH_DEDUCTION_LIMIT_2026 = Decimal("14100.00")


def calculate_liniowy_advance(
    month: int,
    revenue_ytd: Decimal,
    costs_ytd: Decimal,
    zus_social_ytd: Decimal,
    health_insurance_paid_ytd: Decimal,
    previous_advances_paid: Decimal,
    health_limit: Decimal = HEALTH_DEDUCTION_LIMIT_2026,
) -> MonthlyTaxResult:
    """Oblicza miesięczną zaliczkę na podatek liniowy 19% (narastająco)."""
    health_deduction = min(max(ZERO, health_insurance_paid_ytd), health_limit)
    raw_base = revenue_ytd - costs_ytd - zus_social_ytd - health_deduction
    tax_base = round_pln(max(ZERO, raw_base))

    tax_due_rounded = round_pln(tax_base * FLAT_RATE)
    advance_to_pay = max(ZERO, tax_due_rounded - previous_advances_paid)

    return MonthlyTaxResult(
        month=month,
        revenue_ytd=revenue_ytd,
        costs_ytd=costs_ytd,
        zus_social_ytd=zus_social_ytd,
        health_deduction_ytd=health_deduction,
        tax_base_ytd=tax_base,
        tax_due_ytd=tax_due_rounded,
        previous_advances_paid=previous_advances_paid,
        advance_to_pay=advance_to_pay,
    )
