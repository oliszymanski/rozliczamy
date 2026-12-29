from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import re
import xml.etree.ElementTree as ET

FA3_NS = "http://crd.gov.pl/wzor/2025/06/25/13775/"


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value or "")


def _fmt_dec(val: Decimal) -> str:
    return f"{Decimal(str(val)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}"


def _fmt_qty(val: str | Decimal) -> str:
    d = Decimal(str(val)).normalize()
    return format(d, "f")


def _sub(parent: ET.Element, tag: str, text: str | None = None, **attrs) -> ET.Element:
    el = ET.SubElement(parent, tag, attrs)
    if text is not None:
        el.text = str(text)
    return el


def _split_vat_rate(raw_rate: str) -> str:
    """Normalizes '23%' / '23' / 'zw' / 'np' into FA(3) P_12 values."""
    r = (raw_rate or "23").strip().lower().replace("%", "")
    if r in ("23", "22", "8", "7", "5", "4", "3", "0", "zw", "np", "oo"):
        return r
    return "23"


def build_fa3_xml(profile, invoice, ksef_extra: dict | None = None) -> str:
    """Builds a KSeF 2.0 FA(3) XML invoice from TaxProfile and Invoice."""
    extra = ksef_extra or {}
    root = ET.Element("Faktura", {"xmlns": FA3_NS})

    # 1. Naglowek
    naglowek = _sub(root, "Naglowek")
    _sub(naglowek, "KodFormularza", "FA", kodSystemowy="FA (3)", wersjaSchemy="1-0E")
    _sub(naglowek, "WariantFormularza", "3")
    _sub(naglowek, "DataWytworzeniaFa", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    _sub(naglowek, "SystemInfo", "Rozliczamy")

    # 2. Podmiot1 (Sprzedawca)
    seller_nip = _digits(profile.nip)
    podmiot1 = _sub(root, "Podmiot1")
    dane1 = _sub(podmiot1, "DaneIdentyfikacyjne")
    _sub(dane1, "NIP", seller_nip)
    _sub(dane1, "Nazwa", (profile.company_name or "—").strip()[:256])

    adres1 = _sub(podmiot1, "Adres")
    _sub(adres1, "KodKraju", "PL")
    _sub(adres1, "AdresL1", (profile.business_address or "Polska").strip()[:512])

    # 3. Podmiot2 (Nabywca)
    buyer_nip = _digits(invoice.client_nip)
    podmiot2 = _sub(root, "Podmiot2")
    dane2 = _sub(podmiot2, "DaneIdentyfikacyjne")
    if len(buyer_nip) == 10:
        _sub(dane2, "NIP", buyer_nip)
    else:
        _sub(dane2, "BrakID", "1")
    _sub(dane2, "Nazwa", (invoice.client_name or "—").strip()[:256])

    adres2 = _sub(podmiot2, "Adres")
    _sub(adres2, "KodKraju", "PL")
    _sub(adres2, "AdresL1", (invoice.client_address or "Polska").strip()[:512])

    # Optional correspondence address (AdresKoresp)
    corresp_addr = (extra.get("corresp_address") or getattr(invoice, "client_correspondence_address", "") or "").strip()
    if corresp_addr:
        ak = _sub(podmiot2, "AdresKoresp")
        _sub(ak, "KodKraju", "PL")
        _sub(ak, "AdresL1", corresp_addr[:512])

    # Optional contact info (DaneKontaktowe)
    buyer_email = (extra.get("email") or getattr(invoice, "client_email", "") or "").strip()
    buyer_phone = (extra.get("phone") or getattr(invoice, "client_phone", "") or "").strip()
    if buyer_email or buyer_phone:
        dk = _sub(podmiot2, "DaneKontaktowe")
        if buyer_email:
            _sub(dk, "Email", buyer_email[:255])
        if buyer_phone:
            _sub(dk, "Telefon", buyer_phone[:16])

    # Optional client number (NrKlienta)
    client_no = (extra.get("client_number") or getattr(invoice, "client_number", "") or "").strip()
    if client_no:
        _sub(podmiot2, "NrKlienta", client_no[:256])

    # Mandatory in FA(3): JST (1 = tak, 2 = nie) & GV (1 = tak, 2 = nie)
    is_jst = "1" if str(extra.get("is_jst", getattr(invoice, "client_is_jst", "2"))) in ("1", "True", "true") else "2"
    is_gv = "1" if str(extra.get("is_gv", getattr(invoice, "client_is_gv", "2"))) in ("1", "True", "true") else "2"
    _sub(podmiot2, "JST", is_jst)
    _sub(podmiot2, "GV", is_gv)

    # 4. Fa
    fa = _sub(root, "Fa")
    _sub(fa, "KodWaluty", (invoice.currency or "PLN").upper())
    _sub(fa, "P_1", invoice.issue_date.strftime("%Y-%m-%d"))
    _sub(fa, "P_2", invoice.number.strip()[:256])
    if invoice.sale_date:
        _sub(fa, "P_6", invoice.sale_date.strftime("%Y-%m-%d"))

    rows = invoice.line_items or [
        {
            "lp": "1",
            "name": "Usługa",
            "unit": "usł.",
            "quantity": "1",
            "unit_price_net": str(invoice.net_amount),
            "net_value": str(invoice.net_amount),
            "vat_rate": "23%" if invoice.vat_amount > 0 else "zw",
        }
    ]

    net_23 = vat_23 = Decimal("0.00")
    net_8 = vat_8 = Decimal("0.00")
    net_5 = vat_5 = Decimal("0.00")
    net_0 = net_zw = net_np = Decimal("0.00")

    for row in rows:
        net_val = Decimal(str(row.get("net_value", "0.00")))
        rate = _split_vat_rate(str(row.get("vat_rate", "23")))
        if rate in ("23", "22"):
            net_23 += net_val
            vat_23 += (net_val * Decimal("0.23")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        elif rate in ("8", "7"):
            net_8 += net_val
            vat_8 += (net_val * Decimal("0.08")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        elif rate == "5":
            net_5 += net_val
            vat_5 += (net_val * Decimal("0.05")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        elif rate == "0":
            net_0 += net_val
        elif rate == "np":
            net_np += net_val
        else:
            net_zw += net_val

    if net_23:
        _sub(fa, "P_13_1", _fmt_dec(net_23))
        _sub(fa, "P_14_1", _fmt_dec(vat_23))
    if net_8:
        _sub(fa, "P_13_2", _fmt_dec(net_8))
        _sub(fa, "P_14_2", _fmt_dec(vat_8))
    if net_5:
        _sub(fa, "P_13_3", _fmt_dec(net_5))
        _sub(fa, "P_14_3", _fmt_dec(vat_5))
    if net_0:
        _sub(fa, "P_13_6_1", _fmt_dec(net_0))
    if net_zw:
        _sub(fa, "P_13_7", _fmt_dec(net_zw))
    if net_np:
        _sub(fa, "P_13_8", _fmt_dec(net_np))

    gross_total = Decimal(str(invoice.gross_amount))
    _sub(fa, "P_15", _fmt_dec(gross_total))

    # Adnotacje
    adn = _sub(fa, "Adnotacje")
    _sub(adn, "P_16", "2")
    _sub(adn, "P_17", "2")
    _sub(adn, "P_18", "2")
    _sub(adn, "P_18A", "2")
    zwolnienie = _sub(adn, "Zwolnienie")
    _sub(zwolnienie, "P_19N", "1")
    nowe_srodki = _sub(adn, "NoweSrodkiTransportu")
    _sub(nowe_srodki, "P_22N", "1")
    _sub(adn, "P_23", "2")
    pmarzy = _sub(adn, "PMarzy")
    _sub(pmarzy, "P_PMarzyN", "1")

    _sub(fa, "RodzajFaktury", "VAT")

    # Line items (FaWiersz)
    for idx, row in enumerate(rows, start=1):
        w = _sub(fa, "FaWiersz")
        _sub(w, "NrWierszaFa", str(row.get("lp") or idx))
        _sub(w, "P_7", str(row.get("name") or "Usługa")[:256])
        _sub(w, "P_8A", str(row.get("unit") or "usł.")[:16])
        _sub(w, "P_8B", _fmt_qty(row.get("quantity") or "1"))
        _sub(w, "P_9A", _fmt_dec(Decimal(str(row.get("unit_price_net") or "0.00"))))
        _sub(w, "P_11", _fmt_dec(Decimal(str(row.get("net_value") or "0.00"))))
        _sub(w, "P_12", _split_vat_rate(str(row.get("vat_rate") or "23")))

    # Payment block
    if invoice.due_date or invoice.payment_method or invoice.bank_account:
        plat = _sub(fa, "Platnosc")
        if invoice.due_date:
            termin = _sub(plat, "TerminPlatnosci")
            _sub(termin, "Termin", invoice.due_date.strftime("%Y-%m-%d"))

        pay_map = {
            "Gotówka": "1",
            "Karta": "2",
            "Przelew": "6",
            "Płatność mobilna": "7",
        }
        _sub(plat, "FormaPlatnosci", pay_map.get(invoice.payment_method, "6"))

        clean_iban = re.sub(r"\s+", "", (invoice.bank_account or "").upper())
        if clean_iban.startswith("PL"):
            clean_iban = clean_iban[2:]
        if len(clean_iban) == 26 and clean_iban.isdigit():
            rb = _sub(plat, "RachunekBankowy")
            _sub(rb, "NrRB", clean_iban)

    xml_bytes = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    return xml_bytes.decode("utf-8")
