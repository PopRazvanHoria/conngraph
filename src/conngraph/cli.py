"""Command line: conngraph validate | import | stats | export gexf | export obsidian."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .export.gexf import export_gexf
from .export.obsidian import export_obsidian
from .registry import Registry, SchemaError, ValidationError
from .store import GraphStore

DEFAULT_DB = "data/graph.db"
DEFAULT_SCHEMA = "schema"


def _load_json(path: str) -> dict:
    """An import file: JSON, or YAML (handier for ties typed by hand, such as data/manual/family.yaml)."""
    with open(path, encoding="utf-8") as handle:
        if str(path).lower().endswith((".yaml", ".yml")):
            import yaml

            return yaml.safe_load(handle) or {"nodes": [], "edges": []}
        return json.load(handle)


def _filters(args: argparse.Namespace) -> dict:
    if args.at and (args.start or args.end):
        raise SystemExit("error: use either --at or --from/--to, not both")
    if bool(args.start) != bool(args.end):
        raise SystemExit("error: --from and --to go together")
    return {
        "layers": args.layers.split(",") if args.layers else None,
        "types": args.types.split(",") if args.types else None,
        "exclude_types": args.exclude_types.split(",") if args.exclude_types else None,
        "at": args.at,
        "window": (args.start, args.end) if args.start else None,
    }


def _write_import(data: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"wrote {len(data['nodes'])} nodes, {len(data['edges'])} edges to {path}")


def _fetch(args: argparse.Namespace, store: GraphStore) -> None:
    """Download a source (cached under raw/), write its import file, then import it."""
    from .sources import cdep, opensanctions, tax_direction
    from .sources.fetch import Fetcher

    raw = Path(args.raw)
    if args.source == "wikidata":
        from .sources import wikidata
        # The MPs only (relatives are added one level deep by the import itself), so that every run,
        # on a new or an old database, asks for the same people.
        mps = {e.source for e in store.iter_edges(types=["HOLDS_ROLE"])
               if e.properties.get("role") in ("deputat", "senator") and e.properties.get("kind") != "parliament"}
        people = [{"id": n.id, "label": n.label, "wikidata_id": n.properties.get("wikidata_id"),
                   "birthplace_text": n.properties.get("birthplace_text")}
                  for n in store.iter_nodes(["Person"]) if n.id in mps]
        # The query service limits query time per minute: go slower than for web pages.
        fetcher = Fetcher(raw / "wikidata", delay=max(args.delay, 5.0), refresh=args.refresh, retries=5)
        data = wikidata.to_import(fetcher, people)
        path = Path(args.out_dir) / "wikidata.json"
        _write_import(data, path)
        if not args.no_import:
            nodes, edges = store.import_data(data)
            print(f"imported {nodes} nodes, {edges} edges from {path.name}")
        return
    os_fetcher = Fetcher(raw / "opensanctions", delay=args.delay, refresh=args.refresh)
    deputies_path = opensanctions.download(os_fetcher, "ro_cdep_deputies")
    senate_path = opensanctions.download(os_fetcher, "ro_senate")
    outputs = [
        (Path(args.out_dir) / "opensanctions_deputies.json",
         opensanctions.to_import(opensanctions.read_entities(deputies_path), "ro_cdep_deputies")),
        (Path(args.out_dir) / "opensanctions_senate.json",
         opensanctions.to_import(opensanctions.read_entities(senate_path), "ro_senate")),
    ]

    if args.source == "cdep":
        known = opensanctions.load_cdep_map(deputies_path)
        senators = opensanctions.name_index(opensanctions.read_entities(senate_path))
        fetcher = Fetcher(raw / "cdep", delay=args.delay, refresh=args.refresh)
        data = cdep.crawl(fetcher, known, senators, terms=args.terms or cdep.DEFAULT_TERMS, since=args.since,
                          limit=args.limit, profiles=not args.no_profiles,
                          tax_overrides=tax_direction.load_overrides(args.tax_overrides),
                          background=not args.no_background)
        print(f"cdep.ro: {fetcher.downloaded} pages downloaded, {fetcher.cached} from cache")
        outputs.append((Path(args.out_dir) / "cdep.json", data))

    for path, data in outputs:
        _write_import(data, path)
        if not args.no_import:
            nodes, edges = store.import_data(data)
            print(f"imported {nodes} nodes, {edges} edges from {path.name}")


def _years(spec: str) -> list[int]:
    years: list[int] = []
    for part in spec.split(","):
        if "-" in part:
            a, b = part.split("-")
            years += list(range(int(a), int(b) + 1))
        elif part.strip():
            years.append(int(part))
    return sorted(set(years))


def _news(args: argparse.Namespace, store: GraphStore) -> None:
    from datetime import date, timedelta

    from .news.index import NewsIndex
    with NewsIndex(args.index) as index:
        if args.action == "crawl":
            from .news.crawl import crawl_sites, load_sites
            sites, _ = load_sites(args.sites_file)
            if args.sites:
                wanted = set(args.sites.split(","))
                sites = [s for s in sites if s.domain in wanted]
            crawl_sites(sites, index, args.raw, args.delay, args.max, args.workers, max_sitemaps=args.sitemaps)
        elif args.action == "steno":
            from .news.steno import crawl_stenograms, profile_index
            print(crawl_stenograms(index, profile_index(store), _years(args.years), args.raw))
        elif args.action == "senate":
            from .news.senate import crawl_senate, senators_by_name
            print(crawl_senate(index, senators_by_name(store), _years(args.years), args.raw))
        elif args.action == "video":
            from .news.video import crawl_videos
            print(crawl_videos(index, _years(args.years), args.raw, max_videos=args.videos, keep=args.keep_video))
        elif args.action == "gdelt":
            from .news.crawl import fetch_pages, load_sites
            from .news.gdelt import crawl_gdelt
            if not args.query:
                raise SystemExit("gdelt: say what to look for, e.g. conngraph news gdelt '\"Călin Georgescu\"'")
            end = date.fromisoformat(args.end) if args.end else date.today()
            start = date.fromisoformat(args.start) if args.start else end - timedelta(days=365)
            crawl_gdelt(index, [" ".join(args.query)], start, end, args.raw)
            if args.read:
                sites, _ = load_sites(args.sites_file)
                with index.lock:
                    urls = [r[0] for r in index.db.execute(
                        "SELECT url FROM documents WHERE crawler = 'gdelt' AND text = ''")]
                fetch_pages(urls, {s.domain: s for s in sites}, index, "gdelt", args.raw, args.delay)
        elif args.action == "reddit":
            from .news.reddit import crawl_reddit
            crawl_reddit(index, [" ".join(args.query)] if args.query else ["guvern", "parlament", "taxe"])
        elif args.action == "mentions":
            from .news.mentions import Matcher, link_mentions, people_from_graph
            matcher = Matcher(people_from_graph(store))
            link_mentions(index, matcher, only_new=not args.all)
        elif args.action == "articles":
            from .news.articles import articles_naming_people, summarize_articles
            ids = articles_naming_people(index.db)[:args.top]
            print(summarize_articles(index.db, ids, args.model))
        elif args.action == "names":
            import yaml

            from .news.mentions import people_from_graph
            from .news.newnames import find_new_names, known_forms, note
            people = people_from_graph(store)
            names = find_new_names(index.db, known_forms(people), args.min, args.top or 150)
            if args.out:
                out = Path(args.out)
                pages = {f.stem for f in out.parent.rglob("*.md")}
                sites = yaml.safe_load(Path(args.sites_file).read_text(encoding="utf-8")).get("sites", [])
                site_names = {s["domain"]: s["name"] for s in sites}
                out.write_text(note(index.db, names, dict(people), pages, site_names), encoding="utf-8")
                print(f"wrote {len(names)} names to {out}")
            else:
                for entry in names:
                    roles = "; ".join(entry.shown[r] for r, _ in entry.roles.most_common(2))
                    print(f"{len(entry.articles):4}  {entry.name}: {roles}")
        elif args.action == "who":
            from .news.newnames import who
            name = " ".join(args.query)
            count, pic, latest = who(index.db, name)
            print(f"{name}: {count} press article(s) in the index")
            if pic.described_as:
                print("Described as: " + "; ".join(f"{d} ({n}x)" for d, n in pic.described_as))
            for title, items in (("Key passages", pic.passages), ("Quoted", pic.quotes)):
                if items:
                    print(f"\n{title}:")
                    for p in items:
                        print(f"  {(p.published or '')[:10]}  {p.source}: {p.text}\n    {p.url}")
            print("\nLatest articles:")
            for url, source, published, _tier, title, _text in latest:
                print(f"  {(published or '')[:10]}  {source}: {title}\n    {url}")
        elif args.action == "summarize":
            from .news.summarize import summarize_many
            labels = {n.id: n.label for n in store.iter_nodes(["Person"])
                      if n.properties.get("is_public_figure", True) is not False}
            ranked = index.db.execute(
                "SELECT m.node_id, COUNT(*) FROM mentions m JOIN documents d ON d.id = m.document_id "
                "WHERE m.how = 'name' AND d.crawler IN ('press','gdelt','reddit') "
                "GROUP BY m.node_id HAVING COUNT(*) >= 3 ORDER BY 2 DESC").fetchall()
            people = [(n, labels[n]) for n, _ in ranked if n in labels][:args.top]
            print(summarize_many(index.db, people, args.model))
        elif args.action == "search":
            rows = index.search(" ".join(args.query), args.limit, args.source)
            for row in rows:
                print(f"{(row['published'] or '')[:10]}  {row['source']}  [{row['kind']}, tier {row['tier']}]")
                print(f"  {row['title']}")
                print(f"  {row['snippet']}")
                print(f"  {row['url']}")
            print(f"{len(rows)} result(s)")
        elif args.action == "stats":
            print(json.dumps(index.stats(), indent=2, ensure_ascii=False))


def _print_errors(errors: list[str]) -> None:
    print(f"{len(errors)} problem(s):", file=sys.stderr)
    for error in errors:
        print(f"  - {error}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="conngraph", description="Time-aware connection graph")
    parser.add_argument("--db", default=DEFAULT_DB, help=f"SQLite database (default {DEFAULT_DB})")
    parser.add_argument("--schema", default=DEFAULT_SCHEMA, help=f"schema folder (default {DEFAULT_SCHEMA})")
    sub = parser.add_subparsers(dest="command", required=True)

    p_validate = sub.add_parser("validate", help="check a JSON file against the schema without importing it")
    p_validate.add_argument("file")

    p_import = sub.add_parser("import", help="import a JSON file of nodes and edges (all or nothing)")
    p_import.add_argument("file")

    sub.add_parser("stats", help="count nodes and edges by type")

    p_export = sub.add_parser("export", help="export the graph")
    p_export.add_argument("format", choices=["gexf", "obsidian"])
    p_export.add_argument("out", help="output file (gexf) or folder (obsidian)")
    p_export.add_argument("--layers", help="comma-separated layers, e.g. business,family")
    p_export.add_argument("--at", help="only ties active on this date (YYYY, YYYY-MM or YYYY-MM-DD)")
    p_export.add_argument("--from", dest="start", help="window start")
    p_export.add_argument("--to", dest="end", help="window end")
    p_export.add_argument("--types", help="only these edge types, comma-separated")
    p_export.add_argument("--exclude-types", help="leave out these edge types, e.g. VOTED")
    p_export.add_argument("--no-charts", action="store_true", help="obsidian: no SVG charts in the notes")
    p_export.add_argument("--only-connected", action="store_true",
                          help="obsidian: notes only for nodes with a tie in this export (one vault per topic)")
    p_export.add_argument("--no-dossiers", action="store_true",
                          help="obsidian: leave out people with a dossier of their own (data/manual/cases.yaml)")
    p_export.add_argument("--around", help="obsidian: only the ties of this node id (a person's vault)")
    p_export.add_argument("--through", default="Case,Election",
                          help="with --around: also the ties of neighbours of these types (default Case,Election)")
    p_export.add_argument("--news", default="data/news.db",
                          help="obsidian: add 'In the press' and 'In Parliament' to people's notes from this "
                               "search index, if it exists (default data/news.db; --news none to leave out)")
    p_export.add_argument("--photos", choices=["remote", "download", "none"], default="remote",
                          help="obsidian: show photos from the source site (default), save them into "
                               "the vault for offline use (cached in raw/photos), or leave them out")

    p_groups = sub.add_parser("groups", help="find groups from shared ties and write them into a vault")
    p_groups.add_argument("vault", help="the Obsidian vault folder (notes go into Group/)")
    p_groups.add_argument("--lens", choices=["personal", "work", "all"], default="personal",
                          help="which ties count (default personal: family, birthplace, schools, companies, associations)")
    p_groups.add_argument("--at", help="only ties active on this date")
    p_groups.add_argument("--seeds", type=int, default=5, help="Louvain runs, for the stability score (default 5)")
    p_groups.add_argument("--min-size", type=int, default=3, help="smallest group to report (default 3)")

    p_fetch = sub.add_parser("fetch", help="download a source, write its import file and import it")
    p_fetch.add_argument("source", choices=["opensanctions", "cdep", "wikidata"],
                         help="opensanctions: Romanian deputies; cdep: tax bills, initiators, votes, parties "
                              "(also imports opensanctions first, to recognise people)")
    p_fetch.add_argument("--since", type=int, default=2021, help="cdep: bills registered from this year (default 2021)")
    p_fetch.add_argument("--terms", nargs="+", help="cdep: search terms (default: 'Codul fiscal' 'fiscal-bugetare')")
    p_fetch.add_argument("--limit", type=int, help="cdep: only the N most recent bills (for a quick try)")
    p_fetch.add_argument("--no-profiles", action="store_true", help="cdep: skip deputy profiles (no party membership)")
    p_fetch.add_argument("--no-background", action="store_true",
                         help="cdep: skip CVs and declarations of interests (schools, companies, associations)")
    p_fetch.add_argument("--delay", type=float, default=1.0, help="seconds between requests (default 1)")
    p_fetch.add_argument("--refresh", action="store_true", help="download again even if cached")
    p_fetch.add_argument("--no-import", action="store_true", help="only write the import files")
    p_fetch.add_argument("--raw", default="raw", help="where raw documents are kept (default raw/)")
    p_fetch.add_argument("--tax-overrides", default="data/manual/tax_direction.yaml",
                         help="cdep: hand corrections of the raise/lower guess (default data/manual/tax_direction.yaml)")
    p_fetch.add_argument("--out-dir", default="data/imports", help="where import files go (default data/imports/)")

    p_news = sub.add_parser("news", help="crawl press, Parliament debates, GDELT and Reddit into a local search index")
    p_news.add_argument("action", choices=["crawl", "steno", "senate", "video", "gdelt", "reddit", "mentions", "summarize", "articles", "names", "who", "search", "stats"],
                        help="crawl: the sites in data/news_sites.yaml; steno: Chamber of Deputies debates; "
                             "gdelt: news links from GDELT; reddit: posts (needs data/local/reddit.json); "
                             "mentions: find the graph's people in the documents; summarize: press summaries by the "
                             "local model (Ollama); articles: a summary of each article naming someone (Ollama); names: people the press gives a public role who are not in the "
                             "graph; who: what the press says about any name; search: query the index")
    p_news.add_argument("query", nargs="*", help="search: words or \"a phrase\"; gdelt/reddit: what to look for")
    p_news.add_argument("--index", default="data/news.db", help="the search index (default data/news.db)")
    p_news.add_argument("--sites-file", default="data/news_sites.yaml")
    p_news.add_argument("--sites", help="crawl: only these domains, comma-separated")
    p_news.add_argument("--max", type=int, default=200, help="crawl: newest articles per site per run (default 200)")
    p_news.add_argument("--workers", type=int, default=10, help="crawl: sites at once (default 10)")
    p_news.add_argument("--delay", type=float, default=1.5, help="seconds between requests to one site (default 1.5)")
    p_news.add_argument("--years", default=str(__import__("datetime").date.today().year),
                        help="steno/senate: years, e.g. 2025,2026 or 2021-2026")
    p_news.add_argument("--from", dest="start", help="gdelt: first day (default a year ago)")
    p_news.add_argument("--to", dest="end", help="gdelt: last day (default today)")
    p_news.add_argument("--read", action="store_true", help="gdelt: also read the text of the linked articles")
    p_news.add_argument("--limit", type=int, default=20, help="search: results (default 20)")
    p_news.add_argument("--source", help="search: only this source, e.g. hotnews.ro or cdep-steno")
    p_news.add_argument("--videos", type=int, default=2, help="video: sittings to transcribe this run (default 2)")
    p_news.add_argument("--keep-video", action="store_true", help="video: keep the downloaded files")
    p_news.add_argument("--sitemaps", type=int, default=8, help="crawl: sitemaps to read per site (more = further back)")
    p_news.add_argument("--top", type=int, help="summarize: only the N people named most in the press; names: how many (default 150)")
    p_news.add_argument("--model", default="qwen3.5:9b", help="summarize: the Ollama model (default qwen3.5:9b)")
    p_news.add_argument("--raw", default="raw")
    p_news.add_argument("--all", action="store_true", help="mentions: relink every document, not only new ones")
    p_news.add_argument("--min", type=int, default=3, help="names: articles a name needs (default 3)")
    p_news.add_argument("--out", help="names: write an Obsidian note here instead of printing")

    args = parser.parse_args(argv)
    try:
        registry = Registry.load(args.schema)
        if args.command == "validate":
            with GraphStore(":memory:", registry) as store:
                nodes, edges = store.import_data(_load_json(args.file))
            print(f"OK: {nodes} nodes, {edges} edges")
            return 0
        with GraphStore(args.db, registry) as store:
            if args.command == "import":
                nodes, edges = store.import_data(_load_json(args.file))
                print(f"imported {nodes} nodes, {edges} edges into {args.db}")
            elif args.command == "fetch":
                _fetch(args, store)
            elif args.command == "news":
                _news(args, store)
            elif args.command == "groups":
                from .export.groups_notes import write_groups
                count, path = write_groups(store, args.vault, lens=args.lens, at=args.at, seeds=args.seeds,
                                           min_size=args.min_size)
                print(f"wrote {count} groups to {path}")
            elif args.command == "stats":
                print(json.dumps(store.stats(), indent=2, ensure_ascii=False))
            elif args.command == "export":
                filters = _filters(args)
                if args.format == "gexf":
                    graph = export_gexf(store, args.out, **filters)
                    print(f"wrote {graph.number_of_nodes()} nodes, {graph.number_of_edges()} edges to {args.out}")
                else:
                    count = export_obsidian(store, args.out, photos=args.photos,
                                            with_charts=not args.no_charts,
                                            only_connected=args.only_connected, no_dossiers=args.no_dossiers,
                                            around=args.around, through=args.through.split(","),
                                            news_index=None if args.news == "none" else args.news, **filters)
                    print(f"wrote {count} notes to {Path(args.out)}")
    except ValidationError as exc:
        _print_errors(exc.errors)
        return 1
    except (SchemaError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
