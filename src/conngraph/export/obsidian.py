"""Obsidian export: one note per node, connections as [[links]], so Obsidian's graph view
shows the network. Each connection line carries its dates and source."""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

import yaml

from ..models import Edge, Node, format_date
from ..store import GraphStore

_BAD_CHARS = re.compile(r'[\\/:*?"<>|#^\[\]]')


def _file_names(nodes: list[Node]) -> dict[str, str]:
    """A unique, filesystem-safe note name per node (Obsidian links resolve by name)."""
    names: dict[str, str] = {}
    used: set[str] = set()
    for node in nodes:
        base = _BAD_CHARS.sub("-", node.label).strip(" .") or node.id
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


def export_obsidian(
    store: GraphStore,
    out_dir: str | Path,
    layers: Iterable[str] | None = None,
    at: str | None = None,
    window: tuple[str, str] | None = None,
) -> int:
    out_dir = Path(out_dir)
    registry = store.registry
    nodes = list(store.iter_nodes())
    names = _file_names(nodes)

    by_node: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for edge in store.iter_edges(layers=layers, at=at, window=window):
        et = registry.edge_types[edge.type]
        forward = "→" if et.directed else "↔"
        backward = "←" if et.directed else "↔"
        by_node[edge.source][et.layer].append(_line(edge, forward, names[edge.target]))
        by_node[edge.target][et.layer].append(_line(edge, backward, names[edge.source]))

    for node in nodes:
        front: dict[str, Any] = {"id": node.id, "type": node.type, "tags": [node.type]}
        if node.aliases:
            front["aliases"] = node.aliases
        front.update({k: v for k, v in node.properties.items() if v is not None})
        body = ["---", yaml.safe_dump(front, allow_unicode=True, sort_keys=False).strip(), "---",
                "", f"# {node.label}", ""]
        layers_here = by_node.get(node.id, {})
        if layers_here:
            body += ["## Connections", ""]
            for layer in registry.layers:
                if layer in layers_here:
                    body += [f"### {layer}", *sorted(layers_here[layer]), ""]
        else:
            body.append("*No connections in this export.*")
        folder = out_dir / node.type
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{names[node.id]}.md").write_text("\n".join(body) + "\n", encoding="utf-8")
    return len(nodes)
