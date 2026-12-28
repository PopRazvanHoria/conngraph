"""The local search index: every document the crawlers keep, searchable with SQLite FTS5.

One file, data/news.db (git-ignored, like the graph). A document is an article, a Parliament speech, a
Reddit post or a GDELT link. Its full text stays on this machine: only facts, links and short quotes
from it are ever published (see README, License).
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY,
    url TEXT NOT NULL UNIQUE,
    source TEXT NOT NULL,          -- site domain, 'cdep-steno', 'reddit', 'gdelt'
    crawler TEXT NOT NULL,         -- which crawler kept it
    kind TEXT NOT NULL,            -- agency, press, investigative, regional, tabloid, satire, self, official, forum
    tier INTEGER NOT NULL,
    title TEXT,
    published TEXT,                -- ISO date or datetime as the source gives it
    text TEXT NOT NULL DEFAULT '',
    extra TEXT NOT NULL DEFAULT '{}',
    fetched_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS documents_source ON documents(source);
CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(
    title, text, content='documents', content_rowid='id', tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS documents_ai AFTER INSERT ON documents BEGIN
    INSERT INTO documents_fts(rowid, title, text) VALUES (new.id, new.title, new.text);
END;
CREATE TRIGGER IF NOT EXISTS documents_ad AFTER DELETE ON documents BEGIN
    INSERT INTO documents_fts(documents_fts, rowid, title, text) VALUES ('delete', old.id, old.title, old.text);
END;
CREATE TRIGGER IF NOT EXISTS documents_au AFTER UPDATE ON documents BEGIN
    INSERT INTO documents_fts(documents_fts, rowid, title, text) VALUES ('delete', old.id, old.title, old.text);
    INSERT INTO documents_fts(rowid, title, text) VALUES (new.id, new.title, new.text);
END;
CREATE TABLE IF NOT EXISTS mentions (
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    node_id TEXT NOT NULL,
    how TEXT NOT NULL,             -- 'name' (named in the text) or 'speaker' (the person speaking)
    count INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (document_id, node_id, how)
);
CREATE INDEX IF NOT EXISTS mentions_node ON mentions(node_id);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    crawler TEXT NOT NULL,
    source TEXT NOT NULL,
    started TEXT NOT NULL,
    finished TEXT,
    status TEXT NOT NULL,          -- ok, skipped, failed
    found INTEGER NOT NULL DEFAULT 0,
    added INTEGER NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT ''
);
"""


