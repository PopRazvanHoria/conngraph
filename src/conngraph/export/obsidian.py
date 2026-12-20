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
from typing import Any, Iterable

import yaml

from ..models import Edge, Node, format_date
from ..store import GraphStore

_BAD_CHARS = re.compile(r'[\\/:*?"<>|#^\[\]]')
_LONG_PROPERTIES = ("summary",)  # shown in the note body instead of the frontmatter


def _file_names(nodes: list[Node]) -> dict[str, str]:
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


def _line(edge: Edge, arrow: str, other: str) -> str:
    label = edge.type if edge.subtype is None else f"{edge.type} ({edge.subtype})"
    parts = [f"**{label}** {arrow} [[{other}]]"]
    if (period := _period(edge)) is not None:
        parts.append(period)
    parts += [f"{k}: {v}" for k, v in edge.properties.items() if v is not None]
    if edge.confidence != "documented":
        parts.append(f"*{edge.confidence}*")
    parts += [f"[{e.doc_type}]({e.url})" for e in edge.evidence]
    return "- " + " · ".join(parts)


def _tallies(edges: list[Edge], per: str, by: list[str]) -> list[str]:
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
            lines.append(f"| {r} | " + " | ".join(str(c or "") for c in cells) + f" | {sum(cells)} |")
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


def export_obsidian(
    store: GraphStore,
    out_dir: str | Path,
    layers: Iterable[str] | None = None,
    at: str | None = None,
    window: tuple[str, str] | None = None,
    types: Iterable[str] | None = None,
    exclude_types: Iterable[str] | None = None,
) -> int:
    out_dir = Path(out_dir)
    registry = store.registry
    nodes = list(store.iter_nodes())
    names = _file_names(nodes)

    lines: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    summarized: dict[str, dict[str, list[Edge]]] = defaultdict(lambda: defaultdict(list))
    for edge in store.iter_edges(types=types, layers=layers, at=at, window=window, exclude_types=exclude_types):
        et = registry.edge_types[edge.type]
        forward = "→" if et.directed else "↔"
        backward = "←" if et.directed else "↔"
        lines[edge.source][et.layer].append(_line(edge, forward, names[edge.target]))
        if et.style.get("summarize_at_target"):
            summarized[edge.target][edge.type].append(edge)
        else:
            lines[edge.target][et.layer].append(_line(edge, backward, names[edge.source]))

    for node in nodes:
        front: dict[str, Any] = {"id": node.id, "type": node.type, "tags": [node.type]}
        if node.aliases:
            front["aliases"] = node.aliases
        front.update({k: v for k, v in node.properties.items() if v is not None and k not in _LONG_PROPERTIES})
        body = ["---", yaml.safe_dump(front, allow_unicode=True, sort_keys=False).strip(), "---",
                "", f"# {node.label}", ""]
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
            body += [f"## {edge_type}", "", *_tallies(edges, spec.get("per", "id"), list(spec.get("by", [])))]
        if not layers_here and node.id not in summarized:
            body.append("*No connections in this export.*")
        folder = out_dir / node.type
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{names[node.id]}.md").write_text("\n".join(body) + "\n", encoding="utf-8")
    _write_settings(store, out_dir)
    return len(nodes)
