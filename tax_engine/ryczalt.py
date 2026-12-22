from __future__ import annotations

from decimal import Decimal

from tax_engine.common import ZERO, MonthlyTaxResult, round_grosz, round_pln


def calculate_ryczalt_advance(
    month: int,
    revenue_month: Decimal,
    ryczalt_rate: Decimal,
    zus_social_month: Decimal,
    health_insurance_paid_month: Decimal,
) -> MonthlyTaxResult:
    """Oblicza miesięczny ryczałt od przychodów ewidencjonowanych.

    Dla jednej stawki przychodowej ryczałt liczy się miesięcznie od przychodu
    pomniejszonego o zapłacony ZUS społeczny i 50% składki zdrowotnej.
    """
    health_deduction = round_grosz(max(ZERO, health_insurance_paid_month) * Decimal("0.50"))
    raw_base = revenue_month - zus_social_month - health_deduction
    tax_base = round_pln(max(ZERO, raw_base))

    tax_due_rounded = round_pln(tax_base * ryczalt_rate)

    return MonthlyTaxResult(
        month=month,
        revenue_ytd=revenue_month,
        costs_ytd=ZERO,
        zus_social_ytd=zus_social_month,
        health_deduction_ytd=health_deduction,
        tax_base_ytd=tax_base,
        tax_due_ytd=tax_due_rounded,
        previous_advances_paid=ZERO,
        advance_to_pay=tax_due_rounded,
    )
