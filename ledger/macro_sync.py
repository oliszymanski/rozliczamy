from __future__ import annotations

from decimal import Decimal
import json
from urllib.request import Request, urlopen

from ledger.models import TaxParameters

FINWIRE_INDICATOR_URL = "https://public-api.finwire.pl/v1/macro/indicators/{key}"


def _fetch_latest_value(key: str) -> Decimal | None:
    req = Request(
        FINWIRE_INDICATOR_URL.format(key=key),
        headers={"Accept": "application/json"},
        method="GET",
    )
    try:
        with urlopen(req, timeout=10) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None

    # Handle either direct {"value": ...} or {"history": [{"value": ...}, ...]}
    if isinstance(payload, dict):
        if payload.get("value") is not None:
            return Decimal(str(payload["value"]))
        history = payload.get("history") or payload.get("data") or []
        if history and isinstance(history[-1], dict) and history[-1].get("value") is not None:
            return Decimal(str(history[-1]["value"]))
    return None


def sync_tax_parameters(year: int = 2026) -> TaxParameters:
    min_wage = _fetch_latest_value("placa-minimalna")
    proj_wage = _fetch_latest_value("prognozowane-wynagrodzenie")
    zus_30x = _fetch_latest_value("limit-zus-30-krotnosc")
    tax_free = _fetch_latest_value("kwota-wolna-od-podatku")

    obj, created = TaxParameters.objects.get_or_create(
        year=year,
        defaults={
            "min_wage": min_wage or Decimal("4806.00"),
            "projected_avg_wage": proj_wage or Decimal("9420.00"),
            "zus_30x_limit": zus_30x,
            "tax_free_amount": tax_free or Decimal("30000.00"),
        },
    )
    if not created:
        if min_wage is not None:
            obj.min_wage = min_wage
        if proj_wage is not None:
            obj.projected_avg_wage = proj_wage
        if zus_30x is not None:
            obj.zus_30x_limit = zus_30x
        if tax_free is not None:
            obj.tax_free_amount = tax_free
        obj.save()
    return obj
