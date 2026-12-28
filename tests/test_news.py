"""The crawlers' parsing, the search index and name matching (no network)."""

import gzip

from conngraph.news.crawl import Site, SiteCrawler
from conngraph.news.extract import Link, parse_article, parse_feed
from conngraph.news.gdelt import parse as parse_gdelt, windows
from conngraph.news.index import NewsIndex, fts_query
from conngraph.news.mentions import Matcher, fold, name_forms
from conngraph.news.reddit import post_fields
from conngraph.news.senate import sittings, split_speeches
from conngraph.news.steno import parse_sitting

SITEMAP_INDEX = b"""<?xml version="1.0"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<sitemap><loc>https://x.ro/sitemap-1.xml</loc><lastmod>2026-11-01</lastmod></sitemap>
<sitemap><loc>https://x.ro/sitemap-2.xml</loc><lastmod>2026-12-01</lastmod></sitemap></sitemapindex>"""

NEWS_SITEMAP = b"""<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"
 xmlns:news="http://www.google.com/schemas/sitemap-news/0.9" xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">
<url><loc>https://x.ro/stiri/un-articol-lung-123</loc>
<image:image><image:loc>https://x.ro/img/1.jpg</image:loc></image:image>
<news:news><news:publication_date>2026-12-20T10:00:00Z</news:publication_date><news:title>Titlu</news:title></news:news>
</url></urlset>"""

RSS = b"""<rss version="2.0"><channel><item><title>T</title><link>https://x.ro/a/1-un-articol</link>
<pubDate>Mon, 21 Dec 2026 10:00:00 +0200</pubDate></item></channel></rss>"""


def test_feeds():
    links = parse_feed(SITEMAP_INDEX)
    assert [l.is_index for l in links] == [True, True]
    news = parse_feed(gzip.compress(NEWS_SITEMAP))
    assert news[0].url == "https://x.ro/stiri/un-articol-lung-123"  # not the image
    assert news[0].lastmod.startswith("2026-12-20") and news[0].title == "Titlu"
    assert parse_feed(RSS)[0].url == "https://x.ro/a/1-un-articol"


def test_article_and_tdm_reservation():
    body = ("<html><head><meta property='og:title' content='Un titlu'>"
            "<meta property='article:published_time' content='2026-12-21T09:00:00Z'></head><body>"
            "<article>" + "".join(f"<p>Paragraful {i} spune ceva destul de lung despre Călin Georgescu.</p>"
                                  for i in range(20)) + "</article></body></html>").encode()
    article = parse_article(body)
    assert article.title == "Un titlu" and article.published.startswith("2026-12-21")
    assert "Paragraful 3" in article.text and not article.tdm_reserved
    reserved = parse_article(b"<html><head><meta name='tdm-reservation' content='1'></head><body></body></html>")
    assert reserved.tdm_reserved


def test_sitemap_rank_prefers_news_and_newest():
    links = [Link("https://x.ro/wp-sitemap-posts-post-9.xml"), Link("https://x.ro/wp-sitemap-posts-post-12.xml"),
             Link("https://x.ro/news-sitemap.xml"), Link("https://x.ro/misc.xml")]
    ranked = sorted(links, key=SiteCrawler._sitemap_rank, reverse=True)
    assert [l.url.rsplit("/", 1)[1] for l in ranked[:2]] == ["news-sitemap.xml", "wp-sitemap-posts-post-12.xml"]


def test_article_filter_keeps_site_and_path(tmp_path):
    with NewsIndex(":memory:") as index:
        crawler = SiteCrawler(Site("dw.com", "DW", "agency", 1, path="/ro/"), index, tmp_path)
        assert crawler._is_article("https://www.dw.com/ro/un-titlu-lung/a-80303552")
        assert not crawler._is_article("https://www.dw.com/de/ein-titel-lang/a-80303552")
        assert not crawler._is_article("https://www.dw.com/ro/tag/romania-politica")
        alias = SiteCrawler(Site("romania.europalibera.org", "EL", "agency", 1, also=("romania.rferl.org",)),
                            index, tmp_path)
        assert alias._is_article("https://romania.rferl.org/a/33919133.html")


def test_index_search_ignores_diacritics():
    with NewsIndex(":memory:") as index:
        doc = index.add(url="https://x.ro/1", source="x.ro", crawler="press", kind="press", tier=1,
                        title="Decizie în dosarul Georgescu", published="2026-12-21",
                        text="Curtea de Apel București a respins contestația lui Călin Georgescu.")
        assert doc
        assert index.add(url="https://x.ro/1", source="x.ro", crawler="press", kind="press", tier=1,
                         title=None, published=None, text="again") is None  # known, has text: unchanged
        hits = index.search("calin georgescu bucuresti")
        assert len(hits) == 1 and "[" in hits[0]["snippet"]
        assert index.search('"Apel Bucuresti"') and not index.search('"Bucuresti Apel"')
        assert fts_query('Potra OR "Dubai" x"y') == '"Potra" OR "Dubai" "x" "y"'


