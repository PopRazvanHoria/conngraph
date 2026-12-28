"""A summary of each press article, written by a local model (Ollama on this machine; nothing leaves it).

The model gets the article's title and text and returns a short summary and the main points, in
Romanian, from that text only. The rules in CLAUDE.md go into the prompt: accusations stay accusations,
denials are said, private persons are not named. Summaries are kept in data/news.db (table
article_summaries) and shown in the vault as machine-made, next to the link to the article.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from typing import Callable

from .summarize import DEFAULT_MODEL, ask

SCHEMA = """
CREATE TABLE IF NOT EXISTS article_summaries (
    document_id INTEGER PRIMARY KEY,
    model TEXT NOT NULL,
    made_at TEXT NOT NULL,
    input_hash TEXT NOT NULL,
    summary TEXT NOT NULL,
    points TEXT NOT NULL           -- JSON: [str]
);
"""

MAX_CHARS = 9000  # about 3,000 tokens: the start of a long article, where the news is

OUTPUT = {
    "type": "object",
    "properties": {"summary": {"type": "string"},
                   "points": {"type": "array", "items": {"type": "string"}}},
    "required": ["summary", "points"],
}

PROMPT = """Rezumă articolul de mai jos în română.
- summary: 2-4 propoziții: ce s-a întâmplat, cine, când, unde.
- points: 3-6 puncte principale, fiecare o propoziție scurtă.

Reguli:
- Folosește DOAR ce scrie în articol. Nu adăuga nimic din altă parte.
- O acuzație, o anchetă sau un dosar rămâne acuzație până la o hotărâre definitivă: scrie „este acuzat că”,
  „procurorii susțin că”. Un suspect sau un reținut nu este vinovat: „este suspectat că a ucis”, nu „a ucis”.
  Dacă articolul spune că persoana neagă, spune și asta.
- Nu numi persoane private (inculpați sau martori fără funcție publică, rude, victime): descrie-le prin rol.
- Ce e opinia autorului sau a unui comentator, atribuie-i-o („autorul consideră că”).

Titlu: {title}
Publicat: {published}

{text}
"""


def ensure_table(db: sqlite3.Connection) -> None:
    db.executescript(SCHEMA)


def summarize_article(db: sqlite3.Connection, doc_id: int, model: str = DEFAULT_MODEL,
                      force: bool = False) -> dict | None:
    ensure_table(db)
    row = db.execute("SELECT title, published, text FROM documents WHERE id = ?", (doc_id,)).fetchone()
    if not row or len(row[2] or "") < 300:
        return None
    title, published, text = row
    prompt = PROMPT.format(title=title or "", published=(published or "")[:10], text=text[:MAX_CHARS])
    digest = hashlib.sha256((model + prompt).encode("utf-8")).hexdigest()
    old = db.execute("SELECT input_hash, summary, points FROM article_summaries WHERE document_id = ?",
                     (doc_id,)).fetchone()
    if old and old[0] == digest and not force:
        return {"summary": old[1], "points": json.loads(old[2])}
    reply = ask(prompt, model, output=OUTPUT)
    summary = (reply.get("summary") or "").strip()
    points = [p.strip() for p in reply.get("points", []) if isinstance(p, str) and p.strip()][:6]
    if not summary:
        return None
    with db:
        db.execute("INSERT OR REPLACE INTO article_summaries VALUES (?,?,?,?,?,?)",
                   (doc_id, model, time.strftime("%Y-%m-%d %H:%M"), digest, summary,
                    json.dumps(points, ensure_ascii=False)))
    return {"summary": summary, "points": points}


def articles_naming_people(db: sqlite3.Connection) -> list[int]:
    """Press articles that name someone in the graph, newest first: the ones the vaults show."""
    return [r[0] for r in db.execute(
        "SELECT DISTINCT d.id FROM documents d JOIN mentions m ON m.document_id = d.id AND m.how = 'name' "
        "WHERE d.crawler IN ('press','gdelt','reddit') AND d.text != '' ORDER BY d.published DESC")]


def summarize_articles(db: sqlite3.Connection, ids: list[int], model: str = DEFAULT_MODEL,
                       log: Callable[[str], None] = print) -> dict[str, int]:
    totals = {"articles": 0, "skipped": 0, "failed": 0}
    started = time.monotonic()
    for n, doc_id in enumerate(ids, 1):
        try:
            done = summarize_article(db, doc_id, model)
        except Exception as exc:  # noqa: BLE001 - one failure must not stop the rest
            totals["failed"] += 1
            log(f"article {doc_id}: failed ({type(exc).__name__}: {exc})")
            continue
        totals["articles" if done else "skipped"] += 1
        if n % 50 == 0:
            minutes = (time.monotonic() - started) / 60
            log(f"articles: {n}/{len(ids)}, {minutes:.0f} min, about {minutes / n * (len(ids) - n):.0f} min left")
    return totals
