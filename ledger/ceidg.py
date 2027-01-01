from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings

import os
from django.conf import settings

# inside fetch_company_by_nip(), replace the token lookup with:
token = (getattr(settings, "CEIDG_API_TOKEN", "") or os.getenv("CEIDG_API_TOKEN", "")).strip()
if not token:
    raise CeidgError(
        "Brak skonfigurowanego tokenu CEIDG_API_TOKEN w ustawieniach środowiska."
    )

CEIDG_FIRMY_URL = "https://dane.biznes.gov.pl/api/ceidg/v3/firmy"


class CeidgError(Exception):
    """Raised when CEIDG lookup fails or returns invalid data."""


@dataclass(frozen=True)
class CeidgCompanyData:
    nip: str
    company_name: str
    regon: str = ""
    founded_date: date | None = None
    status: str = ""
    address: str = ""
    pkd_main: str = ""
    suggested_zus: str | None = None


def normalize_nip(raw_nip: str) -> str:
    """Strips spaces/dashes and validates a 10-digit Polish NIP checksum."""
    nip = re.sub(r"\D", "", raw_nip or "")
    if len(nip) != 10:
        raise CeidgError("NIP musi składać się z dokładnie 10 cyfr.")

    weights = (6, 5, 7, 2, 3, 4, 5, 6, 7)
    checksum = sum(int(nip[i]) * weights[i] for i in range(9)) % 11
    if checksum != int(nip[9]):
        raise CeidgError("Nieprawidłowa suma kontrolna numeru NIP.")
    return nip


def suggest_zus_regime(founded_date: date | None, today: date | None = None) -> str | None:
    """
    Roughly suggests ZUS regime from the business founding date:
    - First ~6 full calendar months: Ulga na start
    - Next ~24 full calendar months: Preferencyjny ZUS
    - After ~30 months: Duży ZUS
    """
    if not founded_date:
        return None
    today = today or date.today()
    months_active = (today.year - founded_date.year) * 12 + (today.month - founded_date.month)
    # If started on the 1st of a month, that month counts as a full month
    if founded_date.day > 1:
        months_active -= 1

    if months_active < 6:
        return "ulga_na_start"
    if months_active < 30:
        return "preferencyjny"
    return "duzy_zus"


def _format_address(addr: dict | None) -> str:
    if not isinstance(addr, dict):
        return ""
    street_parts = [
        str(addr.get("ulica") or "").strip(),
        str(addr.get("budynek") or "").strip(),
    ]
    lokal = str(addr.get("lokal") or "").strip()
    street = " ".join(p for p in street_parts if p)
    if lokal:
        street = f"{street}/{lokal}" if street else lokal

    city_parts = [
        str(addr.get("kod") or "").strip(),
        str(addr.get("miasto") or "").strip(),
    ]
    city = " ".join(p for p in city_parts if p)
    return ", ".join(p for p in (street, city) if p)


def _get_json(url: str, api_token: str) -> dict:
    req = Request(
        url,
        headers={
            "Authorization": f"Bearer {api_token}",
            "Accept": "application/json",
        },
        method="GET",
    )
    try:
        with urlopen(req, timeout=15) as resp:
            if resp.status == 204:
                raise CeidgError(
                    "Nie znaleziono firmy w CEIDG (CEIDG obejmuje tylko JDG; spółki np. Sp. z o.o. są w KRS)."
                )
            raw = resp.read().decode("utf-8").strip()
            if not raw:
                raise CeidgError("API CEIDG zwróciło pustą odpowiedź dla tego NIP.")
            return json.loads(raw)
    except HTTPError as exc:
        if exc.code == 401:
            raise CeidgError("Token CEIDG jest nieprawidłowy lub wygasł (błąd 401).") from exc
        if exc.code == 429:
            raise CeidgError("Przekroczono limit zapytań do CEIDG. Spróbuj za chwilę.") from exc
        raise CeidgError(f"Błąd odpowiedzi CEIDG (HTTP {exc.code}).") from exc
    except (URLError, TimeoutError) as exc:
        raise CeidgError("Nie udało się połączyć z API CEIDG.") from exc


def _extract_pkd_main(item: dict) -> str:
    pkd_raw = item.get("pkdGlowny")
    if isinstance(pkd_raw, dict):
        return str(pkd_raw.get("kod") or "").strip()
    if isinstance(pkd_raw, str) and pkd_raw.strip():
        return pkd_raw.strip()

    # Fallback if pkdGlowny is omitted and only the pkd list is present
    pkd_list = item.get("pkd")
    if isinstance(pkd_list, list) and pkd_list:
        first = pkd_list[0]
        if isinstance(first, dict):
            return str(first.get("kod") or "").strip()
        return str(first).strip()
    return ""


def fetch_company_by_nip(raw_nip: str, token: str | None = None) -> CeidgCompanyData:
    """Fetches a JDG entry by NIP from CEIDG API v3, including detail link lookup."""
    nip = normalize_nip(raw_nip)
    api_token = (token if token is not None else getattr(settings, "CEIDG_API_TOKEN", "")).strip()
    if not api_token:
        raise CeidgError(
            "Brak skonfigurowanego tokenu CEIDG_API_TOKEN w ustawieniach środowiska."
        )

    payload = _get_json(f"{CEIDG_FIRMY_URL}?nip={nip}", api_token)
    firms = payload.get("firma") or payload.get("firmy") or []
    if not firms:
        raise CeidgError(f"Nie znaleziono działalności JDG dla NIP {nip} w CEIDG.")

    item = firms[0]

    # Follow detail link to retrieve pkdGlowny and full adresDzialalnosci
    detail_url = str(item.get("link") or "").strip()
    if detail_url.startswith("https://dane.biznes.gov.pl/api/ceidg/v3/"):
        try:
            detail_payload = _get_json(detail_url, api_token)
            detail_firma = detail_payload.get("firma")
            if isinstance(detail_firma, list) and detail_firma:
                item = detail_firma[0]
            elif isinstance(detail_firma, dict):
                item = detail_firma
        except CeidgError:
            # Keep summary fields from /v3/firmy if the detail request fails
            pass

    wlasciciel = item.get("wlasciciel") or {}
    company_name = (item.get("nazwa") or "").strip()
    if not company_name:
        company_name = f"{wlasciciel.get('imie', '')} {wlasciciel.get('nazwisko', '')}".strip()

    founded_raw = item.get("dataRozpoczecia")
    founded_dt = None
    if isinstance(founded_raw, str) and len(founded_raw) >= 10:
        try:
            founded_dt = date.fromisoformat(founded_raw[:10])
        except ValueError:
            founded_dt = None

    return CeidgCompanyData(
        nip=nip,
        company_name=company_name,
        regon=str(wlasciciel.get("regon") or item.get("regon") or ""),
        founded_date=founded_dt,
        status=str(item.get("status") or ""),
        address=_format_address(item.get("adresDzialalnosci")) or _format_address(item.get("adresKorespondencyjny")),
        pkd_main=_extract_pkd_main(item),
        suggested_zus=suggest_zus_regime(founded_dt),
    )