def test_mentions_full_and_short_names():
    assert ("george", "simion") in name_forms("George-Nicolae Simion")
    assert ("marcel", "ciolacu") in name_forms("Ion-Marcel Ciolacu")
    assert ("kelemen", "hunor") in name_forms("Hunor Kelemen")
    assert ("laura", "vicol") in name_forms("Laura-Cătălina Vicol-Ciorbă")
    assert fold("Ştefan Ţiriac") == fold("Ștefan Țiriac")
    matcher = Matcher([("p:1", "George-Nicolae Simion"), ("p:2", "Ion Popescu"), ("p:3", "Ion Popescu"),
                       ("p:4", "Călin Georgescu")])
    found = matcher.find("George Simion l-a susținut pe Calin Georgescu. Ion Popescu a tăcut. Simion a plecat.")
    assert found == {"p:1": 1, "p:4": 1}  # Ion Popescu is two people: not matched


def test_stenogram_speeches_tied_to_profiles():
    html = ("<html><head><title>Şedinţa din 21 decembrie 2026</title></head><body><div id='olddiv'>"
            "<p><b><a href='/ords/pls/parlam/structura2015.mp?idm=157&amp;cam=2&amp;leg=2024'>Domnul Bogdan-Gruia Ivan</a></b>:"
            "<p>Bună ziua, doamnelor şi domnilor deputaţi! Declar deschisă şedinţa de astăzi a Camerei Deputaţilor."
            "<p><b><a href='/ords/pls/parlam/structura2015.mp?idm=264&amp;cam=2&amp;leg=2024'>Domnul Alexandru Rafila</a></b>:"
            "<p>Mulţumesc, domnule preşedinte. În temeiul art. 95 din Regulamentul Camerei Deputaţilor, republicat."
            "</div></body></html>").encode()
    title, speeches = parse_sitting(html)
    assert "21 decembrie" in title
    assert [(s["speaker"], s["idm"]) for s in speeches] == [("Bogdan-Gruia Ivan", "157"), ("Alexandru Rafila", "264")]
    assert speeches[1]["text"].startswith("Mulţumesc")


def test_gdelt_and_reddit_parsing():
    from datetime import date
    assert len(windows(date(2026, 1, 1), date(2026, 3, 1), 30)) == 2
    assert parse_gdelt(b"Please limit requests") == []
    assert parse_gdelt(b'{"articles":[{"url":"https://x.ro/a","seendate":"20261221T100000Z"}]}')[0]["url"]
    post = post_fields({"kind": "t3", "data": {"permalink": "/r/Romania/comments/abc/t/", "title": "T",
                                               "selftext": "text", "author": "someone", "created_utc": 1766000000,
                                               "subreddit": "Romania", "score": 5}})
    assert post["url"].startswith("https://www.reddit.com/r/Romania/")
    assert "someone" not in str(post)  # authors are never kept


def test_senate_pdf_list_and_speeches():
    page = (b"<a href='PAGINI/Stenograme/Stenograme_2026/Plen/26.12.16_1.pdf'>16</a>"
            b"<a href='PAGINI/Stenograme/Stenograme_2026/Plen/26.03.11 comuna.pdf'>11 c</a>"
            b"<a href='PAGINI/Stenograme/Stenograme2018/18.01.29 comuna.pdf'>29 c</a>")
    found = sittings(page)
    assert found[0] == ("https://www.senat.ro/PAGINI/Stenograme/Stenograme_2026/Plen/26.12.16_1.pdf", "2026-12-16")
    assert found[1][0].endswith("26.03.11%20comuna.pdf")
    assert found[2][1] == "2018-01-29"  # the older folder layout
    text = ("Domnul Mircea Abrudean:\nDoamnelor şi domnilor senatori, declar deschisă ședința plenului Senatului "
            "de astăzi, 16 decembrie, și vă rog să luați loc.\nDoamna Ana Popescu:\nMulțumesc, domnule "
            "președinte. Aș solicita suplimentarea ordinii de zi cu un proiect de lege important.\n")
    speeches = split_speeches(text)
    assert [s["speaker"] for s in speeches] == ["Mircea Abrudean", "Ana Popescu"]


def test_video_list_and_blocks():
    from conngraph.news.video import blocks, clock, list_videos
    page = (b"<a href='/u02/plen/2026/20261223.mp4'>desc</a><a href='/u02/plen/2026/20261222dep.mp4'>desc</a>"
            b"<video src='/u02/plen/2026/20261223.mp4'></video>")
    videos = list_videos(page)
    assert [(v.name, v.day, v.joint) for v in videos] == [("20261223", "2026-12-23", True),
                                                          ("20261222dep", "2026-12-22", False)]
    segs = [{"start": 0, "end": 10, "text": " a"}, {"start": 200, "end": 290, "text": " b"},
            {"start": 310, "end": 320, "text": " c"}]
    assert [b["text"] for b in blocks(segs)] == ["a b", "c"]
    assert clock(3725) == "1:02:05"


def test_site_require_pattern(tmp_path):
    with NewsIndex(":memory:") as index:
        site = Site("romania.europalibera.org", "EL", "agency", 1, also=("romania.rferl.org",),
                    require=r"^/a/[^/]+/[0-9]+[.]html$")
        crawler = SiteCrawler(site, index, tmp_path)
        assert crawler._is_article("https://romania.rferl.org/a/rolul-diicot-in-alegeri/30856050.html")
        assert not crawler._is_article("https://romania.rferl.org/a/33914505.html")  # an audio archive entry


def test_streets_named_after_people_are_not_mentions():
    m = Matcher([("p:1", "Octavian Goga")])
    assert not m.find("pe Bulevardul Octavian Goga din București")
    assert m.find("poetul Octavian Goga a scris")["p:1"] == 1
