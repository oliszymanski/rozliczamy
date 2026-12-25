from __future__ import annotations

import base64
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
import hashlib
import re
import xml.etree.ElementTree as ET

from django.template.loader import render_to_string
import qrcode
import qrcode.image.svg


@dataclass
class InvoiceLineItem:
    lp: str
    name: str
    unit: str
    quantity: str
    unit_price_net: str
    net_value: str
    vat_rate: str


@dataclass
class PdfInvoiceContext:
    invoice_number: str
    issue_date: str
    currency: str
    seller_name: str
    seller_nip: str
    seller_address: str
    buyer_name: str
    buyer_nip: str
    buyer_address: str
    net_total: Decimal | None
    vat_total: Decimal | None
    gross_total: Decimal
    items: list[InvoiceLineItem] = field(default_factory=list)
    ksef_number: str = ""
    qr_svg: str = ""
    is_ksef_xml: bool = False
    sale_date: str = ""
    due_date: str = ""
    payment_method: str = ""
    bank_account: str = ""
    notes: str = ""


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _find_child(elem: ET.Element | None, name: str) -> ET.Element | None:
    if elem is None:
        return None
    for child in elem:
        if _strip_ns(child.tag) == name:
            return child
    return None


def _find_children(elem: ET.Element | None, name: str) -> list[ET.Element]:
    if elem is None:
        return []
    return [c for c in elem if _strip_ns(c.tag) == name]


def _text(elem: ET.Element | None, *path: str, default: str = "") -> str:
    cur = elem
    for part in path:
        cur = _find_child(cur, part)
        if cur is None:
            return default
    return (cur.text or "").strip() or default


def _to_dec(val: str) -> Decimal:
    cleaned = val.strip().replace(",", ".").replace(" ", "")
    if not cleaned:
        return Decimal("0.00")
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return Decimal("0.00")


def _build_address(party: ET.Element | None) -> str:
    adres = _find_child(party, "Adres")
    l1 = _text(adres, "AdresL1")
    l2 = _text(adres, "AdresL2")
    return ", ".join(part for part in (l1, l2) if part)


def _qr_base_url(env: str) -> str:
    low = (env or "").lower()
    if "test" in low or low == "te":
        return "https://qr-test.ksef.mf.gov.pl/invoice"
    if "demo" in low:
        return "https://qr-demo.ksef.mf.gov.pl/invoice"
    return "https://qr.ksef.mf.gov.pl/invoice"


def build_ksef_qr_svg(
    env: str,
    seller_nip: str,
    issue_date_iso: str,
    xml_bytes: bytes,
) -> str:
    """Builds inline SVG for KSeF KOD I: /invoice/{NIP}/{DD-MM-YYYY}/{sha256_base64url}."""
    nip_clean = re.sub(r"\D", "", seller_nip or "")
    try:
        dt_fmt = date.fromisoformat(issue_date_iso[:10]).strftime("%d-%m-%Y")
    except ValueError:
        return ""
    digest = hashlib.sha256(xml_bytes).digest()
    hash_b64url = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    url = f"{_qr_base_url(env)}/{nip_clean}/{dt_fmt}/{hash_b64url}"

    qr = qrcode.QRCode(
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=4,
        border=1,
    )
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(image_factory=qrcode.image.svg.SvgPathImage)
    return img.to_string(encoding="unicode")


def extract_amounts_from_fa_xml(xml_str: str) -> tuple[Decimal | None, Decimal | None, Decimal]:
    """Extracts (net_total, vat_total, gross_total) from FA(2)/FA(3) XML."""
    root = ET.fromstring(xml_str.encode("utf-8"))
    fa = _find_child(root, "Fa")
    gross = _to_dec(_text(fa, "P_15"))

    # Sum P_13_* (net buckets) and P_14_* (VAT buckets) when present
    net_sum = Decimal("0.00")
    vat_sum = Decimal("0.00")
    found_net = False
    found_vat = False
    if fa is not None:
        for child in fa:
            tag = _strip_ns(child.tag)
            if tag.startswith("P_13_") and (child.text or "").strip():
                net_sum += _to_dec(child.text)
                found_net = True
            elif tag.startswith("P_14_") and not tag.endswith("W") and (child.text or "").strip():
                vat_sum += _to_dec(child.text)
                found_vat = True

    return (net_sum if found_net else None, vat_sum if found_vat else None, gross)



