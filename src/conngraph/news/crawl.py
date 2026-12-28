"""The press crawler: reads the sites in data/news_sites.yaml through their sitemaps and RSS feeds.

Rules, for every site:
- robots.txt is obeyed for our user agent (and its Crawl-delay, if longer than ours). If robots.txt
  cannot be read for a reason other than "not found", the site is skipped.
- A site that reserves text-and-data-mining rights (/.well-known/tdmrep.json, or a page's
  tdm-reservation / noai meta tag) is skipped, or that page is.
- One request at a time per site, at least ``delay`` seconds apart; HTTP 429 waits (see Fetcher).
- Sitemaps and feeds are read fresh each run; article pages are cached in raw/news/<site>/ and never
  downloaded twice.
"""

from __future__ import annotations

import json
import re
import threading
import urllib.parse
import urllib.robotparser
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import yaml
from bs4 import BeautifulSoup

from ..sources.fetch import USER_AGENT, Fetcher
from .extract import Link, parse_article, parse_feed
from .index import NewsIndex

FEED_PATHS = ("/feed", "/rss", "/feed/", "/rss.xml", "/feed.xml")
FALLBACK_SITEMAPS = ("/sitemap_index.xml", "/sitemap.xml", "/sitemap-index.xml")
_SKIP_SITEMAP = re.compile(r"(author|autor|categor|/tag|tags|topic|people|persoan|section|video|image|imagini|"
                           r"galer|page-sitemap|pages|static|eticheta|keyword|shows|emisiuni|users|taxonom|navigation|person)", re.I)
_SKIP_URL = re.compile(r"(/tag/|/tags/|/eticheta|/etichete/|/autor/|/author/|/category/|/categorie/|/page/\d|"
                       r"/video/|/galerie|/foto/|/search|/cauta|/wp-content/|/live/|/podcast|"
                       r"\.(jpg|jpeg|png|gif|pdf|mp3|mp4|webp)$)", re.I)
MIN_TEXT = 300


@dataclass
class Site:
    domain: str
    name: str
    kind: str
    tier: int
    path: str | None = None
    also: tuple[str, ...] = ()  # other hosts of the same outlet (romania.rferl.org for Europa Liberă)
    require: str | None = None  # a regex an article's path must match (to leave out e.g. audio archives)

    @property
    def host(self) -> str:
        return self.domain


def load_sites(path: str | Path = "data/news_sites.yaml") -> tuple[list[Site], list[dict[str, str]]]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    sites = [Site(**{k: v for k, v in s.items() if k in ("domain", "name", "kind", "tier", "path", "also", "require")})
             for s in data.get("sites", [])]
    return sites, data.get("skipped", [])


@dataclass
class SiteResult:
    site: str
    status: str = "ok"
    feeds: list[str] = field(default_factory=list)
    found: int = 0
    added: int = 0
    too_short: int = 0
    reserved: int = 0
    errors: int = 0
    note: str = ""


