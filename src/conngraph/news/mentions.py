"""Which people of the graph a document names.

A person is found by their full name as the graph has it ("George-Nicolae Simion"), and by the
short form the press uses for a double first name ("George Simion"). Diacritics and case are ignored
(ș/ş, ț/ţ alike). Names shared by two people in the graph are not matched: we cannot tell which one.
Only public figures are matched. This is a mention, not a tie: it is never evidence on an edge.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from typing import Callable, Iterable

from .index import NewsIndex

_WORD = re.compile(r"[a-z0-9]+")
# A name right after these is a street, a school or a prize named after the person, not the person.
_NAMED_AFTER = {"bulevardul", "bulevardului", "bd", "b", "dul", "strada", "strazii", "str", "calea", "caii", "piata",
                "pietei", "soseaua", "soselei", "sos", "aleea", "splaiul", "intrarea", "liceul", "liceului",
                "colegiul", "colegiului", "scoala", "scolii", "universitatea", "universitatii", "spitalul",
                "spitalului", "teatrul", "teatrului", "parcul", "parcului", "stadionul", "stadionului", "premiul",
                "premiului", "fundatia", "fundatiei", "institutul", "institutului", "statuia", "statuii", "bustul",
                "national", "nationala", "academia", "biblioteca", "muzeul", "muzeului", "aeroportul",
                "aeroportului", "cartierul", "metrou", "statia", "nava", "bursa", "ordinul"}


def fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.replace("ş", "ș").replace("ţ", "ț").replace("Ş", "Ș").replace("Ţ", "Ț"))
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def name_forms(label: str) -> set[tuple[str, ...]]:
    words = _WORD.findall(fold(label))
    if len(words) < 2:
        return set()
    forms = {tuple(words)}
    parts = label.split()
    if len(parts) >= 2 and "-" in parts[0]:
        # "Ion-Marcel Ciolacu" is "Marcel Ciolacu" in the press, "Nicolae-Liviu Dragnea" is "Liviu Dragnea".
        rest = _WORD.findall(fold(" ".join(parts[1:])))
        for first in parts[0].split("-"):
            forms.add(tuple(_WORD.findall(fold(first)) + rest))
    if len(parts) >= 2 and "-" in parts[-1]:
        # "Laura-Cătălina Vicol-Ciorbă" is "Laura Vicol" in the press: each given name with each surname.
        for first in parts[0].split("-"):
            for last in parts[-1].split("-"):
                forms.add(tuple(_WORD.findall(fold(first)) + _WORD.findall(fold(last))))
    if len(parts) == 2 and "-" not in label:
        forms.add(tuple(reversed(words)))  # Hungarian order: "Kelemen Hunor"
    if len(parts) == 3 and "-" not in label:
        # "Bogdan Nicolae Niculescu" → the press often drops the middle name.
        forms.add(tuple(_WORD.findall(fold(parts[0] + " " + parts[2]))))
    return {f for f in forms if len(f) >= 2}


class Matcher:
    def __init__(self, people: Iterable[tuple[str, str]]):
        owners: dict[tuple[str, ...], set[str]] = defaultdict(set)
        for node_id, label in people:
            for form in name_forms(label):
                owners[form].add(node_id)
        self.forms = {form: next(iter(ids)) for form, ids in owners.items() if len(ids) == 1}
        self.ambiguous = sum(1 for ids in owners.values() if len(ids) > 1)
        self.lengths = sorted({len(f) for f in self.forms}, reverse=True)

    def find(self, text: str) -> Counter:
        words = _WORD.findall(fold(text))
        found: Counter = Counter()
        i = 0
        while i < len(words):
            for n in self.lengths:
                person = self.forms.get(tuple(words[i:i + n]))
                if person and i and words[i - 1] in _NAMED_AFTER:
                    i += n - 1
                    break
                if person:
                    found[person] += 1
                    i += n - 1
                    break
            i += 1
        return found


def people_from_graph(store) -> list[tuple[str, str]]:
    return [(n.id, n.label) for n in store.iter_nodes(["Person"])
            if n.properties.get("is_public_figure", True) is not False]


def link_mentions(index: NewsIndex, matcher: Matcher, only_new: bool = True,
                  log: Callable[[str], None] = print) -> dict[str, int]:
    sql = "SELECT id, title, text FROM documents"
    if only_new:
        sql += " WHERE id NOT IN (SELECT document_id FROM mentions WHERE how = 'name')"
    with index.lock:
        rows = index.db.execute(sql).fetchall()
    documents = named = 0
    for row in rows:
        found = matcher.find(f"{row['title'] or ''}\n{row['text'] or ''}")
        documents += 1
        if found:
            named += 1
            index.set_mentions(row["id"], [(node, "name", count) for node, count in found.items()])
        elif not only_new:
            index.set_mentions(row["id"], [])  # a full run also drops links that no longer hold
    log(f"mentions: {named} of {documents} documents name someone in the graph")
    return {"documents": documents, "naming": named}
