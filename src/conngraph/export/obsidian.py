"""Obsidian export: one note per node, connections as [[links]], so Obsidian's graph view
shows the network. Each connection line carries its dates and source.

Also writes .obsidian/graph.json so nodes are colored by type (colors from node_types.yaml).
Edge types with `style.summarize_at_target` (e.g. VOTED) appear on the target as a tally,
not as hundreds of lines.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable, Iterable

import yaml

from ..models import Edge, Node, format_date
from ..store import GraphStore

_BAD_CHARS = re.compile(r'[\\/:*?"<>|#^\[\]]')
_LONG_PROPERTIES = ("summary",)  # shown in the note body instead of the frontmatter


def file_names(nodes: list[Node]) -> dict[str, str]:
    """A unique, filesystem-safe note name per node (Obsidian links resolve by name)."""
    names: dict[str, str] = {}
    used: set[str] = set()
    for node in nodes:
        base = _BAD_CHARS.sub("-", node.label).strip(" .")[:120] or node.id
        name = base
        if name.lower() in used:
            name = f"{base} ({_BAD_CHARS.sub('-', node.id)})"
        used.add(name.lower())
        names[node.id] = name
    return names


def _period(edge: Edge) -> str | None:
    start = format_date(edge.valid_from, edge.from_precision)
    if edge.valid_to is not None:
        end = format_date(edge.valid_to, edge.to_precision)
        if edge.end_reason == "inferred":
            end = f"~{end} (inferred)"
        if end == start:
            return start
    elif edge.end_reason == "unknown":
        end = f"? (ended, last seen {format_date(edge.last_seen, edge.seen_precision)})"
    else:
        end = "now"
    if start is None and end == "now":
        return None
    return f"{start or '?'} – {end}"


LinkValue = Callable[[str, str, Any, bool], str]


def link_index(nodes: list[Node], names: dict[str, str]) -> dict[str, dict[str, str]]:
    """node type -> {label, alias or abbreviation -> note name}, for values that name a node."""
    index: dict[str, dict[str, str]] = defaultdict(dict)
    for node in nodes:
        keys = [node.label, *node.aliases]
        if node.properties.get("abbreviation"):
            keys.append(node.properties["abbreviation"])
        for key in keys:
            index[node.type].setdefault(str(key), names[node.id])
    return index


def make_linker(store: GraphStore, index: dict[str, dict[str, str]]) -> LinkValue:
    """Returns link(edge_type, property, value, in_table): the value as an Obsidian link when the
    schema says the property names a node (`links_to`) and such a node exists; else the value."""
    def link(edge_type: str, prop: str, value: Any, in_table: bool = False) -> str:
        et = store.registry.edge_types.get(edge_type)
        spec = et.properties.get(prop) if et else None
        target = index.get(spec.links_to, {}).get(str(value)) if spec and spec.links_to else None
        if target is None:
            return str(value)
        if target == str(value):
            return f"[[{target}]]"
        return f"[[{target}\\|{value}]]" if in_table else f"[[{target}|{value}]]"
    return link


def _line(edge: Edge, arrow: str, other: str, link: LinkValue | None = None) -> str:
    label = edge.type if edge.subtype is None else f"{edge.type} ({edge.subtype})"
    parts = [f"**{label}** {arrow} [[{other}]]"]
    if (period := _period(edge)) is not None:
        parts.append(period)
    parts += [f"{k}: {link(edge.type, k, v, False) if link else v}"
              for k, v in edge.properties.items() if v is not None]
    if edge.confidence != "documented":
        parts.append(f"*{edge.confidence}*")
    parts += [f"[{e.doc_type}]({e.url})" for e in edge.evidence]
    return "- " + " · ".join(parts)


def _tallies(edges: list[Edge], per: str, by: list[str], link: LinkValue | None = None) -> list[str]:
    """One table per `per` value (e.g. per vote): rows = first `by` key, columns = second."""
    lines: list[str] = []
    groups: dict[str, list[Edge]] = defaultdict(list)
    for edge in edges:
        groups[str(edge.properties.get(per, ""))].append(edge)
    for key, members in sorted(groups.items(), key=lambda kv: (kv[1][0].valid_from or "", kv[0])):
        first = members[0]
        row_key, col_key = (by + [None, None])[:2]
        columns = sorted({str(e.properties.get(col_key, "")) for e in members}) if col_key else ["count"]
        counts: Counter = Counter()
        for e in members:
            counts[(str(e.properties.get(row_key, "—")), str(e.properties.get(col_key, "")) if col_key else "count")] += 1
        rows = sorted({r for r, _ in counts})
        title = " · ".join(str(x) for x in (first.type, format_date(first.valid_from, first.from_precision),
                                            first.properties.get("subject"), f"{per} {key}") if x)
        source = f"[{first.evidence[0].doc_type}]({first.evidence[0].url})" if first.evidence else ""
        lines += [f"**{title}** {source}", "",
                  f"| {row_key or ''} | " + " | ".join(columns) + " | total |",
                  "|---|" + "---|" * (len(columns) + 1)]
        for r in rows:
            cells = [counts[(r, c)] for c in columns]
            shown = link(first.type, row_key, r, True) if link and row_key else r
            lines.append(f"| {shown} | " + " | ".join(str(c or "") for c in cells) + f" | {sum(cells)} |")
        totals = [sum(counts[(r, c)] for r in rows) for c in columns]
        lines += [f"| **total** | " + " | ".join(str(t) for t in totals) + f" | {sum(totals)} |", ""]
    return lines


def _color_groups(store: GraphStore) -> list[dict[str, Any]]:
    groups = []
    for name, node_type in store.registry.node_types.items():
        color = str(node_type.style.get("color", "")).lstrip("#")
        if re.fullmatch(r"[0-9a-fA-F]{6}", color):
            groups.append({"query": f"tag:#{name}", "color": {"a": 1, "rgb": int(color, 16)}})
    return groups


def _write_settings(store: GraphStore, out_dir: Path) -> None:
    settings_dir = out_dir / ".obsidian"
    settings_dir.mkdir(parents=True, exist_ok=True)
    graph_file = settings_dir / "graph.json"
    settings: dict[str, Any] = {}
    if graph_file.exists():
        try:
            settings = json.loads(graph_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            settings = {}
    settings["colorGroups"] = _color_groups(store)
    graph_file.write_text(json.dumps(settings, indent=2), encoding="utf-8")


PHOTO_MODES = ("remote", "download", "none")
PHOTO_FOLDER = "_photos"


# Image properties shown at the top of a note: (url property, credit property).
IMAGE_PROPERTIES = (("photo_url", "photo_credit", "Photo"), ("logo_url", "logo_credit", "Logo"))
_HIDDEN_PROPERTIES = {p for url, credit, _ in IMAGE_PROPERTIES for p in (url, credit)}


def _photo_markdown(node: Node, mode: str, out_dir: Path, photo_cache: Path | None) -> list[str]:
    """The photo (person) or logo (party) at the top of a note.

    remote:   shown straight from the source site (nothing is downloaded).
    download: saved once into raw/photos (cached) and copied into the vault, for offline use.
    """
    url = credit = None
    kind = "Photo"
    for url_key, credit_key, kind_name in IMAGE_PROPERTIES:
        if node.properties.get(url_key):
            url, credit, kind = node.properties[url_key], node.properties.get(credit_key), kind_name
            break
    if not url or mode == "none":
        return []
    caption = [f"*{kind}: {credit}*", ""] if credit else [""]
    if mode == "remote":
        return [f"![{node.label}|180]({url})", *caption]
    from ..sources.fetch import Fetcher  # only needed when downloading

    suffix = Path(url.split("?")[0]).suffix.lower() or ".jpg"
    doc = Fetcher(photo_cache or Path("raw/photos")).get(url, suffix=suffix)
    target = out_dir / PHOTO_FOLDER / f"{_BAD_CHARS.sub('-', node.id).replace(':', '-')}{suffix}"
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists() or target.stat().st_size != doc.path.stat().st_size:
        target.write_bytes(doc.path.read_bytes())
    return [f"![[{target.name}|180]]", *caption]


def export_obsidian(
    store: GraphStore,
    out_dir: str | Path,
    layers: Iterable[str] | None = None,
    at: str | None = None,
    window: tuple[str, str] | None = None,
    types: Iterable[str] | None = None,
    exclude_types: Iterable[str] | None = None,
    photos: str = "remote",
    photo_cache: str | Path | None = None,
) -> int:
    if photos not in PHOTO_MODES:
        raise ValueError(f"photos must be one of {PHOTO_MODES}")
    out_dir = Path(out_dir)
    registry = store.registry
    nodes = list(store.iter_nodes())
    names = file_names(nodes)
    link = make_linker(store, link_index(nodes, names))

    lines: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    summarized: dict[str, dict[str, list[Edge]]] = defaultdict(lambda: defaultdict(list))
    for edge in store.iter_edges(types=types, layers=layers, at=at, window=window, exclude_types=exclude_types):
        et = registry.edge_types[edge.type]
        forward = "→" if et.directed else "↔"
        backward = "←" if et.directed else "↔"
        lines[edge.source][et.layer].append(_line(edge, forward, names[edge.target], link))
        if et.style.get("summarize_at_target"):
            summarized[edge.target][edge.type].append(edge)
        else:
            lines[edge.target][et.layer].append(_line(edge, backward, names[edge.source], link))

    for node in nodes:
        front: dict[str, Any] = {"id": node.id, "type": node.type, "tags": [node.type]}
        if node.aliases:
            front["aliases"] = node.aliases
        front.update({k: v for k, v in node.properties.items()
                      if v is not None and k not in _LONG_PROPERTIES and k not in _HIDDEN_PROPERTIES})
        body = ["---", yaml.safe_dump(front, allow_unicode=True, sort_keys=False).strip(), "---",
                "", f"# {node.label}", ""]
        body += _photo_markdown(node, photos, out_dir, Path(photo_cache) if photo_cache else None)
        for key in _LONG_PROPERTIES:
            if node.properties.get(key):
                body += [f"> {node.properties[key]}", ""]
        layers_here = lines.get(node.id, {})
        if layers_here:
            body += ["## Connections", ""]
            for layer in registry.layers:
                if layer in layers_here:
                    body += [f"### {layer}", *sorted(layers_here[layer]), ""]
        for edge_type, edges in summarized.get(node.id, {}).items():
            spec = registry.edge_types[edge_type].style["summarize_at_target"]
            body += [f"## {edge_type}", "", *_tallies(edges, spec.get("per", "id"), list(spec.get("by", [])), link)]
        if not layers_here and node.id not in summarized:
            body.append("*No connections in this export.*")
        folder = out_dir / node.type
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{names[node.id]}.md").write_text("\n".join(body) + "\n", encoding="utf-8")
    _write_settings(store, out_dir)
    return len(nodes)
