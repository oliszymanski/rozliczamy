from __future__ import annotations

import re


def is_valid_pl_nip(raw_nip: str) -> bool:
    """Validates a 10-digit Polish NIP using official mod-11 weights."""
    nip = re.sub(r"\D", "", raw_nip or "")
    if len(nip) != 10:
        return False
    weights = (6, 5, 7, 2, 3, 4, 5, 6, 7)
    checksum = sum(int(d) * w for d, w in zip(nip[:9], weights)) % 11
    return checksum == int(nip[9])


def normalize_and_validate_pl_nrb(raw: str) -> str:
    """
    Validates a Polish 26-digit NRB/IBAN account (accepts spaces and optional 'PL').
    Returns formatted 'XX XXXX XXXX XXXX XXXX XXXX XXXX' or raises ValueError.
    """
    cleaned = re.sub(r"[\s-]+", "", (raw or "").upper())
    if not cleaned:
        return ""
    if cleaned.startswith("PL"):
        cleaned = cleaned[2:]
    if len(cleaned) != 26 or not cleaned.isdigit():
        raise ValueError(
            "Numer rachunku musi składać się z 26 cyfr (ewentualnie z prefiksem PL)."
        )
    # ISO 7064 mod-97 check: PL -> P=25, L=21
    rearranged = f"{cleaned[2:]}2521{cleaned[:2]}"
    if int(rearranged) % 97 != 1:
        raise ValueError("Nieprawidłowa suma kontrolna numeru rachunku (IBAN/NRB).")
    return (
        f"{cleaned[:2]} {cleaned[2:6]} {cleaned[6:10]} "
        f"{cleaned[10:14]} {cleaned[14:18]} {cleaned[18:22]} {cleaned[22:26]}"
    )


def generate_tax_microaccount(raw_nip: str) -> str:
    """Computes the Polish US mikrorachunek podatkowy from a valid 10-digit NIP."""
    nip = re.sub(r"\D", "", raw_nip or "")
    if not is_valid_pl_nip(nip):
        raise ValueError("Podaj poprawny 10-cyfrowy NIP, aby wyliczyć mikrorachunek.")
    bban = f"101000712222{nip}00"
    rem = int(f"{bban}252100") % 97
    cc = f"{98 - rem:02d}"
    nrb = f"{cc}{bban}"
    return (
        f"{nrb[:2]} {nrb[2:6]} {nrb[6:10]} "
        f"{nrb[10:14]} {nrb[14:18]} {nrb[18:22]} {nrb[22:26]}"
    )
