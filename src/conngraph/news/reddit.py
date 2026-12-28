"""Reddit, through its official API (OAuth, an app of type "script" registered by the user).

Credentials are read from data/local/reddit.json ({"client_id": "...", "client_secret": "..."}) or the
environment (REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET). data/local/ is never committed. Without them the
crawler does nothing and says so.

Reddit users are private people: we keep a post's title, text, subreddit, date, score and link, never
the author's name or profile, and posts are only searched, never used as evidence on an edge.
"""

from __future__ import annotations

import base64
import json
import os
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

from ..sources.fetch import USER_AGENT, _ssl_context
from .index import NewsIndex

TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
API = "https://oauth.reddit.com"
DEFAULT_SUBREDDITS = ("Romania", "RoPolitics", "bucuresti", "cluj", "iasi", "timisoara", "brasov", "Constanta")


def credentials(path: str | Path = "data/local/reddit.json") -> tuple[str, str] | None:
    cid, secret = os.environ.get("REDDIT_CLIENT_ID"), os.environ.get("REDDIT_CLIENT_SECRET")
    if not (cid and secret) and Path(path).exists():
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        cid, secret = data.get("client_id"), data.get("client_secret")
    return (cid, secret) if cid and secret else None


def post_fields(child: dict) -> dict | None:
    """The parts of a post we keep. The author is dropped on purpose."""
    data = child.get("data", {})
    if child.get("kind") != "t3" or not data.get("permalink"):
        return None
    created = data.get("created_utc")
    return {
        "url": "https://www.reddit.com" + data["permalink"],
        "title": data.get("title"),
        "text": (data.get("selftext") or "").strip(),
        "published": time.strftime("%Y-%m-%d", time.gmtime(created)) if created else None,
        "extra": {"subreddit": data.get("subreddit"), "score": data.get("score"),
                  "comments": data.get("num_comments"), "link": data.get("url_overridden_by_dest")},
    }


class Reddit:
    def __init__(self, client_id: str, client_secret: str, delay: float = 1.1):
        self.client_id, self.client_secret = client_id, client_secret
        self.delay = delay
        self.token: str | None = None
        self._last = 0.0
        self._context = _ssl_context()

    def _request(self, url: str, data: bytes | None = None, headers: dict | None = None) -> dict:
        wait = self.delay - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()
        request = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT, **(headers or {})})
        with urllib.request.urlopen(request, timeout=60, context=self._context) as response:
            return json.loads(response.read().decode("utf-8"))

    def login(self) -> None:
        auth = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
        reply = self._request(TOKEN_URL, data=b"grant_type=client_credentials",
                              headers={"Authorization": f"Basic {auth}"})
        self.token = reply["access_token"]

    def search(self, subreddit: str, query: str, limit: int = 100, pages: int = 3) -> list[dict]:
        if not self.token:
            self.login()
        posts, after = [], None
        for _ in range(pages):
            params = {"q": query, "restrict_sr": "1", "sort": "new", "limit": str(limit), "t": "all"}
            if after:
                params["after"] = after
            reply = self._request(f"{API}/r/{subreddit}/search?{urllib.parse.urlencode(params)}",
                                  headers={"Authorization": f"bearer {self.token}"})
            children = reply.get("data", {}).get("children", [])
            posts += [p for p in (post_fields(c) for c in children) if p]
            after = reply.get("data", {}).get("after")
            if not after:
                break
        return posts


def crawl_reddit(index: NewsIndex, queries: list[str], subreddits: list[str] | None = None,
                 log: Callable[[str], None] = print) -> dict[str, int] | None:
    creds = credentials()
    if creds is None:
        run_id = index.start_run("reddit", "reddit.com")
        index.finish_run(run_id, "skipped", note="no API key yet: put client_id and client_secret in "
                                                 "data/local/reddit.json")
        log("reddit: skipped, no API key (data/local/reddit.json)")
        return None
    client = Reddit(*creds)
    totals = {"posts": 0, "added": 0}
    for sub in subreddits or DEFAULT_SUBREDDITS:
        run_id = index.start_run("reddit", f"r/{sub}")
        found = added = 0
        try:
            for query in queries:
                for post in client.search(sub, query):
                    found += 1
                    if index.add(source="reddit.com", crawler="reddit", kind="forum", tier=3, **post) is not None:
                        added += 1
            index.finish_run(run_id, "ok", found, added)
        except Exception as exc:  # noqa: BLE001
            index.finish_run(run_id, "failed", found, added, f"{type(exc).__name__}: {exc}")
        totals["posts"] += found
        totals["added"] += added
        log(f"reddit r/{sub}: {found} posts, {added} new")
    return totals
