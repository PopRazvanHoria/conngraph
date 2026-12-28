"""Reading sitemaps, RSS feeds and article pages. No network here: these take bytes and return data."""

from __future__ import annotations

import gzip
import json
import re
from dataclasses import dataclass
from typing import Any
from xml.etree import ElementTree

from bs4 import BeautifulSoup


def ungzip(body: bytes) -> bytes:
    return gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body


@dataclass
class Link:
    url: str
    lastmod: str | None = None
    title: str | None = None
    is_index: bool = False


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_feed(body: bytes) -> list[Link]:
    """A sitemap index, a sitemap (incl. Google News sitemaps), an RSS or an Atom feed."""
    body = ungzip(body).strip()
    try:
        root = ElementTree.fromstring(body)
    except ElementTree.ParseError:
        # Some feeds have junk before the XML declaration or bad entities: try BeautifulSoup.
        return _parse_feed_loose(body)
    kind = _local(root.tag)
    links: list[Link] = []
    if kind in ("sitemapindex", "urlset"):
        for entry in root:
            fields: dict = {}
            for c in entry.iter():  # the entry's own <loc> comes before an <image:loc> inside it
                fields.setdefault(_local(c.tag), c)
            loc = fields.get("loc")
            if loc is None or not (loc.text or "").strip():
                continue
            lastmod = fields.get("lastmod") if "lastmod" in fields else fields.get("publication_date")
            title = fields.get("title")
            links.append(Link(loc.text.strip(), (lastmod.text or "").strip() if lastmod is not None else None,
                              (title.text or "").strip() if title is not None else None,
                              is_index=kind == "sitemapindex"))
    elif kind in ("rss", "RDF"):
        for item in root.iter():
            if _local(item.tag) != "item":
                continue
            fields = {_local(c.tag): (c.text or "").strip() for c in item}
            if fields.get("link"):
                links.append(Link(fields["link"], fields.get("pubDate") or fields.get("date"), fields.get("title")))
    elif kind == "feed":
        for entry in root:
            if _local(entry.tag) != "entry":
                continue
            href, date, title = None, None, None
            for c in entry:
                name = _local(c.tag)
                if name == "link" and c.get("rel", "alternate") == "alternate":
                    href = c.get("href")
                elif name in ("published", "updated") and not date:
                    date = (c.text or "").strip()
                elif name == "title":
                    title = (c.text or "").strip()
            if href:
                links.append(Link(href, date, title))
    return links


def _parse_feed_loose(body: bytes) -> list[Link]:
    soup = BeautifulSoup(body, "html.parser")
    links = []
    for tag, is_index in (("sitemap", True), ("url", False)):
        for entry in soup.find_all(tag):
            loc = entry.find("loc")
            if loc and loc.get_text(strip=True):
                mod = entry.find("lastmod") or entry.find(re.compile("publication_date"))
                links.append(Link(loc.get_text(strip=True), mod.get_text(strip=True) if mod else None,
                                  is_index=is_index))
    for item in soup.find_all("item"):
        link = item.find("link")
        url = (link.get_text(strip=True) or (link.next_sibling or "").strip()) if link else ""
        if url:
            date = item.find("pubdate") or item.find("pubDate")
            title = item.find("title")
            links.append(Link(url, date.get_text(strip=True) if date else None,
                              title.get_text(strip=True) if title else None))
    return links


# -- articles -----------------------------------------------------------------------------------------

_BOILERPLATE = re.compile(
    r"(cookie|abonează|aboneaza|newsletter|toate drepturile|copyright|©|citește și|citeste si|"
    r"urmărește-ne|urmareste-ne|descarcă aplicația|publicitate|foto:|sursa foto)", re.I)


@dataclass
class Article:
    title: str | None
    published: str | None
    text: str
    tdm_reserved: bool
    description: str | None = None
    is_listing: bool = False  # a section or archive page, not an article


def _json_ld(soup: BeautifulSoup) -> list[dict[str, Any]]:
    found = []
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            item = stack.pop()
            if isinstance(item, dict):
                if "@graph" in item and isinstance(item["@graph"], list):
                    stack.extend(item["@graph"])
                found.append(item)
            elif isinstance(item, list):
                stack.extend(item)
    return found


def _meta(soup: BeautifulSoup, *names: str) -> str | None:
    for name in names:
        tag = soup.find("meta", attrs={"property": name}) or soup.find("meta", attrs={"name": name}) \
            or soup.find("meta", attrs={"itemprop": name})
        if tag and tag.get("content", "").strip():
            return tag["content"].strip()
    return None


def tdm_reserved(soup: BeautifulSoup) -> bool:
    """The page reserves text-and-data-mining rights (TDMRep meta tag, or robots noai)."""
    tag = soup.find("meta", attrs={"name": "tdm-reservation"})
    if tag and tag.get("content", "").strip() == "1":
        return True
    for robots in soup.find_all("meta", attrs={"name": re.compile(r"^robots$", re.I)}):
        if re.search(r"\bnoai\b", robots.get("content", ""), re.I):
            return True
    return False


def parse_article(body: bytes) -> Article:
    soup = BeautifulSoup(body, "html.parser")
    reserved = tdm_reserved(soup)
    ld = [x for x in _json_ld(soup) if str(x.get("@type", "")).lower().endswith(("article", "newsarticle",
                                                                                   "reportagenewsarticle"))
          or "articleBody" in x]
    title = _meta(soup, "og:title", "twitter:title")
    published = _meta(soup, "article:published_time", "datePublished", "pubdate", "publish-date", "date")
    text = ""
    for item in ld:
        title = title or item.get("headline")
        published = published or item.get("datePublished")
        body_text = item.get("articleBody")
        if isinstance(body_text, str) and len(body_text) > len(text):
            text = body_text
    if not published:
        time_tag = soup.find("time", attrs={"datetime": True})
        published = time_tag["datetime"] if time_tag else None
    if not title and soup.find("h1"):
        title = soup.find("h1").get_text(" ", strip=True)
    if len(text) < 300:
        text = _paragraphs(soup)
    og_type = (_meta(soup, "og:type") or "").lower()
    listing = og_type in ("website", "profile") and not ld
    return Article(title=_clean(title), published=published, text=text.strip(), tdm_reserved=reserved,
                   description=_meta(soup, "og:description", "description"), is_listing=listing)


def _paragraphs(soup: BeautifulSoup) -> str:
    for tag in soup(["script", "style", "noscript", "nav", "footer", "header", "aside", "form", "figure"]):
        tag.decompose()
    main = soup.find("main")
    containers = soup.find_all("article") + ([main] if main else []) + [soup.body or soup]
    best = ""
    for container in containers:
        if container is None:
            continue
        paras = [p.get_text(" ", strip=True) for p in container.find_all("p")]
        paras = [p for p in paras if len(p) > 40 and not _BOILERPLATE.search(p[:80])]
        joined = "\n\n".join(dict.fromkeys(paras))
        if len(joined) >= 500:
            return joined  # the article (or main) element: the narrowest one that holds the story
        if len(joined) > len(best):
            best = joined
    return best


def _clean(text: str | None) -> str | None:
    if not text:
        return None
    return re.sub(r"\s+", " ", text).strip() or None
