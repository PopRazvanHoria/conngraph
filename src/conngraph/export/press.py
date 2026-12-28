"""Sections for a person's note, from the search index (data/news.db): press, Parliament, named together.

A mention is not a tie: these sections show where a person is named or speaks, with links to the
documents, and never add edges to the graph.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Callable

from ..news.mentions import name_forms
from ..news.people import _form_pattern, picture, sentences
from ..news.mentions import fold

PRESS = ("press", "gdelt", "reddit")
PARLIAMENT = ("steno", "senate", "video")


def _clean(text: str) -> str:
    """Text safe inside a Markdown list line: no link brackets, no stray quote marks at the ends."""
    text = " ".join(text.replace("[", "(").replace("]", ")").split())
    return text.strip(" ”\"»«")


def _file_name(text: str) -> str:
    """A note name Obsidian and Windows accept: no / \\ : * ? " < > | # ^ [ ], at most 110 characters."""
    text = re.sub(r'[\\/:*?"<>|#^\[\]]', " ", text)
    text = " ".join(text.split()).strip(" .")
    return text[:110].rstrip(" .") or "article"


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
        self.article_notes: dict[str, str] = {}  # url -> note name, once write_articles has run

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

    def _article_link(self, title: str | None, url: str, source: str) -> str:
        note = self.article_notes.get(url)
        if note:
            return f"[[{note}|{_title(title, url).replace('|', '-')}]]"
        return f"[{_title(title, url)}]({url})"

    def write_articles(self, out_dir: Path, in_vault: set[str], labels: dict[str, str],
                       link: Callable[[str], str]) -> int:
        """One note per press article that names someone in this vault: its summary and who it names."""
        folder = out_dir / "Article"
        if folder.exists():
            for old in folder.glob("*.md"):
                old.unlink()  # this folder is written whole each time
        folder.mkdir(parents=True, exist_ok=True)
        try:
            summaries = {r[0]: r[1:] for r in self.db.execute(
                "SELECT document_id, model, made_at, summary, points FROM article_summaries")}
        except sqlite3.OperationalError:
            summaries = {}
        named: dict[int, list[tuple[str, int]]] = {}
        for doc_id, node_id, count in self.db.execute(
                "SELECT m.document_id, m.node_id, m.count FROM mentions m JOIN documents d ON d.id = m.document_id "
                f"WHERE m.how = 'name' AND d.crawler IN ({','.join('?' * len(PRESS))}) AND d.text != '' "
                "ORDER BY m.count DESC", PRESS):
            if node_id in in_vault:
                named.setdefault(doc_id, []).append((node_id, count))
        used: set[str] = set()
        ids = list(named)
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            rows = self.db.execute(
                f"SELECT id, url, source, kind, tier, title, published, text FROM documents "
                f"WHERE id IN ({','.join('?' * len(chunk))})", chunk).fetchall()
            for doc_id, url, source, kind, tier, title, published, text in rows:
                if max(c for _, c in named[doc_id]) < 2 and not any(
                        forms and _form_pattern(forms).search(fold(title or ""))
                        for forms in (name_forms(labels.get(n, "")) for n, _ in named[doc_id])):
                    continue  # named once, outside the title: a sidebar or a link list, not about them
                day = (published or "")[:10]
                base = _file_name(f"{day} {title or url}")
                name, n = base, 2
                while name.lower() in used:
                    name, n = f"{base} ({n})", n + 1
                used.add(name.lower())
                self.article_notes[url] = name
                outlet = self.site_names.get(source, source)
                people = [node for node, _ in named[doc_id]]
                front = ["---", "type: Article", "tags: [Article]", f"published: {day or 'unknown'}",
                         f"outlet: \"{outlet}\"", f"kind: {kind}", f"url: \"{url}\"", "---", ""]
                body = front + [f"# {_clean(title or url)}", "",
                                f"**{outlet}** · {day} · {kind}" + (" (satire: not news)" if kind == "satire" else "")
                                + f" · [read the article]({url})", ""]
                summary = summaries.get(doc_id)
                if summary:
                    model, made_at, text_summary, points = summary
                    body += ["## Summary", "",
                             f"> [!note] Written by a local model ({model}, {made_at[:10]}) from this article only. "
                             "It can be wrong: check the article. Accusations and suspicions are not verdicts.", "",
                             _clean(text_summary), ""]
                    for point in json.loads(points):
                        body.append(f"- {_clean(point)}")
                    body.append("")
                else:
                    lead = [x for x in sentences(text or "") if 40 < len(x) < 420][:3]
                    if lead:
                        body += ["## Lead", "", "*No summary yet: the article's first sentences.*", "",
                                 *[f"> {_clean(x)}" for x in lead], ""]
                body += ["## People named", ""]
                for node in people:
                    forms = name_forms(labels.get(node, ""))
                    shown = []
                    if forms:
                        pattern = _form_pattern(forms)
                        for sentence in sentences(text or ""):
                            if len(sentence) < 420 and pattern.search(fold(sentence)):
                                shown.append(_clean(sentence))
                                if len(shown) == 2:
                                    break
                    count = dict(named[doc_id])[node]
                    body.append(f"- {link(node)} · named {count}×")
                    body += [f"    - {x}" for x in shown]
                body.append("")
                (folder / f"{name}.md").write_text("\n".join(body), encoding="utf-8")
        return len(self.article_notes)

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
                out.append(f"- {(published or '')[:10]} · {self._article_link(title, url, source)} · {outlet}{note}")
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
