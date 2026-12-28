"""Sections for a person's note, from the search index (data/news.db): press, Parliament, named together.

A mention is not a tie: these sections show where a person is named or speaks, with links to the
documents, and never add edges to the graph.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Callable

from ..news.people import picture

PRESS = ("press", "gdelt", "reddit")
PARLIAMENT = ("steno", "senate", "video")


def _clean(text: str) -> str:
    """Text safe inside a Markdown list line: no link brackets, no stray quote marks at the ends."""
    text = " ".join(text.replace("[", "(").replace("]", ")").split())
    return text.strip(" ”\"»«")


def _title(text: str | None, url: str) -> str:
    text = (text or url).replace("[", "(").replace("]", ")").replace("|", "-").strip()
    return text[:140] + ("…" if len(text) > 140 else "")


class PressSections:
    def __init__(self, path: str | Path, site_names: dict[str, str] | None = None, latest: int = 5,
                 together: int = 8):
        self.db = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
        self.site_names = site_names or {}
        self.latest = latest
        self.together = together

    def close(self) -> None:
        self.db.close()

    def _docs(self, node_id: str, how: str, crawlers: tuple[str, ...]) -> tuple[int, list[tuple]]:
        marks = ",".join("?" * len(crawlers))
        where = f"m.node_id = ? AND m.how = ? AND d.crawler IN ({marks})"
        params = (node_id, how, *crawlers)
        count = self.db.execute(f"SELECT COUNT(*) FROM mentions m JOIN documents d ON d.id = m.document_id "
                                f"WHERE {where}", params).fetchone()[0]
        rows = self.db.execute(
            f"SELECT d.title, d.url, d.source, d.published, d.tier, d.kind FROM mentions m "
            f"JOIN documents d ON d.id = m.document_id WHERE {where} "
            f"ORDER BY d.published DESC LIMIT ?", (*params, self.latest)).fetchall() if count else []
        return count, rows

    def _outlet(self, source: str, url: str) -> str:
        return f"[{self.site_names.get(source, source)}]({url})"

    def what_the_press_says(self, node_id: str, label: str) -> list[str]:
        out: list[str] = []
        pic = picture(self.db, node_id, label)
        if pic.described_as:
            shown = ", ".join(f"*{_clean(text)}* ({n})" for text, n in pic.described_as)
            out += [f"**Described as:** {shown}", ""]
        try:
            row = self.db.execute("SELECT model, made_at, facts FROM summaries WHERE node_id = ?", (node_id,)).fetchone()
        except sqlite3.OperationalError:
            row = None  # no summaries yet
        if row and json.loads(row[2]):
            model, made_at, facts = row[0], row[1], json.loads(row[2])
            out += ["### Summary", "",
                    f"> [!note] Written by a local model ({model}, {made_at[:10]}) from the passages of the articles "
                    "linked to each fact. The date is the article's, not always the event's. It can be wrong: check the source. Accusations are not verdicts.", ""]
            for fact in facts:
                links = ", ".join(self._outlet(src["source"], src["url"]) for src in fact["sources"])
                out.append(f"- {fact.get('date') or ''} · {_clean(fact['fact'])} · {links}")
            out.append("")
        if pic.quotes:
            out += ["### Quoted", ""]
            for p in pic.quotes:
                out.append(f"- {(p.published or '')[:10]} · {_clean(p.text)} · {self._outlet(p.source, p.url)}")
            out.append("")
        if pic.passages:
            out += ["### Key passages", "", "One sentence per article, newest first:", ""]
            for p in pic.passages:
                out.append(f"- {(p.published or '')[:10]} · {_clean(p.text)} · {self._outlet(p.source, p.url)}")
            out.append("")
        return out

    def lines(self, node_id: str, link: Callable[[str], str], label: str | None = None) -> list[str]:
        out: list[str] = []
        count, rows = self._docs(node_id, "name", PRESS)
        if count:
            out += ["## In the press", ""]
            if label:
                out += self.what_the_press_says(node_id, label)
            out += ["### Latest articles", "", f"Named in **{count:,}** articles in the local index. Latest:", ""]
            for title, url, source, published, tier, kind in rows:
                outlet = self.site_names.get(source, source)
                note = " · satire" if kind == "satire" else " · tabloid" if kind == "tabloid" else ""
                out.append(f"- {(published or '')[:10]} · [{_title(title, url)}]({url}) · {outlet}{note}")
            out.append("")
            pairs = self.db.execute(
                f"SELECT b.node_id, COUNT(*) AS n FROM mentions a JOIN mentions b ON b.document_id = a.document_id "
                f"AND b.node_id != a.node_id AND b.how = 'name' JOIN documents d ON d.id = a.document_id "
                f"WHERE a.node_id = ? AND a.how = 'name' AND d.crawler IN ({','.join('?' * len(PRESS))}) "
                f"GROUP BY b.node_id ORDER BY n DESC LIMIT ?", (node_id, *PRESS, self.together)).fetchall()
            if pairs:
                out += ["### Named together with", "",
                        "People named in the same articles (a mention is not a tie):", ""]
                out += [f"- {link(other)} · {n:,} articles" for other, n in pairs]
                out.append("")
        marks = ",".join("?" * len(PARLIAMENT))
        count = self.db.execute(
            f"SELECT COUNT(*) FROM mentions m JOIN documents d ON d.id = m.document_id "
            f"WHERE m.node_id = ? AND m.how = 'speaker' AND d.crawler IN ({marks})", (node_id, *PARLIAMENT)).fetchone()[0]
        if count:
            # One line per sitting: a person speaks several times in one sitting.
            sittings = self.db.execute(
                f"SELECT substr(d.url, 1, instr(d.url || '#', '#') - 1) AS sitting, MAX(d.title), d.source, "
                f"MAX(d.published) AS day, COUNT(*) FROM mentions m JOIN documents d ON d.id = m.document_id "
                f"WHERE m.node_id = ? AND m.how = 'speaker' AND d.crawler IN ({marks}) "
                f"GROUP BY sitting ORDER BY day DESC LIMIT ?", (node_id, *PARLIAMENT, self.latest)).fetchall()
            out += ["## In Parliament", "", f"**{count:,}** speeches in the plenary stenograms. Latest sittings:", ""]
            for url, title, source, published, n in sittings:
                where = {"cdep-steno": "Camera Deputaților", "senat-steno": "Senat"}.get(source, source)
                debate = (title or "").split(": ", 1)[-1]
                times = f" · {n} speeches" if n > 1 else ""
                out.append(f"- {(published or '')[:10]} · [{_title(debate, url)}]({url}) · {where}{times}")
            out.append("")
        return out
