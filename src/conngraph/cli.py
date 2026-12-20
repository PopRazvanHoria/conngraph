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
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def _filters(args: argparse.Namespace) -> dict:
    if args.at and (args.start or args.end):
        raise SystemExit("error: use either --at or --from/--to, not both")
    if bool(args.start) != bool(args.end):
        raise SystemExit("error: --from and --to go together")
    return {
        "layers": args.layers.split(",") if args.layers else None,
        "at": args.at,
        "window": (args.start, args.end) if args.start else None,
    }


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
            elif args.command == "stats":
                print(json.dumps(store.stats(), indent=2, ensure_ascii=False))
            elif args.command == "export":
                filters = _filters(args)
                if args.format == "gexf":
                    graph = export_gexf(store, args.out, **filters)
                    print(f"wrote {graph.number_of_nodes()} nodes, {graph.number_of_edges()} edges to {args.out}")
                else:
                    count = export_obsidian(store, args.out, **filters)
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
