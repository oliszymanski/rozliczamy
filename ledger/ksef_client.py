from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding

KSEF_BASE_URLS = {
    "test": "https://api-test.ksef.mf.gov.pl/v2",
    "demo": "https://api-demo.ksef.mf.gov.pl/v2",
    "prod": "https://api.ksef.mf.gov.pl/v2",
}

def fetch_invoice_xml(
    env: str,
    nip: str,
    ksef_token: str,
    ksef_number: str,
) -> str:
    """Downloads a single FA(2)/FA(3) invoice XML from KSeF 2.0 by its KSeF number."""
    # Replace `_get_access_token` with the exact auth helper function name in your ksef_client.py
    access_token = authenticate_ksef_token(env, nip, ksef_token)
    base_url = KSEF_BASE_URLS.get(env, KSEF_BASE_URLS["prod"])
    url = f"{base_url}/invoices/ksef/{ksef_number}"

    req = Request(
        url,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/xml",
        },
        method="GET",
    )

    try:
        with urlopen(req, timeout=20) as resp:
            return resp.read().decode("utf-8")
    except Exception as exc:
        raise KsefError(f"Nie udało się pobrać XML faktury {ksef_number}: {exc}") from exc

class KsefError(Exception):
    """Raised when KSeF 2.0 authentication or invoice querying fails."""


@dataclass(frozen=True)
class KsefInvoiceMeta:
    ksef_number: str
    invoice_number: str
    issue_date: str
    counterparty_name: str
    counterparty_nip: str
    gross_amount: str


def _base_url(env: str) -> str:
    return KSEF_BASE_URLS.get(env, KSEF_BASE_URLS["prod"])


def _request_json(
    url: str,
    method: str = "GET",
    payload: dict | None = None,
    bearer_token: str | None = None,
    timeout: int = 15,
) -> dict:
    headers = {"Accept": "application/json"}
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    if bearer_token:
        headers["Authorization"] = f"Bearer {bearer_token}"

    req = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        if exc.code == 401:
            raise KsefError("Token KSeF jest nieprawidłowy lub wygasł (HTTP 401).") from exc
        if exc.code == 403:
            raise KsefError("Brak uprawnień KSeF (np. InvoiceRead) dla tego tokenu (HTTP 403).") from exc
        if exc.code == 429:
            raise KsefError("Przekroczono limit zapytań KSeF (HTTP 429). Spróbuj za chwilę.") from exc
        raise KsefError(f"Błąd KSeF (HTTP {exc.code}): {body[:300]}") from exc
    except (URLError, TimeoutError) as exc:
        raise KsefError("Nie udało się połączyć z API KSeF.") from exc


def _get_token_encryption_key(base_url: str):
    """Fetches KSeF's current RSA public key used for KsefTokenEncryption."""
    certs = _request_json(f"{base_url}/security/public-key-certificates")
    if not isinstance(certs, list):
        raise KsefError("Nieoczekiwany format listy certyfikatów KSeF.")

    selected = None
    for entry in certs:
        usages = entry.get("usage") or []
        if "KsefTokenEncryption" in usages:
            selected = entry
            break
    if not selected and certs:
        selected = certs[0]
    if not selected or not selected.get("certificate"):
        raise KsefError("Nie znaleziono certyfikatu publicznego do szyfrowania tokenu KSeF.")

    cert_der = base64.b64decode(selected["certificate"])
    cert = x509.load_der_x509_certificate(cert_der)
    return cert.public_key()


