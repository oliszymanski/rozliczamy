from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ledger.ceidg import CeidgError, fetch_company_by_nip

VAT_LIST_URL = "https://wykazpodatnikowvat.mf.gov.pl/api/search/nip"
KRS_API_URL = "https://api-krs.ms.gov.pl/api/krs/OdpisAktualny"


class CompanyLookupError(Exception):
    """Raised when a NIP cannot be found in CEIDG or the VAT/KRS registries."""


@dataclass(frozen=True)
class CompanyData:
    nip: str
    company_name: str
    address: str
    regon: str = ""
    krs: str = ""
    founded_date: date | None = None
    pkd_main: str = ""
    status: str = ""
    source: str = ""  # "ceidg" | "vat_list" | "krs"
    bank_account: str = ""
    suggested_zus: str = ""


def _clean_nip(raw_nip: str) -> str:
    nip = re.sub(r"\D", "", raw_nip or "")
    if len(nip) != 10:
        raise CompanyLookupError("NIP musi składać się z dokładnie 10 cyfr.")
    return nip


def _fetch_json(url: str, timeout: int = 12) -> dict | None:
    req = Request(url, headers={"Accept": "application/json"}, method="GET")
    try:
        with urlopen(req, timeout=timeout) as resp:
            if resp.status == 204:
                return None
            raw = resp.read().decode("utf-8").strip()
            return json.loads(raw) if raw else None
    except HTTPError as exc:
        if exc.code in (400, 404):
            return None
        if exc.code == 429:
            raise CompanyLookupError("Przekroczono limit zapytań do rejestru. Spróbuj za chwilę.") from exc
        raise CompanyLookupError(f"Błąd rejestru (HTTP {exc.code}).") from exc
    except (URLError, TimeoutError) as exc:
        raise CompanyLookupError("Nie udało się połączyć z rejestrem publicznym.") from exc


def _enrich_from_krs(krs_number: str) -> tuple[str, date | None]:
    """Optional enrichment from Open API KRS: returns (pkd_main, registration_date)."""
    krs = re.sub(r"\D", "", krs_number or "").zfill(10)
    if len(krs) != 10 or krs == "0000000000":
        return "", None

    data = _fetch_json(f"{KRS_API_URL}/{krs}?rejestr=P&format=json")
    if not isinstance(data, dict):
        return "", None

    odpis = data.get("odpis") or {}
    naglowek = odpis.get("naglowekA") or {}
    dane = odpis.get("dane") or {}

    reg_date: date | None = None
    raw_reg = naglowek.get("dataRejestracjiWKRS") or ""
    if raw_reg:
        # Format from KRS is typically "DD.MM.YYYY" or "YYYY-MM-DD"
        try:
            if "." in raw_reg:
                d, m, y = raw_reg.split(".")[:3]
                reg_date = date(int(y), int(m), int(d))
            else:
                reg_date = date.fromisoformat(raw_reg[:10])
        except ValueError:
            reg_date = None

    pkd_main = ""
    dzial3 = dane.get("dzial3") or {}
    pkd_list = (dzial3.get("przedmiotDzialalnosci") or {}).get("przedmiotPrzewazajacejDzialalnosci") or []
    if pkd_list and isinstance(pkd_list, list):
        item = pkd_list[0]
        parts = [item.get("kodDzial"), item.get("kodKlasa"), item.get("kodPodklasa")]
        pkd_main = ".".join(p for p in parts if p)

    return pkd_main, reg_date


def fetch_company_unified(raw_nip: str) -> CompanyData:
    """
    Looks up a Polish company by NIP:
    1. CEIDG (sole proprietors / JDG)
    2. Biała Lista VAT (Sp. z o.o. and VAT-registered JDG)
    3. Open API KRS (enriches PKD & registration date if KRS number is present)
    """
    nip = _clean_nip(raw_nip)

    # 1. Try CEIDG first
    try:
        ceidg = fetch_company_by_nip(nip)
        return CompanyData(
            nip=ceidg.nip,
            company_name=ceidg.company_name or "",
            address=ceidg.address or "",
            regon=ceidg.regon or "",
            founded_date=ceidg.founded_date,
            pkd_main=ceidg.pkd_main or "",
            status=ceidg.status or "",
            source="ceidg",
            suggested_zus=ceidg.suggested_zus or "",
        )
    except CeidgError:
        pass  # Fall through to Biała Lista VAT (covers Sp. z o.o. / KRS)

    # 2. Fallback: Biała Lista VAT (Ministerstwo Finansów)
    today_iso = date.today().isoformat()
    payload = _fetch_json(f"{VAT_LIST_URL}/{nip}?date={today_iso}")
    subject = ((payload or {}).get("result") or {}).get("subject")
    if not subject:
        raise CompanyLookupError(
            f"Nie znaleziono firmy dla NIP {nip} ani w CEIDG, ani na Białej Liście VAT."
        )

    krs = str(subject.get("krs") or "").strip()
    address = str(
        subject.get("workingAddress") or subject.get("residenceAddress") or ""
    ).strip()
    accounts = subject.get("accountNumbers") or []
    bank_account = str(accounts[0]) if accounts else ""
    status_vat = str(subject.get("statusVat") or "").strip()

    # 3. Optional KRS enrichment (PKD & registration date)
    pkd_main = ""
    reg_date = None
    source = "vat_list"
    if krs:
        try:
            pkd_main, reg_date = _enrich_from_krs(krs)
            if pkd_main or reg_date:
                source = "krs"
        except CompanyLookupError:
            pass  # Still return the valid Biała Lista data

    return CompanyData(
        nip=str(subject.get("nip") or nip),
        company_name=str(subject.get("name") or "").strip(),
        address=address,
        regon=str(subject.get("regon") or "").strip(),
        krs=krs,
        founded_date=reg_date,
        pkd_main=pkd_main,
        status=f"VAT: {status_vat}" if status_vat else "",
        source=source,
        bank_account=bank_account,
    )
