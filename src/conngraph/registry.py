"""The schema registry: node, edge and layer types are data, loaded from YAML.

Everything that depends on types (validation, filters, exports, the legend) reads them from
here, so adding a type to schema/*.yaml needs no code change.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import yaml

from .models import CONFIDENCE_LEVELS, END_REASONS, Edge, Node, normalize_date

PROPERTY_TYPES = ("string", "number", "integer", "boolean", "date", "enum", "list")


class SchemaError(ValueError):
    """The schema files themselves are inconsistent."""


class ValidationError(ValueError):
    """A node or edge does not match the schema. Holds every problem found."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("; ".join(errors))


@dataclass(frozen=True)
class PropertySpec:
    name: str
    type: str
    required: bool = False
    values: tuple[str, ...] = ()
    links_to: str | None = None  # node type whose names/aliases this value refers to (for exports)

    def check(self, value: Any) -> str | None:
        kind = self.type
        is_bool = isinstance(value, bool)
        if kind == "string" and not isinstance(value, str):
            return f"{self.name}: expected a string, got {value!r}"
        if kind == "integer" and (is_bool or not isinstance(value, int)):
            return f"{self.name}: expected an integer, got {value!r}"
        if kind == "number" and (is_bool or not isinstance(value, (int, float))):
            return f"{self.name}: expected a number, got {value!r}"
        if kind == "boolean" and not is_bool:
            return f"{self.name}: expected true/false, got {value!r}"
        if kind == "date":
            try:
                normalize_date(value)
            except ValueError as exc:
                return f"{self.name}: {exc}"
        if kind == "enum" and value not in self.values:
            return f"{self.name}: {value!r} is not one of {list(self.values)}"
        if kind == "list":  # a list of strings; with 'values', each item must be one of them
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                return f"{self.name}: expected a list of strings, got {value!r}"
            wrong = [v for v in value if self.values and v not in self.values]
            if wrong:
                return f"{self.name}: {wrong} not among {list(self.values)}"
        return None


@dataclass(frozen=True)
class Layer:
    name: str
    description: str = ""
    color: str = "#888888"


@dataclass(frozen=True)
class NodeType:
    name: str
    description: str = ""
    properties: dict[str, PropertySpec] = field(default_factory=dict)
    style: dict[str, Any] = field(default_factory=dict)
    deprecated: bool = False
    replaced_by: str | None = None
    since_version: int = 1


@dataclass(frozen=True)
class EdgeType:
    name: str
    layer: str
    from_types: tuple[str, ...]
    to_types: tuple[str, ...]
    description: str = ""
    directed: bool = True
    temporal: bool = True
    weight: str | None = None
    subtypes: tuple[str, ...] = ()
    properties: dict[str, PropertySpec] = field(default_factory=dict)
    clustering: bool = True
    style: dict[str, Any] = field(default_factory=dict)
    deprecated: bool = False
    replaced_by: str | None = None
    since_version: int = 1


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise SchemaError(f"missing schema file: {path}")
    with path.open(encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, dict):
        raise SchemaError(f"{path}: expected a mapping at the top level")
    return data


def _parse_properties(owner: str, raw: dict[str, Any] | None) -> dict[str, PropertySpec]:
    specs: dict[str, PropertySpec] = {}
    for name, spec in (raw or {}).items():
        if isinstance(spec, str):
            spec = {"type": spec}
        kind = spec.get("type")
        if kind not in PROPERTY_TYPES:
            raise SchemaError(f"{owner}.{name}: unknown property type {kind!r}")
        values = tuple(spec.get("values") or ())
        if kind == "enum" and not values:
            raise SchemaError(f"{owner}.{name}: an enum needs 'values'")
        specs[name] = PropertySpec(name, kind, bool(spec.get("required", False)), values, spec.get("links_to"))
    return specs


def _check_properties(specs: dict[str, PropertySpec], props: dict[str, Any], where: str) -> list[str]:
    errors = []
    for key, value in props.items():
        spec = specs.get(key)
        if spec is None:
            errors.append(f"{where}: unknown property {key!r} (add it to the schema first)")
        elif value is not None and (problem := spec.check(value)):
            errors.append(f"{where}: {problem}")
    for name, spec in specs.items():
        if spec.required and props.get(name) is None:
            errors.append(f"{where}: missing required property {name!r}")
    return errors


