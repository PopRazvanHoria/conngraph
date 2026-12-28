"""Write an HTML report of the crawlers: what each one does, what it collected, what it skipped and why.

    python scripts/news_report.py --out exports/crawlers-report.html
"""

from __future__ import annotations

import argparse
import html
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import yaml  # noqa: E402

from conngraph.news.index import NewsIndex  # noqa: E402

CRAWLERS = [
    ("press", "Press crawler",
     "Reads the 36 outlets in <code>data/news_sites.yaml</code> through their sitemaps (found in robots.txt) "
     "and RSS feeds, newest articles first, and keeps each article's title, date and text.",
     "<code>conngraph news crawl</code> (add <code>--sites hotnews.ro,g4media.ro</code> or <code>--max 500</code>)"),
    ("steno", "Parliament debates (stenograms)",
     "Reads every plenary sitting of the Chamber of Deputies from cdep.ro and keeps one document per speech. "
     "The speaker's name links to their cdep.ro profile, which ties the speech to the person in the graph "
     "without guessing by name.",
     "<code>conngraph news steno --years 2021-2026</code>"),
    ("senate", "Senate debates (stenograms)",
     "Reads the Senate's plenary stenograms, published on senat.ro as one PDF per sitting, and splits them into "
     "speeches. Senators are tied to the graph by their exact name, where only one person has it.",
     "<code>conngraph news senate --years 2016-2026</code>"),
    ("video", "Whisper transcripts of sitting videos",
     "cdep.ro offers each plenary sitting as a video download. For the sittings with no stenogram yet (the newest "
     "ones, and joint sittings), the video is transcribed on your GPU with Whisper (large-v3-turbo), in blocks of "
     "about five minutes linked to their time in the video, then deleted. Machine transcription: tier 2.",
     "<code>conngraph news video --years 2026 --videos 5</code>"),
    ("gdelt", "GDELT news links",
     "GDELT is a free, open index of the world's online news. For a query it returns links, titles and dates "
     "(from 2017 on), month by month; with <code>--read</code> the crawler then reads each linked page from the "
     "sites whose rules allow it.",
     "<code>conngraph news gdelt '\"Călin Georgescu\"' --from 2024-01-01 --read</code>"),
    ("reddit", "Reddit",
     "Searches r/Romania, r/RoPolitics and city subreddits through Reddit's official API. Keeps the post's "
     "title, text, subreddit, date and score, <b>never the author</b>. Needs a free API key from you.",
     "<code>conngraph news reddit guvern taxe</code>"),
    ("mentions", "Name matching",
     "Finds the graph's public figures in every document, by full name and by the short form the press uses "
     "for double first names (\"George Simion\" for George-Nicolae Simion). Names shared by two people are "
     "left out, since we cannot tell them apart. A mention is never used as evidence on an edge.",
     "<code>conngraph news mentions</code>"),
]

