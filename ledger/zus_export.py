from __future__ import annotations

from datetime import date
from decimal import Decimal
import xml.etree.ElementTree as ET


def _fmt(val: Decimal | float | int) -> str:
    return f"{Decimal(str(val)):.2f}"


def build_zus_dra_xml(
    nip: str,
    regon: str,
    company_name: str,
    year: int,
    month: int,
    social_zus: Decimal,
    health_zus: Decimal,
    deadline_code: str = "6",  # "6" = JDG (do 20.), "3" = spółka/pracodawca (do 15.)
    seq_no: str = "01",
) -> bytes:
    """Builds a KEDU-style XML draft for ZUS DRA ready to map to official ePłatnik XSD."""
    root = ET.Element("KEDU", attrib={"wersja": "5.3", "typ": "DRA"})
    header = ET.SubElement(root, "Naglowek")
    ET.SubElement(header, "KodTerminu").text = deadline_code
    ET.SubElement(header, "Identyfikator").text = f"{seq_no}{month:02d}{year}"
    ET.SubElement(header, "DataUtworzenia").text = date.today().isoformat()

    payer = ET.SubElement(root, "Platnik")
    ET.SubElement(payer, "NIP").text = nip
    ET.SubElement(payer, "REGON").text = regon
    ET.SubElement(payer, "Nazwa").text = company_name

    totals = ET.SubElement(root, "ZestawienieSkladek")
    ET.SubElement(totals, "SkladkiSpoleczne").text = _fmt(social_zus)
    ET.SubElement(totals, "SkladkaZdrowotna").text = _fmt(health_zus)
    ET.SubElement(totals, "DoZaplatyRazem").text = _fmt(social_zus + health_zus)

    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def build_zus_zza_xml(
    nip: str,
    regon: str,
    company_name: str,
    founded_date: date | None,
    insurance_title_code: str = "054000",  # e.g. 054000 Ulga na start / 057000 Preferencyjny
) -> bytes:
    """Builds a draft ZUS ZZA registration XML."""
    root = ET.Element("KEDU", attrib={"wersja": "5.3", "typ": "ZZA"})
    payer = ET.SubElement(root, "Platnik")
    ET.SubElement(payer, "NIP").text = nip
    ET.SubElement(payer, "REGON").text = regon
    ET.SubElement(payer, "Nazwa").text = company_name

    reg = ET.SubElement(root, "Zgloszenie")
    ET.SubElement(reg, "KodTytuluUbezpieczenia").text = insurance_title_code
    ET.SubElement(reg, "DataPowstaniaObowiazku").text = (
        founded_date.isoformat() if founded_date else date.today().isoformat()
    )

    return ET.tostring(root, encoding="utf-8", xml_declaration=True)
