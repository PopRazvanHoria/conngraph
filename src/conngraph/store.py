"""SQLite storage. One generic edge table: type-specific fields live in a JSON column and
are validated against the registry, so new edge types need no database migration."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

from .models import Edge, Evidence, Node, normalize_date
from .registry import Registry, ValidationError

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS nodes (
    id             TEXT PRIMARY KEY,
    type           TEXT NOT NULL,
    label          TEXT NOT NULL,
    properties     TEXT NOT NULL DEFAULT '{}',
    aliases        TEXT NOT NULL DEFAULT '[]',
    schema_version INTEGER NOT NULL,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS edges (
    id             TEXT PRIMARY KEY,
    type           TEXT NOT NULL,
    subtype        TEXT,
    source_id      TEXT NOT NULL REFERENCES nodes(id),
    target_id      TEXT NOT NULL REFERENCES nodes(id),
    valid_from     TEXT,
    valid_to       TEXT,
    from_precision TEXT,
    to_precision   TEXT,
    end_reason     TEXT,
    last_seen      TEXT,
    seen_precision TEXT,
    effective_to   TEXT,
    confidence     TEXT NOT NULL,
    weight         REAL NOT NULL,
    properties     TEXT NOT NULL DEFAULT '{}',
    evidence       TEXT NOT NULL DEFAULT '[]',
    schema_version INTEGER NOT NULL,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_nodes_type   ON nodes(type);
CREATE INDEX IF NOT EXISTS idx_edges_type   ON edges(type);
CREATE INDEX IF NOT EXISTS idx_edges_source ON edges(source_id);
CREATE INDEX IF NOT EXISTS idx_edges_target ON edges(target_id);
CREATE INDEX IF NOT EXISTS idx_edges_time   ON edges(valid_from, effective_to);

-- Raw documents (iteration 2+): kept so extractors can be rerun on old data.
CREATE TABLE IF NOT EXISTS documents (
    id           TEXT PRIMARY KEY,
    url          TEXT,
    doc_type     TEXT NOT NULL,
    sha256       TEXT,
    path         TEXT,
    retrieved_at TEXT
);
"""

_NODE_UPSERT = """
INSERT INTO nodes (id, type, label, properties, aliases, schema_version, created_at, updated_at)
VALUES (:id, :type, :label, :properties, :aliases, :schema_version, :now, :now)
ON CONFLICT(id) DO UPDATE SET
    type = excluded.type, label = excluded.label, properties = excluded.properties,
    aliases = excluded.aliases, schema_version = excluded.schema_version, updated_at = excluded.updated_at
"""

