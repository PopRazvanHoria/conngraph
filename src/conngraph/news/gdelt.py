"""GDELT: a free, open index of the world's online news (api.gdeltproject.org, DOC 2.0 API).

GDELT gives links, titles, dates and the outlet for articles that match a query, from 2017 on, up to
250 per request. We ask month by month, so a long period is covered, and keep each link as a document
with its title only. ``fetch_pages`` (crawl.py) can then read the text from sites that allow it.
GDELT asks for at most one request every 5 seconds.
"""

from __future__ import annotations

import json
import time
import urllib.parse
from datetime import date, timedelta
from pathlib import Path
from typing import Callable

from ..sources.fetch import Fetcher
from .index import NewsIndex

API = "https://api.gdeltproject.org/api/v2/doc/doc"


def windows(start: date, end: date, days: int = 30) -> list[tuple[date, date]]:
    out = []
    while start < end:
        stop = min(start + timedelta(days=days), end)
        out.append((start, stop))
        start = stop
    return out


def query_url(query: str, start: date, end: date, max_records: int = 250) -> str:
    params = {
        "query": query,
        "mode": "artlist",
        "format": "json",
        "maxrecords": str(max_records),
        "sort": "datedesc",
        "startdatetime": start.strftime("%Y%m%d000000"),
        "enddatetime": end.strftime("%Y%m%d000000"),
    }
    return API + "?" + urllib.parse.urlencode(params)


def fold_query(query: str) -> str:
    import unicodedata
    text = unicodedata.normalize("NFKD", query)
    return "".join(c for c in text if not unicodedata.combining(c))


def parse(body: bytes) -> list[dict[str, str]]:
    text = body.decode("utf-8", errors="replace").strip()
    if not text.startswith("{"):
        return []  # GDELT answers errors ("query too short", rate limit) as plain text
    try:
        return json.loads(text).get("articles", []) or []
    except json.JSONDecodeError:
        return []


def _date(seen: str) -> str | None:
    # seendate: 20261221T143000Z
    return f"{seen[:4]}-{seen[4:6]}-{seen[6:8]}" if len(seen) >= 8 and seen[:8].isdigit() else None


def crawl_gdelt(index: NewsIndex, queries: list[str], start: date, end: date, raw_dir: str | Path = "raw",
                window_days: int = 30, romanian_only: bool = True,
                log: Callable[[str], None] = print) -> dict[str, int]:
    fetcher = Fetcher(Path(raw_dir) / "gdelt", delay=10.0, retries=2)
    totals = {"requests": 0, "links": 0, "added": 0}
    for query in queries:
        run_id = index.start_run("gdelt", query)
        # GDELT matches words without their diacritics ("Calin", not "Călin").
        plain = fold_query(query)
        q = plain if not romanian_only else f"{plain} sourcelang:romanian"
        added = found = 0
        failed = ""
        for a, b in windows(start, end, window_days):
            try:
                doc = fetcher.get(query_url(q, a, b), suffix=".json")
            except OSError as exc:
                failed = str(exc)
                continue
            body = doc.path.read_bytes()
            if not body.lstrip().startswith(b"{"):
                # "Please limit requests…": not an answer. Forget it (so a later run asks again) and slow down.
                doc.path.unlink(missing_ok=True)
                doc.path.with_suffix("").with_suffix(".meta.json").unlink(missing_ok=True)
                failed = body[:120].decode("utf-8", errors="replace")
                time.sleep(120)
                continue
            totals["requests"] += 1
            for art in parse(body):
                url = art.get("url")
                if not url:
                    continue
                found += 1
                domain = (art.get("domain") or urllib.parse.urlsplit(url).netloc).lower().removeprefix("www.")
                if index.add(url=url, source=domain, crawler="gdelt", kind="other", tier=3,
                             title=art.get("title"), published=_date(art.get("seendate", "")), text="",
                             extra={"gdelt_query": query, "language": art.get("language"),
                                    "country": art.get("sourcecountry")}) is not None:
                    added += 1
        totals["links"] += found
        totals["added"] += added
        index.finish_run(run_id, "ok" if not failed else "failed", found, added, failed)
        log(f"gdelt '{query}': {found} links, {added} new")
    return totals