def authenticate_ksef_token(env: str, nip: str, ksef_token: str) -> str:
    """
    Performs the KSeF 2.0 token handshake and returns a short-lived JWT accessToken:
    1. POST /auth/challenge
    2. Encrypt "{token}|{timestampMs}" with RSA-OAEP (SHA-256)
    3. POST /auth/ksef-token
    4. Poll GET /auth/{referenceNumber} until status 200
    5. POST /auth/token/redeem
    """
    base = _base_url(env)
    clean_nip = "".join(ch for ch in (nip or "") if ch.isdigit())
    if len(clean_nip) != 10:
        raise KsefError("Uzupełnij poprawny 10-cyfrowy NIP w profilu przed synchronizacją KSeF.")

    # 1. Challenge
    ch = _request_json(f"{base}/auth/challenge", method="POST", payload={})
    challenge = ch.get("challenge")
    timestamp_ms = ch.get("timestampMs")
    if not challenge or timestamp_ms is None:
        raise KsefError("Brak pola challenge lub timestampMs w odpowiedzi KSeF.")

    # 2. Encrypt "{token}|{timestampMs}"
    pub_key = _get_token_encryption_key(base)
    plaintext = f"{ksef_token.strip()}|{timestamp_ms}".encode("utf-8")
    encrypted = pub_key.encrypt(
        plaintext,
        padding.OAEP(
            mgf=padding.MGF1(algorithm=hashes.SHA256()),
            algorithm=hashes.SHA256(),
            label=None,
        ),
    )
    encrypted_b64 = base64.b64encode(encrypted).decode("ascii")

    # 3. Submit token auth request
    auth_resp = _request_json(
        f"{base}/auth/ksef-token",
        method="POST",
        payload={
            "challenge": challenge,
            "contextIdentifier": {"type": "Nip", "value": clean_nip},
            "encryptedToken": encrypted_b64,
        },
    )
    ref_no = auth_resp.get("referenceNumber")
    auth_token_obj = auth_resp.get("authenticationToken") or {}
    auth_token = auth_token_obj.get("token") if isinstance(auth_token_obj, dict) else auth_token_obj
    if not ref_no or not auth_token:
        raise KsefError("Nie otrzymano authenticationToken / referenceNumber z KSeF.")

    # 4. Poll authentication status
    status_code = None
    for _ in range(10):
        st = _request_json(f"{base}/auth/{ref_no}", bearer_token=auth_token)
        status_obj = st.get("status") or {}
        status_code = status_obj.get("code")
        if status_code == 200:
            break
        if status_code and status_code >= 400:
            desc = status_obj.get("description") or "Błąd uwierzytelniania"
            raise KsefError(f"Uwierzytelnianie KSeF odrzucone ({status_code}): {desc}")
        time.sleep(1.0)

    if status_code != 200:
        raise KsefError("Przekroczono czas oczekiwania na uwierzytelnienie w KSeF.")

    # 5. Redeem accessToken
    redeem = _request_json(
        f"{base}/auth/token/redeem",
        method="POST",
        payload={},
        bearer_token=auth_token,
    )
    access_obj = redeem.get("accessToken") or {}
    access_token = access_obj.get("token") if isinstance(access_obj, dict) else access_obj
    if not access_token:
        raise KsefError("Nie otrzymano accessToken z /auth/token/redeem.")
    return access_token


def _parse_invoice_meta(item: dict, subject_type: str) -> dict:
    # For Subject1 (sales), counterparty is buyer; for Subject2 (purchases), seller.
    party = item.get("buyer") if subject_type == "Subject1" else item.get("seller")
    party = party if isinstance(party, dict) else {}
    identifier = party.get("identifier") if isinstance(party.get("identifier"), dict) else {}

    return {
        "ksef_number": str(item.get("ksefNumber") or ""),
        "invoice_number": str(item.get("invoiceNumber") or ""),
        "issue_date": str(item.get("issueDate") or "")[:10],
        "counterparty_name": str(party.get("name") or "—"),
        "counterparty_nip": str(identifier.get("value") or ""),
        "gross_amount": str(item.get("grossAmount") or "0.00"),
    }


def fetch_invoices_metadata(
    env: str,
    access_token: str,
    subject_type: str,
    days_back: int = 89,
) -> list[dict]:
    """
    Queries POST /v2/invoices/query/metadata for Subject1 (issued) or Subject2 (received).
    KSeF limits dateRange to max 3 months.
    """
    base = _base_url(env)
    now = datetime.now(timezone.utc)
    dt_from = now - timedelta(days=min(days_back, 89))

    body = {
        "subjectType": subject_type,
        "dateRange": {
            "dateType": "Invoicing",
            "from": dt_from.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "to": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
    }
    resp = _request_json(
        f"{base}/invoices/query/metadata?pageSize=50&pageOffset=0",
        method="POST",
        payload=body,
        bearer_token=access_token,
    )
    items = resp.get("invoices") or []
    return [_parse_invoice_meta(inv, subject_type) for inv in items if isinstance(inv, dict)]


def sync_all_invoices(env: str, nip: str, ksef_token: str) -> tuple[list[dict], list[dict]]:
    """Authenticates and returns (issued_subject1, received_subject2) invoice metadata."""
    access_token = authenticate_ksef_token(env=env, nip=nip, ksef_token=ksef_token)
    issued = fetch_invoices_metadata(env, access_token, subject_type="Subject1")
    received = fetch_invoices_metadata(env, access_token, subject_type="Subject2")
    return issued, received
