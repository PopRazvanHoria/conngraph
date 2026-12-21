"""Which percentages does a tax bill state? "19% → 5%", "VAT 9%", "50%".

Read from the bill's title and cdep.ro summary. A change is only claimed when the text gives both
numbers ("de la 19% la 5%", "20% (în loc de 25%)", "5%, față de cota standard de 19%"). "VAT" is
added when VAT is named just before the number. Any other percentage is listed bare: it may be a
rate, a deduction or a ceiling, so the words around the first ones are kept in tax_rates_basis.
"""

from __future__ import annotations

import re
from typing import Any

from .tax_direction import normalize

_N = r"(\d+(?:[.,]\d+)?)\s*%"
_CHANGES = [  # (pattern, old value's group, new value's group)
    (re.compile(r"\bde la (?:[^\d%.;]{0,40})?" + _N + r",?\s*la " + _N), 1, 2),
    (re.compile(_N + r",?\s*\(?\s*(?:in loc de|fata de)(?: [^\d%.;]{0,40})?\s*" + _N), 2, 1),
]
_PERCENT = re.compile(_N)
_VAT = re.compile(r"\btva\b|\bt\.v\.a\.|valoarea adaugata")


def find(summary: str | None, title: str | None = None) -> tuple[list[str], str]:
    """(percentages in reading order, the words around them)."""
    original = re.sub(r"\s+", " ", " ".join(x for x in (title, summary) if x))
    text = normalize(original)
    hits: list[tuple[int, int, str]] = []
    for pattern, old, new in _CHANGES:
        hits += [(m.start(), m.end(), f"{m[old]}% → {m[new]}%") for m in pattern.finditer(text)]
    for m in _PERCENT.finditer(text):
        if not any(a <= m.start() < b for a, b, _ in hits):
            hits.append((m.start(), m.end(), f"{m[1]}%"))
    rates: list[str] = []
    quotes: list[str] = []
    for start, end, value in sorted(hits):
        # VAT must be named in the same clause, not next to an earlier number.
        if _VAT.search(re.split(r"[%;]", text[max(0, start - 45):start])[-1]):
            value = f"VAT {value}"
        if value in rates:
            continue
        rates.append(value)
        begin = max(0, start - 60)
        if begin:  # start at a whole word
            begin = original.find(" ", begin, start) + 1 or start
        stop = min(len(original), end + 45)
        if stop < len(original):  # end at a whole word
            stop = max(original.rfind(" ", end, stop), end)
        quotes.append(("…" if begin else "") + original[begin:stop].strip() + ("…" if stop < len(original) else ""))
    return rates, " / ".join(quotes[:3])


def annotate(bill_props: dict[str, Any]) -> None:
    """Add tax_rates (list) and tax_rates_basis to a Bill's properties, when it states any."""
    rates, basis = find(bill_props.get("summary"), bill_props.get("title"))
    if rates:
        bill_props["tax_rates"] = rates
        bill_props["tax_rates_basis"] = basis