_EDGE_COLUMNS = (
    "id", "type", "subtype", "source_id", "target_id", "valid_from", "valid_to",
    "from_precision", "to_precision", "end_reason", "last_seen", "seen_precision", "effective_to",
    "confidence", "weight", "properties", "evidence", "schema_version",
)
_EDGE_UPSERT = (
    f"INSERT INTO edges ({', '.join(_EDGE_COLUMNS)}, created_at, updated_at) "
    f"VALUES ({', '.join(':' + c for c in _EDGE_COLUMNS)}, :now, :now) "
    "ON CONFLICT(id) DO UPDATE SET "
    + ", ".join(f"{c} = excluded.{c}" for c in _EDGE_COLUMNS if c != "id")
    + ", updated_at = excluded.updated_at"
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class GraphStore:
    def __init__(self, path: str | Path, registry: Registry):
        self.registry = registry
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(_SCHEMA_SQL)
        self.conn.execute(
            "INSERT INTO meta (key, value) VALUES ('schema_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(registry.version),),
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> GraphStore:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # ---- writing -------------------------------------------------------------

    def _node_type(self, node_id: str, pending: dict[str, str] | None = None) -> str | None:
        if pending and node_id in pending:
            return pending[node_id]
        row = self.conn.execute("SELECT type FROM nodes WHERE id = ?", (node_id,)).fetchone()
        return row["type"] if row else None

    def _prepare_edge(self, edge: Edge, pending: dict[str, str] | None = None) -> list[str]:
        """Normalize an edge in place (direction, weight, id) and return its problems."""
        et = self.registry.edge_types.get(edge.type)
        if et is not None:
            if not et.directed and edge.source > edge.target:
                edge.source, edge.target = edge.target, edge.source
            if edge.weight is None:
                value = edge.properties.get(et.weight) if et.weight else None
                edge.weight = float(value) if value is not None else 1.0
        if edge.id is None:
            edge.id = edge.make_id()
        return self.registry.validate_edge(
            edge, self._node_type(edge.source, pending), self._node_type(edge.target, pending)
        )

    def _write_node(self, node: Node) -> None:
        self.conn.execute(_NODE_UPSERT, {
            "id": node.id, "type": node.type, "label": node.label,
            "properties": json.dumps(node.properties, ensure_ascii=False),
            "aliases": json.dumps(node.aliases, ensure_ascii=False),
            "schema_version": self.registry.version, "now": _now(),
        })

    def _write_edge(self, edge: Edge) -> None:
        self.conn.execute(_EDGE_UPSERT, {
            "id": edge.id, "type": edge.type, "subtype": edge.subtype,
            "source_id": edge.source, "target_id": edge.target,
            "valid_from": edge.valid_from, "valid_to": edge.valid_to,
            "from_precision": edge.from_precision, "to_precision": edge.to_precision,
            "end_reason": edge.end_reason, "last_seen": edge.last_seen, "seen_precision": edge.seen_precision,
            "effective_to": edge.effective_to, "confidence": edge.confidence,
            "weight": edge.weight,
            "properties": json.dumps(edge.properties, ensure_ascii=False),
            "evidence": json.dumps([e.to_dict() for e in edge.evidence], ensure_ascii=False),
            "schema_version": self.registry.version, "now": _now(),
        })

    @staticmethod
    def merge_nodes(old: Node, new: Node) -> Node:
        """Combine what two sources say about the same node.

        The first label is kept and other labels become aliases; properties are combined,
        and a non-empty new value replaces an old one. An empty string removes the property (a hand
        correction: `summary: ""` takes an outdated summary away).
        """
        aliases = list(dict.fromkeys(
            [*old.aliases, *([new.label] if new.label != old.label else []), *new.aliases]
        ))
        aliases = [a for a in aliases if a != old.label]
        properties = {**old.properties, **{k: v for k, v in new.properties.items() if v is not None}}
        properties = {k: v for k, v in properties.items() if v != ""}
        return Node(old.id, old.type, old.label, properties, aliases)

    def _merge_with_stored(self, node: Node) -> tuple[Node, list[str]]:
        stored = self.get_node(node.id)
        if stored is None:
            return node, []
        if stored.type != node.type:
            return node, [f"node {node.id}: already stored as {stored.type}, cannot become {node.type}"]
        return self.merge_nodes(stored, node), []

    def upsert_node(self, node: Node) -> None:
        node, errors = self._merge_with_stored(node)
        errors += self.registry.validate_node(node)
        if errors:
            raise ValidationError(errors)
        with self.conn:
            self._write_node(node)

    def upsert_edge(self, edge: Edge) -> str:
        errors = self._prepare_edge(edge)
        if errors:
            raise ValidationError(errors)
        with self.conn:
            self._write_edge(edge)
        return edge.id

    def import_data(self, data: dict[str, Any]) -> tuple[int, int]:
        """Import {"nodes": [...], "edges": [...]} all or nothing.

        Every problem in the whole file is reported at once, and nothing is written if any exist.
        """
        errors: list[str] = []
        by_id: dict[str, Node] = {}
        edges: list[Edge] = []
        for i, raw in enumerate(data.get("nodes") or []):
            try:
                node = Node.from_dict(raw)
            except ValueError as exc:
                errors.append(f"nodes[{i}]: {exc}")
                continue
            if node.id in by_id:
                if by_id[node.id].type != node.type:
                    errors.append(f"nodes[{i}]: {node.id} appears with two types")
                    continue
                by_id[node.id] = self.merge_nodes(by_id[node.id], node)
            else:
                by_id[node.id] = node
        nodes = []
        for node in by_id.values():
            node, problems = self._merge_with_stored(node)
            errors += problems + self.registry.validate_node(node)
            nodes.append(node)
        pending = {n.id: n.type for n in nodes}
        for i, raw in enumerate(data.get("edges") or []):
            try:
                edge = Edge.from_dict(raw)
            except ValueError as exc:
                errors.append(f"edges[{i}]: {exc}")
                continue
            errors += self._prepare_edge(edge, pending)
            edges.append(edge)
        if errors:
            raise ValidationError(errors)
        with self.conn:
            for node in nodes:
                self._write_node(node)
            for edge in edges:
                self._write_edge(edge)
        return len(nodes), len(edges)

    # ---- reading -------------------------------------------------------------

    @staticmethod
    def _row_to_node(row: sqlite3.Row) -> Node:
        return Node(row["id"], row["type"], row["label"],
                    json.loads(row["properties"]), json.loads(row["aliases"]))

    @staticmethod
    def _row_to_edge(row: sqlite3.Row) -> Edge:
        return Edge(
            id=row["id"], type=row["type"], subtype=row["subtype"],
            source=row["source_id"], target=row["target_id"],
            valid_from=row["valid_from"], valid_to=row["valid_to"],
            from_precision=row["from_precision"], to_precision=row["to_precision"],
            end_reason=row["end_reason"], last_seen=row["last_seen"], seen_precision=row["seen_precision"],
            confidence=row["confidence"], weight=row["weight"],
            properties=json.loads(row["properties"]),
            evidence=[Evidence(**e) for e in json.loads(row["evidence"])],
        )

    def get_node(self, node_id: str) -> Node | None:
        row = self.conn.execute("SELECT * FROM nodes WHERE id = ?", (node_id,)).fetchone()
        return self._row_to_node(row) if row else None

    def iter_nodes(self, types: Iterable[str] | None = None) -> Iterator[Node]:
        sql, params = "SELECT * FROM nodes", []
        if types is not None:
            types = list(types)
            sql += f" WHERE type IN ({', '.join('?' * len(types))})"
            params = types
        for row in self.conn.execute(sql + " ORDER BY id", params):
            yield self._row_to_node(row)

    def iter_edges(
        self,
        types: Iterable[str] | None = None,
        layers: Iterable[str] | None = None,
        at: str | None = None,
        window: tuple[str, str] | None = None,
        clustering_only: bool = False,
        exclude_types: Iterable[str] | None = None,
    ) -> Iterator[Edge]:
        """Edges filtered by type, layer and time.

        ``at``: active on that day (a snapshot). ``window``: active at any point in [start, end].
        Edges without dates count as always active.
        """
        if at is not None and window is not None:
            raise ValueError("use either 'at' or 'window', not both")
        wanted: set[str] | None = None
        if types is not None:
            wanted = set(types)
        if layers is not None:
            in_layers = set(self.registry.edge_types_in_layers(layers))
            wanted = in_layers if wanted is None else wanted & in_layers
        if clustering_only:
            clustered = {n for n, et in self.registry.edge_types.items() if et.clustering}
            wanted = clustered if wanted is None else wanted & clustered
        if exclude_types:
            wanted = (set(self.registry.edge_types) if wanted is None else wanted) - set(exclude_types)

        clauses, params = [], []
        if wanted is not None:
            if not wanted:
                return
            clauses.append(f"type IN ({', '.join('?' * len(wanted))})")
            params += sorted(wanted)
        if at is not None:
            day, _ = normalize_date(at)
            window = (day, day)
        if window is not None:
            start, _ = normalize_date(window[0])
            end, _ = normalize_date(window[1], end=True)
            clauses.append("(valid_from IS NULL OR valid_from <= ?) AND (effective_to IS NULL OR effective_to >= ?)")
            params += [end, start]
        sql = "SELECT * FROM edges"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        for row in self.conn.execute(sql + " ORDER BY id", params):
            yield self._row_to_edge(row)

    def date_range(self) -> tuple[str | None, str | None]:
        """Earliest start and latest end/last-seen date across all edges (for a time slider)."""
        row = self.conn.execute(
            "SELECT MIN(valid_from) AS lo, MAX(MAX(COALESCE(effective_to, ''), COALESCE(last_seen, ''), "
            "COALESCE(valid_from, ''))) AS hi FROM edges"
        ).fetchone()
        return row["lo"], (row["hi"] or None)

    def stats(self) -> dict[str, Any]:
        nodes = Counter(r["type"] for r in self.conn.execute("SELECT type FROM nodes"))
        edges = Counter(r["type"] for r in self.conn.execute("SELECT type FROM edges"))
        start, end = self.date_range()
        return {"nodes": dict(nodes), "edges": dict(edges), "from": start, "to": end}