CSS = """
:root { --bg:#fbfaf8; --card:#ffffff; --ink:#1d1d1b; --muted:#6b6a66; --line:#e6e3dd; --bar:#3a6ea5;
        --ok:#2e7d4f; --warn:#a86b00; --bad:#b5473a; --chip:#f1efea; }
@media (prefers-color-scheme: dark) {
  :root { --bg:#161615; --card:#1f1f1d; --ink:#ecebe7; --muted:#a3a19b; --line:#33322f; --bar:#7aa7d6;
          --ok:#6cc391; --warn:#e0a84a; --bad:#e58a7d; --chip:#2a2a27; } }
* { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--ink); font:15px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif; }
main { max-width:1080px; margin:0 auto; padding:32px 20px 80px; }
h1 { font-size:28px; margin:0 0 4px; } h2 { font-size:20px; margin:40px 0 10px; } h3 { font-size:16px; margin:18px 0 6px; }
.sub { color:var(--muted); margin:0 0 20px; }
.tiles { display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:12px; }
.tile { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:14px 16px; }
.tile .n { font-size:28px; font-weight:650; font-variant-numeric:tabular-nums; }
.tile .l { color:var(--muted); font-size:13px; }
.card { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:16px 18px; margin:10px 0; }
table { width:100%; border-collapse:collapse; font-size:14px; }
th, td { text-align:left; padding:6px 8px; border-bottom:1px solid var(--line); vertical-align:top; }
th { color:var(--muted); font-weight:600; font-size:12.5px; text-transform:uppercase; letter-spacing:.03em; }
td.num { text-align:right; font-variant-numeric:tabular-nums; white-space:nowrap; }
.chip { display:inline-block; background:var(--chip); border-radius:999px; padding:1px 8px; font-size:12px; }
.ok { color:var(--ok); } .warn { color:var(--warn); } .bad { color:var(--bad); }
.bars { display:grid; grid-template-columns:200px 1fr 70px; gap:4px 10px; align-items:center; font-size:13.5px; }
.bars .track { height:14px; }
.bars .fill { height:14px; background:var(--bar); border-radius:0 4px 4px 0; min-width:2px; }
.bars .v { text-align:right; font-variant-numeric:tabular-nums; color:var(--muted); }
code { background:var(--chip); padding:1px 5px; border-radius:4px; font-size:13px; }
a { color:var(--bar); }
.snip { color:var(--muted); font-size:13px; overflow-wrap:anywhere; }
ul.tight li { margin:3px 0; }
"""


def esc(value) -> str:
    return html.escape(str(value if value is not None else ""))


def status_span(status: str) -> str:
    cls = {"ok": "ok", "skipped": "warn", "failed": "bad", "running": "warn"}.get(status, "")
    return f'<span class="{cls}">{esc(status)}</span>'


