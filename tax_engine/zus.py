from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum

from tax_engine.common import ZERO, round_grosz

import calendar
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import re


class ZusRegime(str, Enum):
    ULGA_NA_START = "ulga_na_start"
    PREFERENCYJNY = "preferencyjny"
    DUZY_ZUS = "duzy_zus"


@dataclass(frozen=True)
class ZusRates2026:
    # Bazy i minimalne składki dla 2026 r.
    min_health_skala_liniowy: Decimal = Decimal("432.54")
    health_ryczalt_tier1: Decimal = Decimal("498.35")   # przychód <= 60 000 PLN
    health_ryczalt_tier2: Decimal = Decimal("830.58")   # 60 000 < przychód <= 300 000 PLN
    health_ryczalt_tier3: Decimal = Decimal("1495.04")  # przychód > 300 000 PLN

    # Miesięczne składki społeczne (bez dobrowolnego chorobowego)
    social_ulga_na_start: Decimal = ZERO
    social_preferencyjny: Decimal = Decimal("420.86")
    social_duzy_zus: Decimal = Decimal("1788.29")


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
        sickness = Decimal("35.32") if include_sickness else ZERO
        return round_grosz(base + sickness)

    base = rates.social_duzy_zus
    sickness = Decimal("138.47") if include_sickness else ZERO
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