class Registry:
    def __init__(self, version: int, layers: dict[str, Layer],
                 node_types: dict[str, NodeType], edge_types: dict[str, EdgeType]):
        self.version = version
        self.layers = layers
        self.node_types = node_types
        self.edge_types = edge_types
        self._check_consistency()

    @classmethod
    def load(cls, schema_dir: str | Path) -> Registry:
        schema_dir = Path(schema_dir)
        meta = _read_yaml(schema_dir / "schema.yaml")
        nodes_raw = _read_yaml(schema_dir / "node_types.yaml")
        edges_raw = _read_yaml(schema_dir / "edge_types.yaml")

        layers = {
            name: Layer(name, spec.get("description", ""), spec.get("color", "#888888"))
            for name, spec in (meta.get("layers") or {}).items()
        }
        node_types = {
            name: NodeType(
                name=name,
                description=spec.get("description", ""),
                properties=_parse_properties(name, spec.get("properties")),
                style=dict(spec.get("style") or {}),
                deprecated=bool(spec.get("deprecated", False)),
                replaced_by=spec.get("replaced_by"),
                since_version=int(spec.get("since_version", 1)),
            )
            for name, spec in nodes_raw.items()
        }
        edge_types = {}
        for name, spec in edges_raw.items():
            for key in ("layer", "from", "to"):
                if key not in spec:
                    raise SchemaError(f"edge type {name}: missing {key!r}")
            edge_types[name] = EdgeType(
                name=name,
                layer=spec["layer"],
                from_types=tuple(spec["from"]),
                to_types=tuple(spec["to"]),
                description=spec.get("description", ""),
                directed=bool(spec.get("directed", True)),
                temporal=bool(spec.get("temporal", True)),
                weight=spec.get("weight"),
                subtypes=tuple(spec.get("subtypes") or ()),
                properties=_parse_properties(name, spec.get("properties")),
                clustering=bool(spec.get("clustering", True)),
                style=dict(spec.get("style") or {}),
                deprecated=bool(spec.get("deprecated", False)),
                replaced_by=spec.get("replaced_by"),
                since_version=int(spec.get("since_version", 1)),
            )
        return cls(int(meta.get("version", 1)), layers, node_types, edge_types)

    def _check_consistency(self) -> None:
        errors = []
        for et in self.edge_types.values():
            if et.layer not in self.layers:
                errors.append(f"edge type {et.name}: unknown layer {et.layer!r}")
            for node_type in et.from_types + et.to_types:
                if node_type not in self.node_types:
                    errors.append(f"edge type {et.name}: unknown node type {node_type!r}")
            for spec in et.properties.values():
                if spec.links_to and spec.links_to not in self.node_types:
                    errors.append(f"edge type {et.name}.{spec.name}: links_to {spec.links_to!r} is not a node type")
            if et.weight and et.weight not in et.properties:
                errors.append(f"edge type {et.name}: weight property {et.weight!r} is not defined")
            if et.replaced_by and et.replaced_by not in self.edge_types:
                errors.append(f"edge type {et.name}: replaced_by {et.replaced_by!r} does not exist")
        for nt in self.node_types.values():
            if nt.replaced_by and nt.replaced_by not in self.node_types:
                errors.append(f"node type {nt.name}: replaced_by {nt.replaced_by!r} does not exist")
        if errors:
            raise SchemaError("; ".join(errors))

    def edge_types_in_layers(self, layers: Iterable[str]) -> list[str]:
        layers = set(layers)
        unknown = layers - set(self.layers)
        if unknown:
            raise ValidationError([f"unknown layer(s): {sorted(unknown)}"])
        return [name for name, et in self.edge_types.items() if et.layer in layers]

    def validate_node(self, node: Node) -> list[str]:
        where = f"node {node.id}"
        nt = self.node_types.get(node.type)
        if nt is None:
            return [f"{where}: unknown node type {node.type!r}"]
        errors = _check_properties(nt.properties, node.properties, where)
        if nt.deprecated:
            errors.append(f"{where}: node type {nt.name} is deprecated, use {nt.replaced_by}")
        return errors

    def validate_edge(self, edge: Edge, source_type: str | None, target_type: str | None) -> list[str]:
        where = f"edge {edge.type} {edge.source} -> {edge.target}"
        et = self.edge_types.get(edge.type)
        if et is None:
            return [f"{where}: unknown edge type {edge.type!r}"]
        errors = []
        if et.deprecated:
            errors.append(f"{where}: edge type {et.name} is deprecated, use {et.replaced_by}")
        if source_type is None:
            errors.append(f"{where}: source node {edge.source!r} does not exist")
        elif source_type not in et.from_types:
            errors.append(f"{where}: source must be one of {list(et.from_types)}, not {source_type}")
        if target_type is None:
            errors.append(f"{where}: target node {edge.target!r} does not exist")
        elif target_type not in et.to_types:
            errors.append(f"{where}: target must be one of {list(et.to_types)}, not {target_type}")
        if et.subtypes and edge.subtype not in et.subtypes:
            errors.append(f"{where}: subtype must be one of {list(et.subtypes)}, not {edge.subtype!r}")
        if not et.subtypes and edge.subtype is not None:
            errors.append(f"{where}: {et.name} has no subtypes")
        errors += _check_properties(et.properties, edge.properties, where)

        if edge.confidence not in CONFIDENCE_LEVELS:
            errors.append(f"{where}: confidence must be one of {list(CONFIDENCE_LEVELS)}")
        if not edge.evidence:
            errors.append(f"{where}: every edge needs at least one piece of evidence")

        has_time = any(v is not None for v in (edge.valid_from, edge.valid_to, edge.end_reason, edge.last_seen))
        if not et.temporal and has_time:
            errors.append(f"{where}: {et.name} is not temporal, so it takes no dates")
        if edge.end_reason is not None and edge.end_reason not in END_REASONS:
            errors.append(f"{where}: end_reason must be one of {list(END_REASONS)}")
        if edge.end_reason in ("explicit", "inferred") and edge.valid_to is None:
            errors.append(f"{where}: end_reason {edge.end_reason!r} needs valid_to")
        if edge.end_reason == "unknown":
            if edge.valid_to is not None:
                errors.append(f"{where}: end_reason 'unknown' means valid_to is not known; leave it empty")
            if edge.last_seen is None:
                errors.append(f"{where}: end_reason 'unknown' needs last_seen")
        if edge.valid_to is not None and edge.end_reason is None:
            errors.append(f"{where}: valid_to needs an end_reason")
        if edge.valid_from and edge.effective_to and edge.valid_from > edge.effective_to:
            errors.append(f"{where}: the tie ends before it starts")
        return errors
