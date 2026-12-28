"""Names the press gives a public role that the graph does not hold yet, and what the press says about any name.

A name is a candidate when articles introduce it with a role right after it ("Ion Popescu, primarul
comunei X,"). That keeps out private persons: someone named without a public role is never listed
(rule 5), and "inculpat" alone is not a role here (co-defendants are not named).

Nothing here adds people to the graph: the list is for a person to read and decide whom to research.
"""

from __future__ import annotations

import re
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .index import fts_query
from .mentions import fold, name_forms
from .people import _NOT_A_ROLE, _ROLE, PressPicture, picture_from_rows

_UP = "A-ZĂÂÎȘŞȚŢ"
_LOW = "a-zăâîșşțţ"
_NAMEWORD = rf"[{_UP}][{_LOW}]+(?:-[{_UP}][{_LOW}]+)?"
_INTRO = re.compile(rf"\b({_NAMEWORD}(?:\s+{_NAMEWORD}){{1,3}}),\s+([{_LOW}][^,;:()„\"\n]{{3,70}}?)\s*[,;]")
# Words that start a sentence or a title, not a name ("Premierul Ilie Bolojan", "Potrivit lui Ion …").
_NOT_NAME = {"domnul", "doamna", "dl", "dna", "si", "iar", "dar", "de", "la", "in", "cu", "pentru", "despre",
             "potrivit", "conform", "lui", "ei", "fostul", "fosta", "actualul", "actuala", "noul", "noua",
             "premierul", "presedintele", "liderul", "ministrul", "primarul", "deputatul", "senatorul",
             "europarlamentarul", "candidatul", "judecatorul", "procurorul", "avocatul", "generalul",
             "colonelul", "jurnalistul", "analistul", "economistul", "omul", "afaceristul", "prefectul",
             "secretarul", "directorul", "seful", "sefa", "ministra", "deputata", "senatoarea", "viceprimarul",
             "consilierul", "liderii", "papa", "regele", "regina", "printul", "sfantul", "sf", "sfanta",
             "astfel", "totusi", "insa", "cand", "dupa", "inainte", "ieri", "azi", "astazi", "luni", "marti",
             "miercuri", "joi", "vineri", "sambata", "duminica", "dupa", "acum", "apoi", "deci", "nici"}
# Words that make a "name" a place, an institution or a month, never a person.
_NOT_PERSON = re.compile(r"\b(romania|romaniei|bucuresti|ministerul|guvernul|parlamentul|consiliul|curtea|"
                         r"tribunalul|partidul|uniunea|comisia|agentia|universitatea|banca|camera|senatul|"
                         r"ianuarie|februarie|martie|aprilie|mai|iunie|iulie|august|septembrie|octombrie|"
                         r"noiembrie|decembrie|statele|unite|europa|europene|europeana|national|nationala|"
                         r"spitalul|primaria|judetul|strada|piata|biserica|televiziunea|radio|news|tv|republica|moldova|"
                         r"palatul|york|casa|alba|cotroceni|victoria|federatia|asociatia|institutul)\b")
# "Macron, premierul italian Giorgia Meloni, …": a list, the role is the next person's.
LIST_ITEM = re.compile(rf"^\S+(?:\s+[{_LOW}]+)?\s+{_NAMEWORD}\s+{_NAMEWORD}$")
# A role that alone does not make someone public.
_PRIVATE_ONLY = re.compile(r"^(?:\S+\s+){0,2}?(inculpat|victima|martor|sotia|sotul|fiul|fiica|mama|tatal)")


@dataclass
class NewName:
    name: str
    key: tuple[str, ...]
    articles: set[int] = field(default_factory=set)
    roles: Counter = field(default_factory=Counter)
    shown: dict[str, str] = field(default_factory=dict)
    first: str | None = None
    last: str | None = None
    named_with: list[tuple[str, int]] = field(default_factory=list)


def _strip(name: str) -> str | None:
    words = name.split()
    while words and fold(words[0]) in _NOT_NAME:
        words.pop(0)
    if len(words) < 2 or _NOT_PERSON.search(fold(" ".join(words))):
        return None
    return " ".join(words)


def known_forms(people: list[tuple[str, str]]) -> set[tuple[str, ...]]:
    forms: set[tuple[str, ...]] = set()
    for _, label in people:
        forms |= name_forms(label)
    return forms