def _r2(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _add_months(year: int, month: int, offset: int) -> tuple[int, int]:
    total = (year * 12 + (month - 1)) + offset
    return total // 12, (total % 12) + 1


def _last_day(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


# 2026 & 2027 statutory parameters (PLN)
YEAR_PARAMS = {
    2026: {
        "min_wage": Decimal("4806.00"),
        "avg_wage_forecast": Decimal("9420.00"),
        "health_min_jan": Decimal("314.96"),
        "health_min_feb_on": Decimal("432.54"),
        "ryczalt_health": (Decimal("498.35"), Decimal("830.58"), Decimal("1495.04")),
        "ryczalt_is_estimate": False,
    },
    2027: {
        "min_wage": Decimal("4950.00"),
        "avg_wage_forecast": Decimal("10033.00"),
        "health_min_jan": Decimal("432.54"),      # Jan 2027 uses 2026 minimum
        "health_min_feb_on": Decimal("445.50"),   # 9% x 4,950.00 from Feb 2027
        # Jan 2027 uses 2026 brackets; Feb–Dec 2027 awaits GUS Q4 2026 wage (~Jan 20, 2027)
        "ryczalt_health_jan": (Decimal("498.35"), Decimal("830.58"), Decimal("1495.04")),
        "ryczalt_health": (Decimal("498.35"), Decimal("830.58"), Decimal("1495.04")),
        "ryczalt_is_estimate": True,
    },
}

REGIME_LABELS_PL = {
    "inactive": "Firma jeszcze nie działała",
    "ulga_na_start": "Ulga na start (0 zł społ., tylko zdrowotna)",
    "preferencyjny": "Preferencyjny ZUS (Mały ZUS — 24 mies.)",
    "duzy_zus": "Pełny / Duży ZUS",
}


def _params_for_year(year: int) -> dict:
    if year in YEAR_PARAMS:
        return YEAR_PARAMS[year]
    return YEAR_PARAMS[2027] if year > 2027 else YEAR_PARAMS[2026]


def social_zus_breakdown(
    regime: str | ZusRegime,
    year: int,
    include_sickness: bool = False,
    accident_rate: Decimal = Decimal("0.0167"),
) -> dict[str, Decimal]:
    regime_val = regime.value if isinstance(regime, ZusRegime) else str(regime)
    zero = Decimal("0.00")
    if regime_val in ("inactive", "ulga_na_start"):
        return {
            "base": zero, "emerytalna": zero, "rentowa": zero,
            "chorobowa": zero, "wypadkowa": zero, "fundusz_pracy": zero, "total": zero,
        }

    params = _params_for_year(year)
    if regime_val == "preferencyjny":
        base = _r2(params["min_wage"] * Decimal("0.30"))
        has_fp = False
    else:
        base = _r2(params["avg_wage_forecast"] * Decimal("0.60"))
        has_fp = True

    emerytalna = _r2(base * Decimal("0.1952"))
    rentowa = _r2(base * Decimal("0.08"))
    chorobowa = _r2(base * Decimal("0.0245")) if include_sickness else zero
    wypadkowa = _r2(base * accident_rate)
    fp = _r2(base * Decimal("0.0245")) if has_fp else zero
    return {
        "base": base, "emerytalna": emerytalna, "rentowa": rentowa,
        "chorobowa": chorobowa, "wypadkowa": wypadkowa, "fundusz_pracy": fp,
        "total": emerytalna + rentowa + chorobowa + wypadkowa + fp,
    }


def min_health_for_month(year: int, month: int) -> Decimal:
    params = _params_for_year(year)
    return params["health_min_jan"] if month == 1 else params["health_min_feb_on"]


def ryczalt_health_for_month(year: int, revenue_ytd: Decimal, month: int | None = None) -> Decimal:
    params = _params_for_year(year)
    if month == 1 and "ryczalt_health_jan" in params:
        low, mid, high = params["ryczalt_health_jan"]
    else:
        low, mid, high = params["ryczalt_health"]
    if revenue_ytd <= Decimal("60000.00"):
        return low
    if revenue_ytd <= Decimal("300000.00"):
        return mid
    return high


@dataclass(frozen=True)
class ZusScheduleSummary:
    founded_date: date
    start_regime: str
    ulga_end: date | None
    preferencyjny_start: date | None
    preferencyjny_end: date | None
    duzy_zus_start: date
    current_regime: str
    current_regime_label: str
    current_social_monthly: Decimal
    current_health_min_monthly: Decimal
    next_change_date: date | None
    next_regime_label: str
    next_social_monthly: Decimal | None
    notes: list[str]

    def to_dict(self) -> dict:
        return {
            "founded_date": self.founded_date.isoformat(),
            "start_regime": self.start_regime,
            "ulga_end": self.ulga_end.strftime("%d-%m-%Y") if self.ulga_end else None,
            "preferencyjny_start": self.preferencyjny_start.strftime("%d-%m-%Y") if self.preferencyjny_start else None,
            "preferencyjny_end": self.preferencyjny_end.strftime("%d-%m-%Y") if self.preferencyjny_end else None,
            "duzy_zus_start": self.duzy_zus_start.strftime("%d-%m-%Y"),
            "current_regime": self.current_regime,
            "current_regime_label": self.current_regime_label,
            "current_social_monthly": f"{self.current_social_monthly:.2f}",
            "current_health_min_monthly": f"{self.current_health_min_monthly:.2f}",
            "next_change_date": self.next_change_date.strftime("%d-%m-%Y") if self.next_change_date else None,
            "next_regime_label": self.next_regime_label,
            "next_social_monthly": f"{self.next_social_monthly:.2f}" if self.next_social_monthly is not None else None,
            "notes": self.notes,
        }


def compute_zus_milestones(
    founded_date: date,
    start_regime: str = "ulga_na_start",
) -> tuple[date | None, date | None, date | None, date]:
    first_full = (
        (founded_date.year, founded_date.month)
        if founded_date.day == 1
        else _add_months(founded_date.year, founded_date.month, 1)
    )
    if start_regime == "ulga_na_start":
        ulga_end = _last_day(*_add_months(*first_full, 5))
        pref_start = date(*_add_months(*first_full, 6), 1)
        pref_end = _last_day(*_add_months(*first_full, 29))
        duzy_start = date(*_add_months(*first_full, 30), 1)
        return ulga_end, pref_start, pref_end, duzy_start
    if start_regime == "preferencyjny":
        pref_end = _last_day(*_add_months(*first_full, 23))
        duzy_start = date(*_add_months(*first_full, 24), 1)
        return None, founded_date, pref_end, duzy_start
    return None, None, None, founded_date


def resolve_zus_regime_for_month(
    founded_date: date | None,
    year: int,
    month: int,
    start_regime: str = "ulga_na_start",
    fallback_regime: str = "preferencyjny",
) -> str:
    if not founded_date:
        return fallback_regime
    if (year, month) < (founded_date.year, founded_date.month):
        return "inactive"

    ulga_end, pref_start, pref_end, duzy_start = compute_zus_milestones(
        founded_date, start_regime=start_regime
    )
    month_first = date(year, month, 1)
    if ulga_end and month_first <= ulga_end:
        return "ulga_na_start"
    if pref_start and pref_end and month_first <= pref_end:
        return "preferencyjny"
    if month_first >= duzy_start:
        return "duzy_zus"
    return fallback_regime


def calculate_social_zus_for_month(
    founded_date: date | None,
    year: int,
    month: int,
    start_regime: str = "ulga_na_start",
    fallback_regime: str = "preferencyjny",
    include_sickness: bool = False,
) -> tuple[str, Decimal]:
    regime = resolve_zus_regime_for_month(
        founded_date, year, month, start_regime=start_regime, fallback_regime=fallback_regime
    )
    amount = social_zus_breakdown(regime, year, include_sickness=include_sickness)["total"]

    if (
        founded_date
        and (year, month) == (founded_date.year, founded_date.month)
        and founded_date.day > 1
        and regime in ("preferencyjny", "duzy_zus")
    ):
        days_in_month = calendar.monthrange(year, month)[1]
        active_days = days_in_month - founded_date.day + 1
        amount = _r2(amount * Decimal(active_days) / Decimal(days_in_month))
    return regime, amount


def build_zus_schedule_summary(
    founded_date: date,
    start_regime: str = "ulga_na_start",
    include_sickness: bool = False,
    as_of: date | None = None,
) -> ZusScheduleSummary:
    ref = as_of or date.today()
    ulga_end, pref_start, pref_end, duzy_start = compute_zus_milestones(
        founded_date, start_regime=start_regime
    )
    current_regime = resolve_zus_regime_for_month(
        founded_date, ref.year, ref.month, start_regime=start_regime, fallback_regime=start_regime
    )
    current_social = social_zus_breakdown(current_regime, ref.year, include_sickness=include_sickness)["total"]
    current_health_min = (
        Decimal("0.00") if current_regime == "inactive" else min_health_for_month(ref.year, ref.month)
    )

    next_change: date | None = None
    next_regime = ""
    next_social: Decimal | None = None
    if current_regime == "inactive":
        next_change, next_regime = founded_date, start_regime
    elif current_regime == "ulga_na_start" and pref_start:
        next_change, next_regime = pref_start, "preferencyjny"
    elif current_regime == "preferencyjny":
        next_change, next_regime = duzy_start, "duzy_zus"

    if next_change and next_regime:
        next_social = social_zus_breakdown(
            next_regime, next_change.year, include_sickness=include_sickness
        )["total"]

    notes: list[str] = []
    if founded_date.day == 1 and start_regime in ("ulga_na_start", "preferencyjny"):
        notes.append("Start 1. dnia miesiąca — pierwszy miesiąc wlicza się do limitu ulgi.")
    elif founded_date.day > 1 and start_regime == "ulga_na_start":
        notes.append("Start po 1. dniu miesiąca — niepełny pierwszy miesiąc nie skraca 6 pełnych miesięcy ulgi.")
    if current_regime == "ulga_na_start":
        notes.append("Ulga na start wymaga braku JDG w ostatnich 60 mies. i nieświadczenia usług na rzecz byłego pracodawcy.")
    if duzy_start and (not next_change or next_regime == "duzy_zus"):
        notes.append("Po 24 mies. Preferencyjnego ZUS może przysługiwać Mały ZUS Plus (przychód <= 120 000 zł/rok), jeśli spełniasz warunki.")

    return ZusScheduleSummary(
        founded_date=founded_date,
        start_regime=start_regime,
        ulga_end=ulga_end,
        preferencyjny_start=pref_start,
        preferencyjny_end=pref_end,
        duzy_zus_start=duzy_start,
        current_regime=current_regime,
        current_regime_label=REGIME_LABELS_PL[current_regime],
        current_social_monthly=current_social,
        current_health_min_monthly=current_health_min,
        next_change_date=next_change,
        next_regime_label=REGIME_LABELS_PL.get(next_regime, ""),
        next_social_monthly=next_social,
        notes=notes,
    )
