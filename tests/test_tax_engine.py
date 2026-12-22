from decimal import Decimal

from tax_engine import (
    ZusRegime,
    calculate_health_insurance_liniowy,
    calculate_health_insurance_ryczalt,
    calculate_health_insurance_skala,
    calculate_liniowy_advance,
    calculate_ryczalt_advance,
    calculate_skala_advance,
    calculate_social_zus,
)


def test_skala_below_tax_free_allowance():
    res = calculate_skala_advance(
        month=1,
        revenue_ytd=Decimal("25000.00"),
        costs_ytd=Decimal("0.00"),
        zus_social_ytd=Decimal("0.00"),
        previous_advances_paid=Decimal("0.00"),
    )
    assert res.tax_due_ytd == Decimal("0")
    assert res.advance_to_pay == Decimal("0")


def test_skala_above_120k_threshold():
    res = calculate_skala_advance(
        month=12,
        revenue_ytd=Decimal("150000.00"),
        costs_ytd=Decimal("0.00"),
        zus_social_ytd=Decimal("0.00"),
        previous_advances_paid=Decimal("10800.00"),
    )
    # 120 000 * 12% - 3 600 = 10 800; (150 000 - 120 000) * 32% = 9 600 -> razem 20 400
    assert res.tax_due_ytd == Decimal("20400")
    assert res.advance_to_pay == Decimal("9600")


def test_liniowy_respects_health_deduction_limit():
    res = calculate_liniowy_advance(
        month=12,
        revenue_ytd=Decimal("200000.00"),
        costs_ytd=Decimal("20000.00"),
        zus_social_ytd=Decimal("0.00"),
        health_insurance_paid_ytd=Decimal("18000.00"),
        previous_advances_paid=Decimal("0.00"),
        health_limit=Decimal("14100.00"),
    )
    assert res.health_deduction_ytd == Decimal("14100.00")
    assert res.tax_base_ytd == Decimal("165900")
    assert res.tax_due_ytd == Decimal("31521")


def test_ryczalt_12_pct_with_half_health_deduction():
    res = calculate_ryczalt_advance(
        month=3,
        revenue_month=Decimal("15000.00"),
        ryczalt_rate=Decimal("0.12"),
        zus_social_month=Decimal("420.00"),
        health_insurance_paid_month=Decimal("830.58"),
    )
    assert res.health_deduction_ytd == Decimal("415.29")
    # 15000 - 420 - 415.29 = 14164.71 -> zaokr. 14165 * 0.12 = 1699.80 -> 1700
    assert res.tax_base_ytd == Decimal("14165")
    assert res.advance_to_pay == Decimal("1700")


def test_zus_health_minimums_and_tiers():
    assert calculate_social_zus(ZusRegime.ULGA_NA_START) == Decimal("0.00")
    assert calculate_health_insurance_skala(Decimal("1000.00")) == Decimal("432.54")
    assert calculate_health_insurance_liniowy(Decimal("1000.00")) == Decimal("432.54")
    assert calculate_health_insurance_ryczalt(Decimal("50000.00")) == Decimal("498.35")
    assert calculate_health_insurance_ryczalt(Decimal("150000.00")) == Decimal("830.58")
    assert calculate_health_insurance_ryczalt(Decimal("350000.00")) == Decimal("1495.04")