class SiteCrawler:
    def __init__(self, site: Site, index: NewsIndex, raw_dir: str | Path = "raw", delay: float = 1.5,
                 max_articles: int = 200, max_sitemaps: int = 8, log: Callable[[str], None] = print):
        self.site = site
        self.index = index
        self.fetcher = Fetcher(Path(raw_dir) / "news" / site.domain, delay=delay, retries=2, timeout=40)
        self.max_articles = max_articles
        self.max_sitemaps = max_sitemaps
        self.log = log
        self.robots: urllib.robotparser.RobotFileParser | None = None
        self.base = ""

    # -- network helpers ----------------------------------------------------------------------------

    def _get(self, url: str, fresh: bool = False, suffix: str = ".html") -> bytes:
        self.fetcher.refresh = fresh
        try:
            return self.fetcher.get(url, suffix=suffix).path.read_bytes()
        finally:
            self.fetcher.refresh = False

    def allowed(self, url: str) -> bool:
        return self.robots is None or self.robots.can_fetch(USER_AGENT, url)

    def _start(self) -> str | None:
        """Find the site's base URL and read robots.txt. Returns a reason to skip, or None."""
        last = ""
        for base in (f"https://www.{self.site.domain}", f"https://{self.site.domain}"):
            try:
                body = self._get(base + "/robots.txt", fresh=True, suffix=".txt")
            except OSError as exc:
                last = str(exc)
                if "404" in last:
                    self.base, self.robots = base, None
                    return None
                continue
            text = body.decode("utf-8", errors="replace")
            if "<html" in text[:500].lower():  # a page instead of robots.txt: treat as none
                self.base, self.robots = base, None
                return None
            robots = urllib.robotparser.RobotFileParser()
            robots.parse(text.splitlines())
            self.base, self.robots = base, robots
            delay = robots.crawl_delay(USER_AGENT)
            if delay and float(delay) > self.fetcher.delay:
                self.fetcher.delay = min(float(delay), 30.0)
            if not robots.can_fetch(USER_AGENT, base + "/"):
                return "robots.txt does not allow crawlers on this site"
            return None
        return f"robots.txt could not be read ({last})"

    def _tdm_reserved_site(self) -> bool:
        try:
            body = self._get(self.base + "/.well-known/tdmrep.json", fresh=True, suffix=".json")
        except OSError:
            return False
        try:
            rules = json.loads(body.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            return False
        for rule in rules if isinstance(rules, list) else []:
            if str(rule.get("tdm-reservation")) == "1" and rule.get("location", "/") in ("/", "*", "/*", ""):
                return True
        return False

    # -- discovery ----------------------------------------------------------------------------------

    def discover(self, result: SiteResult) -> list[Link]:
        roots = [s for s in (self.robots.site_maps() or [] if self.robots else [])]
        roots = [r for r in roots if not _SKIP_SITEMAP.search(r)]
        if not roots:
            roots = [self.base + p for p in FALLBACK_SITEMAPS]
        articles: dict[str, Link] = {}
        read = 0
        queue = list(roots)
        while queue and read < self.max_sitemaps:
            url = queue.pop(0)
            try:
                links = parse_feed(self._get(url, fresh=True, suffix=".xml"))
            except Exception:  # noqa: BLE001 - one broken sitemap must not stop the site
                continue
            read += 1
            if not links:
                continue
            result.feeds.append(url)
            is_child = [l.is_index or l.url.endswith((".xml", ".xml.gz")) for l in links]
            children = [l for l, child in zip(links, is_child) if child]
            pages = [l for l, child in zip(links, is_child) if not child]
            if children:
                children = [c for c in children if not _SKIP_SITEMAP.search(c.url)]
                if self.site.path:
                    children = [c for c in children if self.site.path in urllib.parse.urlsplit(c.url).path]
                children.sort(key=self._sitemap_rank, reverse=True)
                take = max(4, self.max_sitemaps // 2)
                queue = [c.url for c in children[:take]] + queue  # the newest few, depth first
            for link in pages:
                articles.setdefault(link.url, link)
        if len(articles) < self.max_articles:
            for path in FEED_PATHS:
                try:
                    links = parse_feed(self._get(self.base + path, fresh=True, suffix=".xml"))
                except Exception:  # noqa: BLE001
                    continue
                if links:
                    result.feeds.append(self.base + path)
                    for link in links:
                        articles.setdefault(link.url, link)
                    break
        if not articles:
            # No sitemap and no feed: the article links on the home page (only the newest, but better than none).
            try:
                home = self._get(self.base + "/", fresh=True)
                soup = BeautifulSoup(home, "html.parser")
                for a in soup.find_all("a", href=True):
                    url = urllib.parse.urljoin(self.base + "/", a["href"]).split("#")[0]
                    slug = urllib.parse.urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1]
                    if slug.count("-") >= 3:
                        articles.setdefault(url, Link(url))
                if articles:
                    result.feeds.append(self.base + "/ (home page links)")
            except Exception:  # noqa: BLE001
                pass
        return [l for l in articles.values() if self._is_article(l.url)]

    @staticmethod
    def _sitemap_rank(link: Link) -> tuple:
        """News sitemaps first, then post/article ones; newest first (by lastmod, then by the
        numbers in the name: wp-sitemap-posts-post-12 is newer than -11, 2026-12 than 2026-11)."""
        name = link.url.lower()
        kind = 2 if "news" in name else 1 if re.search(r"post|artic|stiri|story", name) else 0
        numbers = tuple(int(n) for n in re.findall(r"\d+", urllib.parse.urlsplit(name).path))
        return (kind, (link.lastmod or "")[:10], numbers)

    def _is_article(self, url: str) -> bool:
        parts = urllib.parse.urlsplit(url)
        host = parts.netloc.lower()
        if not any(host == d or host.endswith("." + d) for d in (self.site.domain, *self.site.also)):
            return False
        if self.site.path and not parts.path.startswith(self.site.path):
            return False
        if self.site.require and not re.search(self.site.require, parts.path):
            return False
        return len(parts.path) > 15 and not _SKIP_URL.search(parts.path) and self.allowed(url)

    # -- the crawl ----------------------------------------------------------------------------------

    def run(self) -> SiteResult:
        result = SiteResult(self.site.domain)
        run_id = self.index.start_run("press", self.site.domain)
        try:
            reason = self._start()
            if reason is None and self._tdm_reserved_site():
                reason = "the site reserves text-and-data-mining rights (tdmrep.json)"
            if reason:
                result.status, result.note = "skipped", reason
                return result
            links = self.discover(result)
            result.found = len(links)
            known = self.index.known_urls(self.site.domain)
            todo = [l for l in links if l.url not in known]
            todo.sort(key=lambda l: l.lastmod or "", reverse=True)
            for link in todo[:self.max_articles]:
                try:
                    article = parse_article(self._get(link.url))
                except Exception as exc:  # noqa: BLE001
                    result.errors += 1
                    if result.errors >= 10 and result.added == 0:
                        refused = "403" in str(exc)
                        result.status = "failed"
                        result.note = ("the site refuses our requests (HTTP 403)" if refused
                                       else "stopped: 10 pages failed and none worked")
                        break
                    continue
                if article.tdm_reserved:
                    result.reserved += 1
                    continue
                if len(article.text) < MIN_TEXT or article.is_listing:
                    result.too_short += 1
                    continue
                self.index.add(url=link.url, source=self.site.domain, crawler="press", kind=self.site.kind,
                               tier=self.site.tier, title=article.title or link.title,
                               published=article.published or link.lastmod, text=article.text,
                               extra={"site": self.site.name})
                result.added += 1
            if not result.feeds:
                result.status, result.note = "failed", "no sitemap or feed found"
            elif result.added == 0 and not todo:
                result.note = result.note or "nothing new"
        except Exception as exc:  # noqa: BLE001 - report, don't crash the other sites
            result.status, result.note = "failed", f"{type(exc).__name__}: {exc}"
        finally:
            note = result.note
            details = (f"feeds: {len(result.feeds)}; too short: {result.too_short}; reserved: {result.reserved}; "
                       f"errors: {result.errors}")
            self.index.finish_run(run_id, result.status, result.found, result.added,
                                  f"{note}. {details}" if note else details)
            self.log(f"{self.site.domain}: {result.status}, {result.added} added of {result.found} found"
                     + (f" ({result.note})" if result.note else ""))
        return result


def crawl_sites(sites: list[Site], index: NewsIndex, raw_dir: str | Path = "raw", delay: float = 1.5,
                max_articles: int = 200, workers: int = 10, log: Callable[[str], None] = print,
                max_sitemaps: int = 8) -> list[SiteResult]:
    """Every site in parallel (each one politely, one request at a time)."""
    lock = threading.Lock()

    def say(message: str) -> None:
        with lock:
            log(message)

    def one(site: Site) -> SiteResult:
        return SiteCrawler(site, index, raw_dir, delay, max_articles, max_sitemaps, log=say).run()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(one, sites))


