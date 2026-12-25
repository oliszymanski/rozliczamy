from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta


@dataclass(frozen=True)
class TaxDeadline:
    due_date: date
    original_date: date
    title: str
    category: str       # "zus" | "pit" | "annual"
    description: str
    is_shifted: bool
    days_left: int


def _easter_sunday(year: int) -> date:
    """Computes Easter Sunday (Anonymous Gregorian algorithm)."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def polish_holidays(year: int) -> set[date]:
    easter = _easter_sunday(year)
    return {
        date(year, 1, 1),                # Nowy Rok
        date(year, 1, 6),                # Trzech Króli
        easter,                          # Wielkanoc
        easter + timedelta(days=1),      # Poniedziałek Wielkanocny
        date(year, 5, 1),                # Święto Pracy
        date(year, 5, 3),                # Święto Konstytucji 3 Maja
        easter + timedelta(days=49),     # Zielone Świątki
        easter + timedelta(days=60),     # Boże Ciało
        date(year, 8, 15),               # Wniebowzięcie NMP
        date(year, 11, 1),               # Wszystkich Świętych
        date(year, 11, 11),              # Święto Niepodległości
        date(year, 12, 24),              # Wigilia (dzień wolny od 2025 r.)
        date(year, 12, 25),              # Boże Narodzenie
        date(year, 12, 26),              # Drugi dzień Bożego Narodzenia
    }


def next_business_day(d: date) -> tuple[date, bool]:
    """Shifts Saturday, Sunday, or Polish public holiday to the next business day."""
    holidays_cache: dict[int, set[date]] = {}
    current = d
    while True:
        if current.year not in holidays_cache:
            holidays_cache[current.year] = polish_holidays(current.year)
        if current.weekday() < 5 and current not in holidays_cache[current.year]:
            return current, (current != d)
        current += timedelta(days=1)


def _add_months(year: int, month: int, delta: int) -> tuple[int, int]:
    total = (year * 12 + (month - 1)) + delta
    return total // 12, (total % 12) + 1


def build_payment_calendar(
    settlement_period: str = "monthly",
    tax_form: str = "ryczalt",
    today: date | None = None,
    months_ahead: int = 4,
) -> list[TaxDeadline]:
    """Returns sorted upcoming ZUS, PIT/ryczałt, and annual deadlines."""
    today = today or date.today()
    items: list[TaxDeadline] = []

    pit_label = {
        "ryczalt": "Ryczałt",
        "liniowy": "PIT liniowy",
        "skala": "PIT skala",
    }.get(tax_form, "PIT / Ryczałt")

    for offset in range(0, months_ahead + 1):
        y, m = _add_months(today.year, today.month, offset)
        orig_20 = date(y, m, 20)
        due_20, shifted_20 = next_business_day(orig_20)

        prev_y, prev_m = _add_months(y, m, -1)
        period_str = f"{prev_m:02d}/{prev_y}"

        if due_20 >= today:
            # 1. ZUS (always monthly for JDG)
            items.append(TaxDeadline(
                due_date=due_20,
                original_date=orig_20,
                title=f"ZUS DRA + składki za {period_str}",
                category="zus",
                description="Miesięczna deklaracja i wpłata składek ZUS (społeczne + zdrowotna).",
                is_shifted=shifted_20,
                days_left=(due_20 - today).days,
            ))

            # 2. PIT / Ryczałt (monthly or quarterly)
            if settlement_period == "quarterly":
                quarter_due_months = {4: "Q1", 7: "Q2", 10: "Q3", 1: "Q4"}
                if m in quarter_due_months:
                    q_label = quarter_due_months[m]
                    q_year = prev_y if m == 1 else y
                    items.append(TaxDeadline(
                        due_date=due_20,
                        original_date=orig_20,
                        title=f"{pit_label} za {q_label} {q_year}",
                        category="pit",
                        description=f"Kwartalna wpłata podatku do US ({q_label} {q_year}).",
                        is_shifted=shifted_20,
                        days_left=(due_20 - today).days,
                    ))
            else:
                items.append(TaxDeadline(
                    due_date=due_20,
                    original_date=orig_20,
                    title=f"{pit_label} za {period_str}",
                    category="pit",
                    description=f"Miesięczna zaliczka / ryczałt do US za {period_str}.",
                    is_shifted=shifted_20,
                    days_left=(due_20 - today).days,
                ))

        # 3. Annual milestones
        if m == 4:
            orig_apr = date(y, 4, 30)
            due_apr, shifted_apr = next_business_day(orig_apr)
            if due_apr >= today:
                items.append(TaxDeadline(
                    due_date=due_apr,
                    original_date=orig_apr,
                    title=f"Zeznanie roczne PIT za {y - 1}",
                    category="annual",
                    description="Złożenie PIT-28 / PIT-36 / PIT-36L i dopłata podatku.",
                    is_shifted=shifted_apr,
                    days_left=(due_apr - today).days,
                ))

        if m == 5:
            if due_20 >= today:
                items.append(TaxDeadline(
                    due_date=due_20,
                    original_date=orig_20,
                    title=f"Roczne rozliczenie składki zdrowotnej za {y - 1}",
                    category="annual",
                    description="W ramach ZUS DRA za kwiecień (dopłata lub wniosek o zwrot).",
                    is_shifted=shifted_20,
                    days_left=(due_20 - today).days,
                ))

    items.sort(key=lambda d: (d.due_date, d.category))
    return items