def iso_date(value: str | None) -> str | None:
    """A date as the source gives it (ISO, or RSS's "Wed, 16 Dec 2026 10:00:00 +0200") as ISO 8601."""
    if not value:
        return None
    value = value.strip()
    import re
    if re.match(r"^\d{4}-\d{2}-\d{2}", value):
        return value
    from email.utils import parsedate_to_datetime
    try:
        return parsedate_to_datetime(value).isoformat()
    except (TypeError, ValueError, IndexError):
        return value


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class NewsIndex:
    def __init__(self, path: str | Path = "data/news.db"):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, timeout=60, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()  # one connection, shared by the crawler threads
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> "NewsIndex":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- documents ---------------------------------------------------------------------------------

    def _has(self, url: str) -> bool:
        return self.db.execute("SELECT 1 FROM documents WHERE url = ?", (url,)).fetchone() is not None

    def _known_urls(self, source: str) -> set[str]:
        return {r[0] for r in self.db.execute("SELECT url FROM documents WHERE source = ?", (source,))}

    def _add(self, *, url: str, source: str, crawler: str, kind: str, tier: int, title: str | None,
            published: str | None, text: str, extra: dict[str, Any] | None = None) -> int | None:
        """Add a document, or fill in the text of one known only by its link. Returns its id if changed."""
        published = iso_date(published)
        row = self.db.execute("SELECT id, text FROM documents WHERE url = ?", (url,)).fetchone()
        extra_json = json.dumps(extra or {}, ensure_ascii=False)
        with self.db:
            if row is None:
                cur = self.db.execute(
                    "INSERT INTO documents (url, source, crawler, kind, tier, title, published, text, extra, "
                    "fetched_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (url, source, crawler, kind, tier, title, published, text, extra_json, now()))
                return cur.lastrowid
            if text and not row["text"]:
                self.db.execute("UPDATE documents SET text = ?, title = COALESCE(?, title), kind = ?, tier = ?, "
                                "source = ?, published = COALESCE(published, ?), fetched_at = ? WHERE id = ?",
                                (text, title, kind, tier, source, published, now(), row["id"]))
                return row["id"]
        return None

    def _set_mentions(self, document_id: int, found: Iterable[tuple[str, str, int]]) -> None:
        with self.db:
            self.db.execute("DELETE FROM mentions WHERE document_id = ? AND how = 'name'", (document_id,))
            self.db.executemany(
                "INSERT OR REPLACE INTO mentions (document_id, node_id, how, count) VALUES (?,?,?,?)",
                [(document_id, node, how, count) for node, how, count in found])

    def _set_speaker(self, document_id: int, node_id: str) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO mentions (document_id, node_id, how, count) VALUES (?,?,?,1)",
                            (document_id, node_id, "speaker"))

    # -- runs (what each crawler did, for the report) ----------------------------------------------

    def _start_run(self, crawler: str, source: str) -> int:
        with self.db:
            return self.db.execute("INSERT INTO runs (crawler, source, started, status) VALUES (?,?,?,?)",
                                   (crawler, source, now(), "running")).lastrowid

    def _finish_run(self, run_id: int, status: str, found: int = 0, added: int = 0, note: str = "") -> None:
        with self.db:
            self.db.execute("UPDATE runs SET finished = ?, status = ?, found = ?, added = ?, note = ? WHERE id = ?",
                            (now(), status, found, added, note[:2000], run_id))

    # -- search -------------------------------------------------------------------------------------

    def _search(self, query: str, limit: int = 20, source: str | None = None,
               min_tier: int | None = None) -> list[sqlite3.Row]:
        """Full-text search. Plain words match all of them; "quotes" match a phrase; diacritics are ignored."""
        sql = ("SELECT d.id, d.url, d.source, d.kind, d.tier, d.title, d.published, "
               "snippet(documents_fts, 1, '[', ']', ' … ', 18) AS snippet "
               "FROM documents_fts JOIN documents d ON d.id = documents_fts.rowid "
               "WHERE documents_fts MATCH ?")
        params: list[Any] = [fts_query(query)]
        if source:
            sql += " AND d.source = ?"
            params.append(source)
        if min_tier:
            sql += " AND d.tier <= ?"
            params.append(min_tier)
        sql += " ORDER BY bm25(documents_fts, 5.0, 1.0), d.published DESC LIMIT ?"
        params.append(limit)
        return self.db.execute(sql, params).fetchall()

    def _stats(self) -> dict[str, Any]:
        q = self.db.execute
        return {
            "documents": q("SELECT COUNT(*) FROM documents").fetchone()[0],
            "with_text": q("SELECT COUNT(*) FROM documents WHERE text != ''").fetchone()[0],
            "by_crawler": dict(q("SELECT crawler, COUNT(*) FROM documents GROUP BY crawler").fetchall()),
            "by_source": dict(q("SELECT source, COUNT(*) FROM documents GROUP BY source ORDER BY 2 DESC").fetchall()),
            "mentions": q("SELECT COUNT(*) FROM mentions").fetchone()[0],
        }

    # Every call goes through the lock: the crawler threads share this one connection.
    def has(self, *a, **k):
        with self.lock:
            return self._has(*a, **k)

    def known_urls(self, *a, **k):
        with self.lock:
            return self._known_urls(*a, **k)

    def add(self, *a, **k):
        with self.lock:
            return self._add(*a, **k)

    def set_mentions(self, *a, **k):
        with self.lock:
            return self._set_mentions(*a, **k)

    def set_speaker(self, *a, **k):
        with self.lock:
            return self._set_speaker(*a, **k)

    def start_run(self, *a, **k):
        with self.lock:
            return self._start_run(*a, **k)

    def finish_run(self, *a, **k):
        with self.lock:
            return self._finish_run(*a, **k)

    def search(self, *a, **k):
        with self.lock:
            return self._search(*a, **k)

    def stats(self, *a, **k):
        with self.lock:
            return self._stats(*a, **k)


def fts_query(text: str) -> str:
    """Turn what a person types into a safe FTS5 query: words ANDed, "phrases" kept, OR kept."""
    import re
    parts = re.findall(r'"[^"]+"|\S+', text)
    out = []
    for part in parts:
        if part.upper() == "OR":
            out.append("OR")
        elif part.startswith('"'):
            out.append('"' + part.strip('"').replace('"', "") + '"')
        else:
            word = re.sub(r"[^\w*]", " ", part).strip()
            out.extend(f'"{w}"' for w in word.split() if w)
    return " ".join(out) or '""'
