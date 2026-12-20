"""GEXF export for Gephi. Temporal edges get start/end dates, so Gephi's timeline works as
a time slider. Edges without dates are always visible."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

import networkx as nx

from ..store import GraphStore


def _scalars(values: dict[str, Any]) -> dict[str, Any]:
    """GEXF attributes must be simple values: drop empties, stringify the rest."""
    out = {}
    for key, value in values.items():
        if value is None:
            continue
        out[key] = value if isinstance(value, (str, int, float, bool)) else str(value)
    return out


def build_graph(
    store: GraphStore,
    layers: Iterable[str] | None = None,
    at: str | None = None,
    window: tuple[str, str] | None = None,
) -> nx.MultiDiGraph:
    registry = store.registry
    graph = nx.MultiDiGraph()
    for node in store.iter_nodes():
        attrs = {"label": node.label, "node_type": node.type}
        attrs.update({f"p_{k}": v for k, v in node.properties.items()})
        graph.add_node(node.id, **_scalars(attrs))

    for edge in store.iter_edges(layers=layers, at=at, window=window):
        et = registry.edge_types[edge.type]
        attrs = {
            "id": edge.id,
            "label": edge.type if edge.subtype is None else f"{edge.type}:{edge.subtype}",
            "relation": edge.type,
            "subtype": edge.subtype,
            "layer": et.layer,
            "color_hex": registry.layers[et.layer].color,
            "confidence": edge.confidence,
            "end_reason": edge.end_reason,
            "weight": edge.weight,
            "source_url": edge.evidence[0].url if edge.evidence else None,
            "start": edge.valid_from,
            "end": edge.effective_to,
            # Kept as an attribute: per-edge "undirected" in a directed GEXF breaks some readers.
            "directed": et.directed,
        }
        attrs.update({f"p_{k}": v for k, v in edge.properties.items()})
        graph.add_edge(edge.source, edge.target, key=edge.id, **_scalars(attrs))
    return graph


def export_gexf(store: GraphStore, path: str | Path, **filters: Any) -> nx.MultiDiGraph:
    graph = build_graph(store, **filters)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    nx.write_gexf(graph, str(path))
    return graph