def generic_site(domain: str) -> Site:
    """A site that is not in the list (a GDELT link): lowest tier, only for search."""
    return Site(domain=domain, name=domain, kind="other", tier=3)


def site_for(url: str, sites: dict[str, Site]) -> Site:
    host = urllib.parse.urlsplit(url).netloc.lower().removeprefix("www.")
    for domain, site in sites.items():
        if host == domain or host.endswith("." + domain):
            return site
    return generic_site(host)


def fetch_pages(urls: list[str], sites: dict[str, Site], index: NewsIndex, crawler: str,
                raw_dir: str | Path = "raw", delay: float = 1.5, workers: int = 8,
                log: Callable[[str], None] = print) -> dict[str, Any]:
    """Fetch the text of known links (from GDELT), grouped by site, obeying each site's robots.txt."""
    by_site: dict[str, list[str]] = {}
    for url in urls:
        by_site.setdefault(site_for(url, sites).domain, []).append(url)
    totals = {"added": 0, "skipped_sites": 0}
    lock = threading.Lock()

    def one(domain: str) -> None:
        site = sites.get(domain) or generic_site(domain)
        crawler_ = SiteCrawler(site, index, raw_dir, delay, log=lambda m: None)
        if crawler_._start() or crawler_._tdm_reserved_site():
            with lock:
                totals["skipped_sites"] += 1
            return
        for url in by_site[domain]:
            if not crawler_.allowed(url):
                continue
            try:
                article = parse_article(crawler_._get(url))
            except Exception:  # noqa: BLE001
                continue
            if article.tdm_reserved or article.is_listing or len(article.text) < MIN_TEXT:
                continue
            if index.add(url=url, source=site.domain, crawler=crawler, kind=site.kind, tier=site.tier,
                         title=article.title, published=article.published, text=article.text) is not None:
                with lock:
                    totals["added"] += 1

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(one, by_site))
    log(f"{crawler}: {totals['added']} pages read from {len(by_site)} sites "
        f"({totals['skipped_sites']} sites skipped by their rules)")
    return totals
