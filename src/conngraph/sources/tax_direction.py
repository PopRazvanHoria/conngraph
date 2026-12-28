"""Does a tax bill raise or lower taxes? A transparent guess from its cdep.ro summary.

cdep.ro does not say which way a bill goes, so this reads the bill's "Obiect de
reglementare" (and title) and looks for Romanian phrases that mean a tax goes up or
down. Every guess keeps the phrases it was based on, so it can be checked, and a
manual file (data/manual/tax_direction.yaml) can overrule any guess.

Directions:
  raises   - a higher rate or excise, a new tax, a removed exemption, limited deductions
             (fighting evasion is not counted: it collects the same taxes, it does not change them)
  lowers   - an exemption, a lower rate, a new deduction or facility, cancelled debts
  mixed    - phrases of both kinds
  neutral  - no such phrase: procedure, administration, wording, or simply not clear
  unknown  - cdep.ro has no summary of the bill yet
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Any

DIRECTIONS = ("raises", "lowers", "mixed", "neutral", "unknown")

# Words for a tax, as they appear after "majorarea", "reducerea", ... (diacritics removed).
_TAX = (r"(?:cot[aei]\w*|nivel\w* (?:\w+ ){0,3}?(?:acciz|impozit|tax)\w*|acciz\w*|impozit\w*|impun\w*|"
        r"tax[aei]\w*|tva|contributi(?:a|ei|ile|ilor)\b|redeventi\w*|sarcin\w* fiscal\w*)")
_GAP = r"[^;]{0,80}?"  # up to a few words, across commas and article numbers

# Read first: taking a relief away is a raise, even though it names the relief.
STRONG_RAISE_PATTERNS = [
    r"\bnedeductibil\w*",
    r"\bdeductibilitat\w* limitat\w*",
    r"\blimitar\w* (?:\w+ ){0,2}?deductibilit\w*",
    r"\belimin\w* (?:\w+ ){0,4}?(?:facilitat|scutir|exceptar|deducer|cot\w* redus|reducer)\w*",
    r"\babrog\w* (?:\w+ ){0,4}?(?:facilitat|scutir|exceptar|deducer|cot\w* redus)\w*",
    r"\b(?:introducer|includer)\w* [^.;]{0,60}?pentru care se datoreaz\w*",
    r"\b(?:majorar|crester)\w* (?:\w+ ){0,3}?acciz\w*",
]

LOWER_PATTERNS = [
    r"\bscut\w*",
    r"\bexonera\w*",
    r"\bneimpozabil\w*",
    r"\bnu (?:se )?(?:mai )?datoreaz\w*",
    r"\bnu (?:se )?(?:mai |va )?(?:impoziteaz|plat)\w* (?:\w+ ){0,2}?(?:impozit|tax|contributi)\w*",
    r"\bnu (?:sunt|este) (?:\w+ ){0,2}?(?:impozabil|supus)\w*",
    r"\bfara plat\w* (?:\w+ ){0,1}?(?:impozit|tax|contributi)\w*",
    rf"\bexcept(?:ar|at)\w*{_GAP}\bde la (?:obligati\w* |obligativitat\w* )?(?:plat|impun|impozit)\w*",
    r"\bextinder\w* (?:\w+ ){0,2}?excepti\w*",
    r"\bbaz\w* de impozitare[^.;]{0,40}?reducer\w*",
    r"\bsa se scada\b",
    rf"\b(?:reducer|diminuar|scader)\w* (?:\w+ ){{0,3}}?{_TAX}",
    r"\bcot\w* (?:\w+ ){0,3}?redus\w*",
    r"\bnivel\w* redus\w*",
    r"\bcot\w* (?:de )?tva de (?:0|1|3|5|9|11)\b",
    r"\b(?:facilitat|beneficiu|credit|stimulent)\w* fiscal\w*",
    r"\bregim\w* fiscal\w* (?:\w+ ){0,2}?(?:favorabil|relaxat|simplificat)\w*",
    r"\bacordar\w* (?:\w+ ){0,2}?facilitat\w*",
    r"\bdeducer\w*",
    r"\bdeductibil\w*",
    r"\bamortizar\w* accelerat\w*",
    r"\bmajorar\w* (?:\w+ ){0,3}?(?:sum|contravalor|plafon|limit|cheltuiel)\w*",
    r"\bplafonar\w*[^.;]{0,60}?baz\w* de calcul\w*",
    r"\brestranger\w* (?:\w+ ){0,2}?sfer\w*",
    rf"\belimin\w* {_GAP}(?:obligati\w* de plat|acciz|contributi|impozit|tax[aei])\w*",
    rf"\babrog\w* {_GAP}(?:impozit|tax[aei]|contributi|acciz)\w*",
    r"\banular\w* (?:\w+ ){0,3}?(?:obligati|accesori|datori|debit)\w*",
    r"\bamnisti\w*",
    r"\bbonificati\w*",
]

# Read last: a new or higher tax.
RAISE_PATTERNS = [
    rf"\bmajorar\w* (?:\w+ ){{0,3}}?{_TAX}",
    rf"\bcrester\w* (?:\w+ ){{0,3}}?{_TAX}",
    r"\bcalendar\w* de crester\w*",
    rf"\bintroducer\w* (?:\w+ ){{0,3}}?{_TAX}",
    rf"\binstituir\w* (?:\w+ ){{0,3}}?{_TAX}",
    r"\baplicar\w* (?:\w+ ){0,2}?cot\w* de impunere",
    r"\bimpozit\w* de solidaritate\b",
    r"\bstabilir\w* (?:\w+ ){0,2}?impozit\w* de \d",
    r"\bobligati\w* de plata a impozit\w* suplimentar\w*",
    r"\bsupraimpozit\w*",
]

# Phrases that look like a match but are not about the tax level.
_IGNORE = [
    r"\bmajorari\w* de intarziere",
    r"\bexceptar\w* de la prevederil\w* privind actualizar\w*",
    r"\bdirection\w* (?:\w+ ){0,4}?\d+(?:[.,]\d+)? ?% din impozit\w*",
]

_STRONG = [re.compile(p) for p in STRONG_RAISE_PATTERNS]
_RAISE = [re.compile(p) for p in RAISE_PATTERNS]
_LOWER = [re.compile(p) for p in LOWER_PATTERNS]
_SKIP = [re.compile(p) for p in _IGNORE]


def _base(char: str) -> str:
    """One character without its diacritic, lower case, whitespace as a space."""
    if char.isspace():
        return " "
    plain = "".join(c for c in unicodedata.normalize("NFKD", char) if not unicodedata.combining(c)).lower()
    return plain if len(plain) == 1 else char.lower()[:1] or " "


def normalize(text: str) -> str:
    """Lower case, without diacritics: the form the patterns are written for. Each character
    stays one character, so a match can be quoted from the original text."""
    return "".join(_base(c) for c in text or "")


def _find(patterns: list[re.Pattern], text: str, original: str, taken: list[tuple[int, int]]) -> list[str]:
    found = []
    for pattern in patterns:
        for m in pattern.finditer(text):
            if any(a < m.end() and m.start() < b for a, b in taken):
                continue
            taken.append(m.span())
            found.append(re.sub(r"\s+", " ", original[m.start():m.end()]))
    return found


def classify(summary: str | None, title: str | None = None) -> tuple[str, list[str]]:
    """Return (direction, matched phrases). Removed reliefs are read first ("eliminarea
    scutirilor" is a raise, not an exemption), then cuts, then other raises, so that
    "introducerea unei cote reduse" counts as a cut. A text with no summary is "unknown"."""
    if not summary:
        return "unknown", []
    original = re.sub(r"\s+", " ", " ".join(x for x in (title, summary) if x))
    text = normalize(original)
    taken: list[tuple[int, int]] = [m.span() for p in _SKIP for m in p.finditer(text)]
    raises = _find(_STRONG, text, original, taken)
    lowers = _find(_LOWER, text, original, taken)
    raises += _find(_RAISE, text, original, taken)
    if raises and lowers:
        direction = "mixed"
    elif raises:
        direction = "raises"
    elif lowers:
        direction = "lowers"
    else:
        direction = "neutral"
    return direction, [f"+ {p}" for p in raises] + [f"- {p}" for p in lowers]


def basis_text(phrases: list[str], limit: int = 4) -> str:
    """The matched phrases, grouped: 'raise: majorarea accizelor; cut: scutirea, cota redusă'."""
    unique = list(dict.fromkeys(phrases))
    shown = unique[:limit]
    parts = [f"{word}: " + ", ".join(p[2:] for p in shown if p[0] == sign)
             for sign, word in (("+", "raise"), ("-", "cut")) if any(p[0] == sign for p in shown)]
    return "; ".join(parts) + (" …" if len(unique) > limit else "")


def load_overrides(path: str | Path) -> dict[str, dict[str, str]]:
    """Read manual corrections: {bill number: {direction, note}}. A missing file means none.

    File format (YAML):
        PL-x 639/2024: raises
        Pl-x 261/2023: { direction: mixed, note: "lower salary tax, new turnover tax" }
    """
    path = Path(path)
    if not path.exists():
        return {}
    import yaml

    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    overrides = {}
    for number, value in raw.items():
        entry = {"direction": value} if isinstance(value, str) else dict(value or {})
        if "direction" not in entry and "sectors" in entry:
            pass  # only the sectors are corrected
        elif entry.get("direction") not in DIRECTIONS:
            raise ValueError(f"{path}: {number}: direction must be one of {', '.join(DIRECTIONS)}")
        overrides[str(number).strip()] = entry
    return overrides


def annotate(bill_props: dict[str, Any], overrides: dict[str, dict[str, str]] | None = None) -> None:
    """Add tax_direction, tax_direction_basis and tax_direction_method to a Bill's properties."""
    manual = (overrides or {}).get(str(bill_props.get("number", "")).strip())
    if manual and manual.get("direction"):
        bill_props["tax_direction"] = manual["direction"]
        bill_props["tax_direction_basis"] = manual.get("note") or "set by hand"
        bill_props["tax_direction_method"] = "manual"
        return
    direction, phrases = classify(bill_props.get("summary"), bill_props.get("title"))
    bill_props["tax_direction"] = direction
    bill_props["tax_direction_basis"] = (basis_text(phrases) if phrases else
                                         "no summary on cdep.ro" if direction == "unknown" else
                                         "no raise or cut phrase found")
    bill_props["tax_direction_method"] = "keywords"
