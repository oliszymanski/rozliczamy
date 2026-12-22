from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum

from tax_engine.common import ZERO, round_grosz


class ZusRegime(str, Enum):
    ULGA_NA_START = "ulga_na_start"
    PREFERENCYJNY = "preferencyjny"
    DUZY_ZUS = "duzy_zus"


@dataclass(frozen=True)
class ZusRates2026:
    # Przykładowe bazy i minimalne składki dla 2026 r. (konfigurowalne w jednym miejscu)
    min_health_skala_liniowy: Decimal = Decimal("432.54")
    health_ryczalt_tier1: Decimal = Decimal("498.35")   # przychód <= 60 000 PLN
    health_ryczalt_tier2: Decimal = Decimal("830.58")   # 60 000 < przychód <= 300 000 PLN
    health_ryczalt_tier3: Decimal = Decimal("1495.04")  # przychód > 300 000 PLN

    # Miesięczne składki społeczne (bez dobrowolnego chorobowego)
    social_ulga_na_start: Decimal = ZERO
    social_preferencyjny: Decimal = Decimal("420.00")
    social_duzy_zus: Decimal = Decimal("1773.96")


def calculate_social_zus(
    regime: ZusRegime,
    include_sickness: bool = False,
    rates: ZusRates2026 = ZusRates2026(),
) -> Decimal:
    """Zwraca miesięczną składkę na ubezpieczenia społeczne ZUS."""
    if regime is ZusRegime.ULGA_NA_START:
        return ZERO
    if regime is ZusRegime.PREFERENCYJNY:
        base = rates.social_preferencyjny
        sickness = Decimal("35.00") if include_sickness else ZERO
        return round_grosz(base + sickness)
    base = rates.social_duzy_zus
    sickness = Decimal("127.49") if include_sickness else ZERO
    return round_grosz(base + sickness)


def calculate_health_insurance_skala(
    prev_month_income: Decimal,
    rates: ZusRates2026 = ZusRates2026(),
) -> Decimal:
    """Składka zdrowotna dla Skali podatkowej: 9% dochodu z poprz. m-ca, nie mniej niż minimum."""
    calculated = round_grosz(max(ZERO, prev_month_income) * Decimal("0.09"))
    return max(calculated, rates.min_health_skala_liniowy)


def calculate_health_insurance_liniowy(
    prev_month_income: Decimal,
    rates: ZusRates2026 = ZusRates2026(),
) -> Decimal:
    """Składka zdrowotna dla Podatku liniowego: 4,9% dochodu z poprz. m-ca, nie mniej niż minimum."""
    calculated = round_grosz(max(ZERO, prev_month_income) * Decimal("0.049"))
    return max(calculated, rates.min_health_skala_liniowy)


def calculate_health_insurance_ryczalt(
    annual_revenue_ytd: Decimal,
    rates: ZusRates2026 = ZusRates2026(),
) -> Decimal:
    """Składka zdrowotna dla Ryczałtu wg progów przychodu rocznego (60k / 300k PLN)."""
    if annual_revenue_ytd <= Decimal("60000.00"):
        return rates.health_ryczalt_tier1
    if annual_revenue_ytd <= Decimal("300000.00"):
        return rates.health_ryczalt_tier2
    return rates.health_ryczalt_tier3
