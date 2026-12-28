"""What the press says about a person, taken from the articles by rules (no model): the sentences that
name them, how they are described ("Ilie Bolojan, premierul României, …") and what they are quoted saying.

Everything is a short verbatim passage with its source, so it can be checked. Passages come from press
documents only (no debates), tier 1 and 2 first; satire is left out.
"""

from __future__ import annotations

import re
import sqlite3
from collections import Counter
from dataclasses import dataclass, field

from .mentions import fold, name_forms

_SENTENCE = re.compile(r"(?<=[.!?…])[\"”»]?\s+(?=[A-ZĂÂÎȘŞȚŢ„\"«(])")
_SAYING = re.compile(r"\b(a declarat|a spus|a afirmat|a transmis|a anunțat|a anuntat|a precizat|a explicat|"
                     r"a subliniat|a adăugat|a adaugat|susține|sustine|a scris|a acuzat|a cerut|a răspuns|"
                     r"a raspuns|declară|declara|spune)\b", re.I)
_NOT_A_ROLE = re.compile(r"^(a|al|ale|care|ca|cu|si|iar|dar|de|din|in|la|pe|sau|nu|se|s-a|l-a|i-a|o|un|o|cel|"
                         r"cea|ce|cand|dupa|pentru|spre|prin|fiind|deși|desi|potrivit|conform|insa)\b")
# A description must name a role in its first words ("președintele AUR", "fostul premier", "mercenarul").
_ROLE = re.compile(r"^(?:\S+\s+){0,2}?(presedint|vicepresedint|lider|ministr|premier|prim-ministr|vicepremier|"
                   r"deputat|senator|europarlamentar|eurodeputat|primar|viceprimar|prefect|consilier|secretar|"
                   r"sef|director|candidat|fondator|fost|purtator|judecator|procuror|avocat|guvernator|"
                   r"comisar|ambasador|membru|presedintele|liderul|mercenar|om de afaceri|omul de afaceri|"
                   r"analist|politolog|jurnalist|economist|general|rector|profesor|inculpat|deputata|"
                   r"liderul|sefa|ministra|ministrul|parlamentar|activist|scriitor|influencer|cofondator|"
                   r"cosmonaut|actor|medic|rege|regina|printul|patriarh|preot|episcop|initiator|autor)")
MAX_SENTENCE = 420


@dataclass
class Passage:
    text: str
    url: str
    source: str
    published: str | None
    tier: int


@dataclass
class PressPicture:
    described_as: list[tuple[str, int]] = field(default_factory=list)
    quotes: list[Passage] = field(default_factory=list)
    passages: list[Passage] = field(default_factory=list)


def sentences(text: str) -> list[str]:
    out = []
    for para in re.split(r"\n+", text):
        out += [s.strip() for s in _SENTENCE.split(para) if s.strip()]
    return out


def _form_pattern(forms: set[tuple[str, ...]]) -> re.Pattern:
    alts = sorted((r"\W+".join(map(re.escape, f)) for f in forms), key=len, reverse=True)
    return re.compile(r"\b(?:" + "|".join(alts) + r")\b")


def picture(db: sqlite3.Connection, node_id: str, label: str, max_docs: int = 300,
            passages: int = 10, quotes: int = 6, roles: int = 6) -> PressPicture:
    forms = name_forms(label)
    if not forms:
        return PressPicture()
    rows = db.execute(
        "SELECT d.url, d.source, d.published, d.tier, d.title, d.text FROM mentions m "
        "JOIN documents d ON d.id = m.document_id WHERE m.node_id = ? AND m.how = 'name' "
        "AND d.crawler IN ('press','gdelt','reddit') AND d.kind != 'satire' "
        "ORDER BY d.tier, d.published DESC LIMIT ?", (node_id, max_docs)).fetchall()
    return picture_from_rows(rows, forms, passages, quotes, roles)


def picture_from_rows(rows, forms: set[tuple[str, ...]], passages: int = 10, quotes: int = 6,
                      roles: int = 6) -> PressPicture:
    """The picture from given documents (url, source, published, tier, title, text), best first."""
    if not forms:
        return PressPicture()
    pattern = _form_pattern(forms)
    chosen_words: list[set[str]] = []
    own_words = {w for form in forms for w in form}  # the person's name is in every sentence: not a clue

    def new_event(sentence_folded: str) -> bool:
        words = set(re.findall(r"[a-z0-9]{4,}", sentence_folded)) - own_words
        for other in chosen_words:
            if words and len(words & other) / len(words | other) > 0.3:
                return False  # the same event told by another outlet
        chosen_words.append(words)
        return True

    described: Counter = Counter()
    shown_as: dict[str, str] = {}
    result = PressPicture()
    seen: set[str] = set()
    for url, source, published, tier, title, text in rows:
        first = None
        for sentence in sentences(text or ""):
            if len(sentence) > MAX_SENTENCE:
                continue
            folded = fold(sentence)
            if len(folded) != len(sentence):
                continue  # positions must line up to cut the original text
            match = pattern.search(folded)
            if not match:
                continue
            key = folded[:120]
            if key in seen:
                continue  # the same sentence in several articles (agency copy)
            seen.add(key)
            # "Name, <description>," right after the name
            after = re.match(r",\s+([a-z][^,;:()„\"]{3,70}?)\s*[,;]", folded[match.end():])
            if after and not _NOT_A_ROLE.match(after.group(1)) and _ROLE.match(after.group(1)):
                start = match.end() + after.start(1)
                original = sentence[start:start + len(after.group(1))].strip()
                described[after.group(1).strip()] += 1
                shown_as.setdefault(after.group(1).strip(), original)
            if ("„" in sentence or '"' in sentence) and _SAYING.search(sentence) and len(result.quotes) < quotes:
                result.quotes.append(Passage(sentence, url, source, published, tier))
            elif first is None:
                first = (sentence, folded)
        if first and len(result.passages) < passages and tier <= 2 and new_event(first[1]):
            result.passages.append(Passage(first[0], url, source, published, tier))
    result.passages.sort(key=lambda p: p.published or "", reverse=True)
    result.quotes.sort(key=lambda p: p.published or "", reverse=True)
    result.described_as = [(shown_as[k], n) for k, n in described.most_common(roles) if n >= 2]
    return result