PAYMENT_METHOD_MAP = {
    "1": "Gotówka",
    "2": "Karta",
    "3": "Bon",
    "4": "Czek",
    "5": "Kredyt",
    "6": "Przelew",
    "7": "Płatność mobilna",
}

def parse_fa_xml_to_context(xml_str: str, ksef_number: str, env: str) -> PdfInvoiceContext:
    """Parses FA(2)/FA(3) XML into template-ready invoice fields + KOD I QR."""
    xml_bytes = xml_str.encode("utf-8")
    root = ET.fromstring(xml_bytes)

    p1 = _find_child(root, "Podmiot1")
    p2 = _find_child(root, "Podmiot2")
    fa = _find_child(root, "Fa")

    seller_nip = _text(p1, "DaneIdentyfikacyjne", "NIP")
    issue_iso = _text(fa, "P_1")
    currency = _text(fa, "KodWaluty", default="PLN")
    net_total, vat_total, gross_total = extract_amounts_from_fa_xml(xml_str)
    sale_date = _text(fa, "P_6")
    platnosc = _find_child(fa, "Platnosc")
    due_date = _text(platnosc, "TerminPlatnosci", "Termin")
    payment_code = _text(platnosc, "FormaPlatnosci")
    payment_method = PAYMENT_METHOD_MAP.get(payment_code, _text(platnosc, "OpisPlatnosci"))
    bank_account = _text(platnosc, "RachunekBankowy", "NrRB")

    items: list[InvoiceLineItem] = []
    for row in _find_children(fa, "FaWiersz"):
        items.append(
            InvoiceLineItem(
                lp=_text(row, "NrWierszaFa"),
                name=_text(row, "P_7", default="—"),
                unit=_text(row, "P_8A", default="szt."),
                quantity=_text(row, "P_8B", default="1"),
                unit_price_net=_text(row, "P_9A", default=_text(row, "P_9B", default="—")),
                net_value=_text(row, "P_11", default="—"),
                vat_rate=_text(row, "P_12", default="—"),
            )
        )

    qr_svg = build_ksef_qr_svg(env, seller_nip, issue_iso, xml_bytes) if ksef_number else ""

    return PdfInvoiceContext(
        invoice_number=_text(fa, "P_2", default="—"),
        issue_date=issue_iso,
        currency=currency,
        seller_name=_text(p1, "DaneIdentyfikacyjne", "Nazwa", default="—"),
        seller_nip=seller_nip,
        seller_address=_build_address(p1),
        buyer_name=_text(p2, "DaneIdentyfikacyjne", "Nazwa", default="—"),
        buyer_nip=_text(p2, "DaneIdentyfikacyjne", "NIP"),
        buyer_address=_build_address(p2),
        net_total=net_total,
        vat_total=vat_total,
        gross_total=gross_total,
        items=items,
        ksef_number=ksef_number,
        qr_svg=qr_svg,
        is_ksef_xml=True,
        sale_date=sale_date,
        due_date=due_date,
        payment_method=payment_method,
        bank_account=bank_account,
    )


def render_invoice_pdf_bytes(ctx: PdfInvoiceContext) -> bytes:
    """Renders the invoice context into a PDF byte string via WeasyPrint."""
    from weasyprint import HTML

    html_str = render_to_string("ledger/invoice_pdf.html", {"inv": ctx})
    # No base_url passed, keeping external URL fetching closed
    return HTML(string=html_str).write_pdf()
