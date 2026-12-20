import shutil

import pytest

from conngraph import Edge, Node, Registry, SchemaError

from conftest import SCHEMA_DIR

EVIDENCE = [{"url": "https://example.org", "doc_type": "fictional"}]


def _edge(**kw):
    return Edge.from_dict({"evidence": EVIDENCE, **kw})


def test_schema_loads(registry):
    assert registry.version == 1
    assert "SHAREHOLDER" in registry.edge_types
    assert registry.edge_types["FAMILY"].directed is False
    assert registry.edge_types["MEMBER_OF"].clustering is False
    assert set(registry.edge_types_in_layers(["business"])) == {"SHAREHOLDER", "ADMINISTRATOR"}


def test_new_edge_type_needs_only_yaml(tmp_path, registry):
    """The extensibility promise: a new relationship is one YAML entry, no code."""
    schema = tmp_path / "schema"
    shutil.copytree(SCHEMA_DIR, schema)
    with (schema / "edge_types.yaml").open("a", encoding="utf-8") as handle:
        handle.write(
            "\nDONATED_TO:\n  layer: money\n  from: [Person, Company]\n  to: [Party]\n"
            "  weight: amount_lei\n  properties:\n    amount_lei: { type: number, required: true }\n"
        )
    extended = Registry.load(schema)
    edge = _edge(type="DONATED_TO", source="p", target="x", valid_from="2020", properties={"amount_lei": 5000})
    assert extended.validate_edge(edge, "Person", "Party") == []
    assert "DONATED_TO" not in registry.edge_types


def test_inconsistent_schema_is_refused(tmp_path):
    schema = tmp_path / "schema"
    shutil.copytree(SCHEMA_DIR, schema)
    with (schema / "edge_types.yaml").open("a", encoding="utf-8") as handle:
        handle.write("\nBROKEN:\n  layer: nowhere\n  from: [Alien]\n  to: [Person]\n")
    with pytest.raises(SchemaError) as info:
        Registry.load(schema)
    assert "unknown layer" in str(info.value) and "Alien" in str(info.value)


def test_node_properties_are_checked(registry):
    node = Node("inst:x", "Institution", "X", {"level": "galactic", "mayor": "someone"})
    errors = registry.validate_node(node)
    assert any("not one of" in e for e in errors)
    assert any("unknown property 'mayor'" in e for e in errors)
    assert any("missing required" in e for e in registry.validate_node(Node("inst:y", "Institution", "Y")))


@pytest.mark.parametrize("edge_kw, types, message", [
    ({"type": "SHAREHOLDER", "source": "a", "target": "b"}, ("Party", "Company"), "source must be one of"),
    ({"type": "NOT_A_TYPE", "source": "a", "target": "b"}, ("Person", "Person"), "unknown edge type"),
    ({"type": "FAMILY", "source": "a", "target": "b"}, ("Person", "Person"), "subtype must be one of"),
    ({"type": "FAMILY", "subtype": "cousin", "source": "a", "target": "b"}, ("Person", "Person"), "subtype must be one of"),
    ({"type": "MEMBER_OF", "subtype": "x", "source": "a", "target": "b"}, ("Person", "Party"), "has no subtypes"),
    ({"type": "HOLDS_ROLE", "source": "a", "target": "b"}, ("Person", "Institution"), "missing required property 'role'"),
    ({"type": "SHAREHOLDER", "source": "a", "target": "b", "properties": {"percent": "lots"}}, ("Person", "Company"), "expected a number"),
    ({"type": "SHAREHOLDER", "source": "a", "target": "b", "confidence": "rumour"}, ("Person", "Company"), "confidence must be"),
    ({"type": "SHAREHOLDER", "source": "a", "target": "b", "valid_from": "2020", "valid_to": "2019"}, ("Person", "Company"), "ends before it starts"),
    ({"type": "SHAREHOLDER", "source": "a", "target": "b", "end_reason": "unknown"}, ("Person", "Company"), "needs last_seen"),
    ({"type": "SHAREHOLDER", "source": "a", "target": "b", "end_reason": "inferred"}, ("Person", "Company"), "needs valid_to"),
])
def test_edge_problems_are_reported(registry, edge_kw, types, message):
    errors = registry.validate_edge(_edge(**edge_kw), *types)
    assert any(message in e for e in errors), errors


def test_edge_without_evidence_is_refused(registry):
    edge = Edge.from_dict({"type": "MEMBER_OF", "source": "a", "target": "b"})
    assert any("evidence" in e for e in registry.validate_edge(edge, "Person", "Party"))


def test_missing_nodes_are_reported(registry):
    errors = registry.validate_edge(_edge(type="MEMBER_OF", source="a", target="b"), None, None)
    assert any("source node 'a' does not exist" in e for e in errors)
    assert any("target node 'b' does not exist" in e for e in errors)