def find_new_names(db: sqlite3.Connection, known: set[tuple[str, ...]], min_articles: int = 3,
                   limit: int = 100, together: int = 6) -> list[NewName]:
    found: dict[tuple[str, ...], NewName] = {}
    rows = db.execute("SELECT id, published, text FROM documents WHERE crawler IN ('press','gdelt','reddit') "
                      "AND kind != 'satire' AND text != ''")
    for doc_id, published, text in rows:
        for match in _INTRO.finditer(text):
            name = _strip(match.group(1))
            if not name:
                continue
            role = fold(match.group(2)).strip()
            if LIST_ITEM.match(match.group(2).strip()):
                continue
            if _NOT_A_ROLE.match(role) or not _ROLE.match(role) or _PRIVATE_ONLY.match(role):
                continue
            forms = name_forms(name)
            if not forms or forms & known:
                continue
            key = tuple(re.findall(r"[a-z0-9]+", fold(name)))
            entry = found.setdefault(key, NewName(name, key))
            entry.articles.add(doc_id)
            entry.roles[role] += 1
            entry.shown.setdefault(role, match.group(2).strip())
            if published:
                day = published[:10]
                entry.first = min(entry.first or day, day)
                entry.last = max(entry.last or day, day)
    ranked = sorted((e for e in found.values() if len(e.articles) >= min_articles),
                    key=lambda e: len(e.articles), reverse=True)[:limit]
    for entry in ranked:
        ids = list(entry.articles)
        marks = ",".join("?" * len(ids))
        entry.named_with = db.execute(
            f"SELECT node_id, COUNT(*) FROM mentions WHERE how = 'name' AND document_id IN ({marks}) "
            f"GROUP BY node_id ORDER BY 2 DESC LIMIT ?", (*ids, together)).fetchall()
    return ranked


def who(db: sqlite3.Connection, name: str, max_docs: int = 300, passages: int = 10,
        quotes: int = 6) -> tuple[int, PressPicture, list[tuple]]:
    """What the press in the index says about any name: (articles, picture, latest articles)."""
    query = fts_query(f'"{name}"')
    rows = db.execute(
        "SELECT d.url, d.source, d.published, d.tier, d.title, d.text FROM documents_fts "
        "JOIN documents d ON d.id = documents_fts.rowid WHERE documents_fts MATCH ? "
        "AND d.crawler IN ('press','gdelt','reddit') AND d.kind != 'satire' "
        "ORDER BY d.tier, d.published DESC LIMIT ?", (query, max_docs)).fetchall()
    pic = picture_from_rows(rows, name_forms(name) or {tuple(re.findall(r"[a-z0-9]+", fold(name)))},
                            passages, quotes)
    latest = sorted(rows, key=lambda r: r[2] or "", reverse=True)[:8]
    return len(rows), pic, latest


def _clean(text: str) -> str:
    return " ".join(text.replace("[", "(").replace("]", ")").replace("|", "-").split()).strip(" ”\"»«")


def note(db: sqlite3.Connection, names: list[NewName], labels: dict[str, str], pages: set[str],
         site_names: dict[str, str] | None = None, passages: int = 3) -> str:
    """A Markdown note: each new name with how the press describes it, who it is named with, passages."""
    site_names = site_names or {}

    def link(node_id: str) -> str:
        label = labels.get(node_id, node_id)
        return f"[[{label}]]" if label in pages else label

    out = ["# New names in the press", "",
           "> [!info] People the press introduces with a public role who have **no page here yet**, found by rules "
           "in the articles of the local index (no model). A role is read from \"Name, role,\" in the text, so it "
           "can be off: check the passages. Being named together is not a tie. Ask Claude to research a name "
           "to give it a page.", "",
           f"{len(names)} names, most articles first.", ""]
    for entry in names:
        _, pic, latest = who(db, entry.name, max_docs=60, passages=passages, quotes=1)
        roles = "; ".join(f"{_clean(entry.shown[r])} ({n}×)" for r, n in entry.roles.most_common(3))
        out += [f"## {entry.name}", "", f"- **Described as:** {roles}",
                f"- **Articles:** {len(entry.articles)}" + (f", {entry.first} to {entry.last}" if entry.first else "")]
        if entry.named_with:
            out.append("- **Named together with:** " + ", ".join(f"{link(n)} ({c})" for n, c in entry.named_with))
        for p in pic.passages[:passages]:
            outlet = site_names.get(p.source, p.source)
            out.append(f"- \"{_clean(p.text)}\" ([{outlet}]({p.url}), {(p.published or '')[:10]})")
        if not pic.passages:
            for url, source, published, _tier, title, _text in latest[:2]:
                out.append(f"- [{_clean(title or url)[:140]}]({url}) ({site_names.get(source, source)}, "
                           f"{(published or '')[:10]})")
        out.append("")
    return "\n".join(out)
