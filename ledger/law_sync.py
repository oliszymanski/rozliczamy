from __future__ import annotations

from datetime import date
import json
from urllib.request import Request, urlopen

from ledger.models import LegalChange

KEYWORDS = (
    "podatku dochodowym",
    "podatku od towarów i usług",
    "ryczałt",
    "ubezpieczeń społecznych",
    "krajowy system e-faktur",
    "ksef",
    "ordynacja podatkowa",
)


def _parse_date(val: str | None) -> date | None:
    if not val:
        return None
    try:
        return date.fromisoformat(val[:10])
    except ValueError:
        return None


def sync_legal_changes(year: int | None = None, limit: int = 100) -> int:
    """Pulls recent tax/ZUS/KSeF acts from Sejm ELI API (Dziennik Ustaw)."""
    year = year or date.today().year
    url = f"https://api.sejm.gov.pl/eli/acts/DU/{year}?limit={limit}"
    req = Request(url, headers={"Accept": "application/json"})

    with urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    items = data.get("items") or []
    saved = 0
    for act in items:
        title = str(act.get("title") or "")
        low = title.lower()
        if not any(kw in low for kw in KEYWORDS):
            continue

        eli_id = str(act.get("ELI") or "")
        if not eli_id:
            continue

        _, created = LegalChange.objects.update_or_create(
            eli_id=eli_id,
            defaults={
                "title": title,
                "published_date": _parse_date(act.get("announcementDate")),
                "effective_date": _parse_date(act.get("entryIntoForce")),
                "status": str(act.get("status") or ""),
                "source_url": f"https://dziennikustaw.gov.pl/DU/{year}/{act.get('pos', '')}",
            },
        )
        if created:
            saved += 1
    return saved
