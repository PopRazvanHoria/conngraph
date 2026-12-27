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
                                            around=args.around, through=args.through.split(","), **filters)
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