def bars(rows: list[tuple[str, int]], tooltip: str = "{label}: {value:,}") -> str:
    if not rows:
        return "<p class='sub'>Nothing yet.</p>"
    top = max(v for _, v in rows) or 1
    out = ['<div class="bars">']
    for label, value in rows:
        tip = esc(tooltip.format(label=label, value=value))
        out.append(f'<div title="{tip}">{esc(label)}</div><div class="track" title="{tip}">'
                   f'<div class="fill" style="width:{100 * value / top:.1f}%"></div></div>'
                   f'<div class="v">{value:,}</div>')
    out.append("</div>")
    return "".join(out)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--index", default="data/news.db")
    parser.add_argument("--db", default="data/graph.db")
    parser.add_argument("--sites-file", default="data/news_sites.yaml")
    parser.add_argument("--notes", default=None, help="a JSON file of extra notes (changes made this session)")
    parser.add_argument("--history", default="data/imports/outlet_history.json",
                        help="from scripts/outlet_history.py")
    parser.add_argument("--out", default="exports/crawlers-report.html")
    args = parser.parse_args()

    index = NewsIndex(args.index)
    q = index.db.execute
    graph = sqlite3.connect(args.db)
    labels = dict(graph.execute("SELECT id, label FROM nodes"))
    sites_yaml = yaml.safe_load(Path(args.sites_file).read_text(encoding="utf-8"))
    site_names = {s["domain"]: s for s in sites_yaml["sites"]}

    stats = index.stats()
    sources = q("SELECT COUNT(DISTINCT source) FROM documents").fetchone()[0]
    speeches = q("SELECT COUNT(*) FROM documents WHERE crawler IN ('steno','senate')").fetchone()[0]
    press = q("SELECT COUNT(*) FROM documents WHERE crawler IN ('press','gdelt')").fetchone()[0]
    video_hours = q("SELECT COALESCE(SUM(json_extract(extra,'$.end') - json_extract(extra,'$.start')), 0) "
                    "FROM documents WHERE crawler='video'").fetchone()[0] / 3600
    speakers = q("SELECT COUNT(DISTINCT node_id) FROM mentions WHERE how='speaker'").fetchone()[0]
    named_people = q("SELECT COUNT(DISTINCT node_id) FROM mentions WHERE how='name'").fetchone()[0]
    words = q("SELECT COALESCE(SUM(LENGTH(text) - LENGTH(REPLACE(text, ' ', '')) + 1), 0) FROM documents "
              "WHERE text != ''").fetchone()[0]
    span = q("SELECT MIN(substr(published,1,10)), MAX(substr(published,1,10)) FROM documents "
             "WHERE published GLOB '[12][0-9][0-9][0-9]-*'").fetchone()

    # latest run per (crawler, source)
    runs = q("""SELECT r.* FROM runs r JOIN (SELECT crawler, source, MAX(id) AS id FROM runs GROUP BY crawler, source) m
                ON r.id = m.id ORDER BY r.crawler, r.added DESC""").fetchall()
    current = {x["domain"] for x in sites_yaml["sites"]}
    runs = [r for r in runs if r["crawler"] != "press" or r["source"] in current]
    docs_by_source = dict(q("SELECT source, COUNT(*) FROM documents WHERE text != '' GROUP BY source").fetchall())

    out: list[str] = []
    w = out.append
    w(f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' "
      f"content='width=device-width,initial-scale=1'><title>conngraph: crawlers report</title>"
      f"<style>{CSS}</style></head><body><main>")
    w("<h1>conngraph: the crawlers</h1>")
    w(f"<p class='sub'>What was built, what it collected, what it skipped and why. Generated "
      f"{datetime.now():%Y-%m-%d %H:%M} from <code>{esc(args.index)}</code>.</p>")

    w("<div class='tiles'>")
    for n, label in ((stats["with_text"], "documents, all searchable"), (press, "press articles"),
                     (speeches, "Parliament speeches (Chamber and Senate)"), (round(video_hours), "hours of sitting video transcribed"),
                     (speakers, "MPs and senators heard speaking"), (named_people, "people of the graph named"),
                     (sources, "sources"), (words, "words indexed")):
        w(f"<div class='tile'><div class='n'>{n:,}</div><div class='l'>{label}</div></div>")
    w("</div>")
    if span and span[0]:
        w(f"<p class='sub'>Dates covered: {esc(span[0])} to {esc(span[1])}. Everything is in one local file, "
          f"searchable with no limits: <code>conngraph news search \"Potra Dubai\"</code>.</p>")

    # --- the crawlers
    w("<h2>The crawlers</h2>")
    for key, name, what, cmd in CRAWLERS:
        n = stats["by_crawler"].get(key, 0) if key != "mentions" else stats["mentions"]
        r = [x for x in runs if x["crawler"] == key]
        state = ""
        if key == "reddit" and r and r[0]["status"] == "skipped":
            state = " · <span class='warn'>waiting for your API key</span>"
        elif r:
            ok = sum(1 for x in r if x["status"] == "ok")
            state = f" · {ok} of {len(r)} sources ok"
        w(f"<div class='card'><h3>{esc(name)} <span class='chip'>{n:,} {'mentions' if key == 'mentions' else 'documents'}"
          f"</span>{state}</h3><p>{what}</p><p class='sub'>Run it: {cmd}</p></div>")

    # --- per source
    w("<h2>Press articles kept, by outlet</h2>")
    parl = {k: docs_by_source.pop(k, 0) for k in ("cdep-steno", "senat-steno", "cdep-video")}
    w(f"<p class='sub'>Parliament, not in the chart: {parl['cdep-steno']:,} Chamber speeches, "
      f"{parl['senat-steno']:,} Senate speeches, {parl['cdep-video']:,} video transcript blocks.</p>")
    top_sources = sorted(((s, n) for s, n in docs_by_source.items()), key=lambda x: -x[1])[:40]
    w(bars([(site_names.get(s, {}).get("name", s), n) for s, n in top_sources],
           "{label}: {value:,} documents with text"))

    w("<h2>Every source, last run</h2><div class='card'><table><tr><th>crawler</th><th>source</th><th>kind</th>"
      "<th>status</th><th class='num'>found</th><th class='num'>added</th><th>note</th></tr>")
    for r in runs:
        site = site_names.get(r["source"], {})
        kind = f"{site.get('kind', '')} · tier {site['tier']}" if site else ""
        w(f"<tr><td>{esc(r['crawler'])}</td><td>{esc(site.get('name', r['source']))}</td><td>{esc(kind)}</td>"
          f"<td>{status_span(r['status'])}</td><td class='num'>{r['found']:,}</td><td class='num'>{r['added']:,}</td>"
          f"<td class='snip'>{esc(r['note'])}</td></tr>")
    w("</table></div>")

    # --- skipped
    w("<h2>Not crawled, and why</h2><div class='card'><table><tr><th>site</th><th>why</th></tr>")
    for s in sites_yaml.get("skipped", []):
        w(f"<tr><td>{esc(s['domain'])}</td><td>{esc(s['why'])}</td></tr>")
    for r in runs:
        if r["status"] in ("skipped", "failed") and r["crawler"] == "press":
            w(f"<tr><td>{esc(r['source'])}</td><td>{esc(r['note'])}</td></tr>")
    w("</table></div>")

    # --- who is named
    w("<h2>Who the press names most</h2>")
    w("<p class='sub'>Number of press articles naming each person of the graph (debates left out: there the "
      "chair is named at every turn). A mention is not a tie.</p>")
    top_named = q("""SELECT m.node_id, COUNT(*) FROM mentions m JOIN documents d ON d.id = m.document_id
                     WHERE m.how='name' AND d.crawler IN ('press','gdelt','reddit') GROUP BY m.node_id
                     ORDER BY 2 DESC LIMIT 25""").fetchall()
    w(bars([(labels.get(n, n), c) for n, c in top_named], "{label}: named in {value:,} documents"))

    pairs = q("""SELECT a.node_id, b.node_id, COUNT(*) AS n FROM mentions a JOIN mentions b
                 ON a.document_id = b.document_id AND a.node_id < b.node_id AND a.how='name' AND b.how='name'
                 JOIN documents d ON d.id = a.document_id AND d.crawler IN ('press','gdelt','reddit')
                 GROUP BY a.node_id, b.node_id ORDER BY n DESC LIMIT 20""").fetchall()
    if pairs:
        w("<h3>Named together most often in the press</h3><div class='card'><table><tr><th>person</th><th>person</th>"
          "<th class='num'>documents</th></tr>")
        for a, b, n in pairs:
            w(f"<tr><td>{esc(labels.get(a, a))}</td><td>{esc(labels.get(b, b))}</td><td class='num'>{n:,}</td></tr>")
        w("</table></div>")

    talk = q("""SELECT node_id, COUNT(*) FROM mentions WHERE how='speaker' GROUP BY node_id
                ORDER BY 2 DESC LIMIT 20""").fetchall()
    if talk:
        w("<h2>Who speaks most in Parliament</h2>")
        w(bars([(labels.get(n, n), c) for n, c in talk], "{label}: {value:,} speeches"))
        w("<p class='sub'>The sitting's chair speaks each time they give the floor, so presidents of the "
          "Chamber and Senate come first.</p>")

    # --- sample searches
    w("<h2>Try it: sample searches</h2>")
    for query in ('"Călin Georgescu"', "Potra", "TVA majorare", "pensii speciale"):
        hits = index.search(query, 5)
        w(f"<div class='card'><h3><code>conngraph news search {esc(query)}</code></h3>")
        if not hits:
            w("<p class='sub'>No results yet.</p>")
        for h in hits:
            w(f"<p><a href='{esc(h['url'])}'>{esc(h['title'] or h['url'])}</a><br>"
              f"<span class='chip'>{esc(site_names.get(h['source'], {}).get('name', h['source']))}</span> "
              f"<span class='snip'>{esc((h['published'] or '')[:10])} · {esc(h['snippet'])}</span></p>")
        w("</div>")


    # --- history of the sources
    w("<h2>Where the documents come from: a short history</h2>")
    w("<div class='card'><ul class='tight'>"
      "<li><b>Chamber of Deputies stenograms</b>: cdep.ro has published the transcript of every plenary sitting "
      "online since 1996, and the video of each sitting since 2003 (with a download link).</li>"
      "<li><b>Senate stenograms</b>: senat.ro publishes each plenary sitting as a PDF, year by year.</li>"
      "<li><b>GDELT</b>: an open project, started in 2013 with support from Google Jigsaw, that reads the "
      "world's online news and lists each article it sees; its article lists reach back to 2017.</li>"
      "</ul></div>")
    if Path(args.history).exists():
        history = {e["domain"]: e for e in json.loads(Path(args.history).read_text(encoding="utf-8"))}
        w("<h3>The outlets</h3><p class='sub'>Founded, founders and owners from Wikidata; the text is the opening "
          "of the outlet's article on Romanian Wikipedia (CC BY-SA). Not checked further: an owner can be out "
          "of date (Wikidata still lists Lagardère for Europa FM, which Wikipedia says Czech Media Invest took "
          "over in 2018).</p><div class='card'><table><tr><th>outlet</th><th>founded</th><th>founders · owners</th>"
          "<th>history</th></tr>")
        for site in sites_yaml["sites"]:
            entry = history.get(site["domain"])
            items = [i for i in (entry or {}).get("items", []) if i.get("label") != "Călin Georgescu"]
            if not items:
                w(f"<tr><td>{esc(site['name'])}<br><span class='chip'>{esc(site['kind'])}</span></td><td>?</td>"
                  f"<td></td><td class='snip'>Not in Wikidata.</td></tr>")
                continue
            main = items[0]
            people = []
            for i in items:
                if i["founders"]:
                    people.append("founded by " + ", ".join(i["founders"]))
                if i["owners"] or i["parents"]:
                    people.append("owner: " + ", ".join(i["owners"] + [p for p in i["parents"] if p not in i["owners"]]))
            text = next((i.get("extract") for i in items if i.get("extract")), "") or ""
            link = f" <a href='{esc(main['wikipedia'])}'>Wikipedia</a>" if main.get("wikipedia") else ""
            w(f"<tr><td>{esc(site['name'])}<br><span class='chip'>{esc(site['kind'])}</span> "
              f"<a href='https://www.wikidata.org/wiki/{esc(main['qid'])}'>{esc(main['qid'])}</a></td>"
              f"<td>{esc((main['inception'] or '?')[:4])}</td><td>{esc('; '.join(dict.fromkeys(people)))}</td>"
              f"<td class='snip'>{esc(text[:420])}{'…' if len(text) > 420 else ''}{link}</td></tr>")
        w("</table></div>")

    # --- rules
    w("<h2>The rules every crawler follows</h2><div class='card'><ul class='tight'>")
    for rule in (
        "robots.txt is obeyed for our user agent, including its Crawl-delay. If robots.txt cannot be read "
        "(other than \"not found\"), the site is skipped.",
        "A site or page that reserves text-and-data-mining rights (<code>/.well-known/tdmrep.json</code>, a "
        "<code>tdm-reservation</code> or <code>noai</code> meta tag) is skipped. RFI is skipped for this reason.",
        "One request at a time per site, 1.5 s apart at least; HTTP 429 (too many requests) waits a minute or "
        "as long as the server asks. A site that refuses us (HTTP 403) is left alone.",
        "Generic user agent <code>conngraph/0.2 (open-source research tool)</code>; nothing about you is sent.",
        "Full texts stay on this machine (<code>raw/</code> and <code>data/news.db</code>, never committed), under "
        "the EU text-and-data-mining exception (Directive 2019/790 art. 3–4, Romanian Law 8/1996 as amended by "
        "Law 69/2022). What gets published: facts, links, short quotes with credit.",
        "Reddit: authors are never stored. No crawling of TikTok, Facebook, Instagram or YouTube (their terms "
        "forbid it), nor of Google.",
        "A tabloid (tier 3) can be searched but never stands alone as a source; satire (Cațavencii) is never "
        "a source of facts.",
    ):
        w(f"<li>{rule}</li>")
    w("</ul></div>")

    if args.notes and Path(args.notes).exists():
        notes = json.loads(Path(args.notes).read_text(encoding="utf-8"))
        for section in notes:
            w(f"<h2>{esc(section['title'])}</h2><div class='card'><ul class='tight'>")
            for item in section["items"]:
                w(f"<li>{item}</li>")
            w("</ul></div>")

    w("</main></body></html>")
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text("".join(out), encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
