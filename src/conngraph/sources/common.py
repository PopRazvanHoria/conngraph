"""Helpers shared by sources: Romanian text, dates and names."""

from __future__ import annotations

import re
import unicodedata

# Old cedilla letters (ş ţ) and the correct comma-below letters (ș ț) are both common.
_CEDILLA = str.maketrans({"ş": "ș", "Ş": "Ș", "ţ": "ț", "Ţ": "Ț"})

MONTHS_RO = {
    "ian": 1, "feb": 2, "mar": 3, "apr": 4, "mai": 5, "iun": 6,
    "iul": 7, "aug": 8, "sep": 9, "oct": 10, "noi": 11, "nov": 11, "dec": 12,
    "ianuarie": 1, "februarie": 2, "martie": 3, "aprilie": 4, "iunie": 6, "iulie": 7,
    "august": 8, "septembrie": 9, "octombrie": 10, "noiembrie": 11, "decembrie": 12,
}

GOVERNMENT_ID = "inst:guvernul-romaniei"
CHAMBER_ID = "inst:camera-deputatilor"
SENATE_ID = "inst:senatul-romaniei"

INSTITUTIONS = {
    GOVERNMENT_ID: "Guvernul României",
    CHAMBER_ID: "Camera Deputaților",
    SENATE_ID: "Senatul României",
}


def institution_node(node_id: str) -> dict:
    return {"id": node_id, "type": "Institution", "label": INSTITUTIONS[node_id],
            "properties": {"level": "national"}}


def clean(text: str | None) -> str:
    """Normalize whitespace and diacritics."""
    if text is None:
        return ""
    text = text.replace("\xa0", " ").translate(_CEDILLA)
    return re.sub(r"\s+", " ", text).strip()


def slug(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", clean(text)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")


def month_year(text: str) -> str | None:
    """'noi. 2021' -> '2021-11'."""
    match = re.search(r"([a-zăâî]+)\.?\s+(\d{4})", clean(text).lower())
    if not match or match.group(1) not in MONTHS_RO:
        return None
    return f"{match.group(2)}-{MONTHS_RO[match.group(1)]:02d}"


def day_month_year(text: str) -> str | None:
    """'21 decembrie 2020' or '21 mai 1972' -> ISO date."""
    match = re.search(r"(\d{1,2})\s+([a-zăâî]+)\.?\s+(\d{4})", clean(text).lower())
    if not match or match.group(2) not in MONTHS_RO:
        return None
    return f"{match.group(3)}-{MONTHS_RO[match.group(2)]:02d}-{int(match.group(1)):02d}"


def dotted_date(text: str) -> str | None:
    """'18.12.2023' -> '2023-12-18'."""
    match = re.search(r"(\d{2})\.(\d{2})\.(\d{4})", text or "")
    return f"{match.group(3)}-{match.group(2)}-{match.group(1)}" if match else None


def display_name(name: str) -> str:
    """'Antonel TĂNASE' or 'TĂNASE Antonel' -> 'Antonel Tănase'.

    Sources write surnames in capitals; a surname written first is moved to the end.
    """
    def is_caps(word: str) -> bool:
        return word.isupper() and len(word) > 1

    def fix(word: str) -> str:
        return "-".join(part.capitalize() for part in word.split("-")) if is_caps(word) else word

    words = re.sub(r"\s*-\s*", "-", clean(name)).split(" ")
    leading = 0
    while leading < len(words) and is_caps(words[leading]):
        leading += 1
    if 0 < leading < len(words):
        words = words[leading:] + words[:leading]
    return " ".join(fix(w) for w in words)
