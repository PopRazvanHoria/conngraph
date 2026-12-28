import copy

import pytest

from conngraph import Edge, GraphStore, ValidationError


def _types(edges):
    return sorted((e.type, e.source, e.target) for e in edges)


def test_sample_imports(store, sample_data):
    stats = store.stats()
    assert sum(stats["nodes"].values()) == len(sample_data["nodes"])
    assert sum(stats["edges"].values()) == len(sample_data["edges"])
    assert stats["from"] == "1996-01-01"


def test_reimport_is_idempotent(store, sample_data):
    store.import_data(sample_data)
    assert sum(store.stats()["edges"].values()) == len(sample_data["edges"])


def test_undirected_edges_are_stored_sorted(store):
    family = list(store.iter_edges(types=["FAMILY"]))
    assert all(e.source < e.target for e in family)


def test_weight_comes_from_registry_property(store):
    weights = {e.source: e.weight for e in store.iter_edges(types=["SHAREHOLDER"])}
    assert weights["person:bogdan-exemplu"] == 60
    assert all(e.weight == 1.0 for e in store.iter_edges(types=["MEMBER_OF"]))


def test_snapshot_follows_party_switch(store):
    def party(day):
        return [e.target for e in store.iter_edges(types=["MEMBER_OF"], at=day) if e.source == "person:ana-exemplu"]
    assert party("2015") == ["party:albastru"]
    assert party("2017") == ["party:verde"]
    # 2016 as a whole year: both memberships overlap it
    assert sorted(e.target for e in store.iter_edges(types=["MEMBER_OF"], window=("2016", "2016"))
                  if e.source == "person:ana-exemplu") == ["party:albastru", "party:verde"]


def test_broken_tie_disappears(store):
    owners_2015 = {e.source for e in store.iter_edges(types=["SHAREHOLDER"], at="2015-06-01")
                   if e.target == "company:firma-demo"}
    owners_2021 = {e.source for e in store.iter_edges(types=["SHAREHOLDER"], at="2021-06-01")
                   if e.target == "company:firma-demo"}
    assert owners_2015 == {"person:ana-exemplu", "person:bogdan-exemplu"}
    assert owners_2021 == {"person:bogdan-exemplu"}


def test_unknown_end_uses_last_seen(store):
    def dana_owns(day):
        return any(e.source == "person:dana-model" for e in store.iter_edges(types=["SHAREHOLDER"], at=day))
    assert dana_owns("2019-12-31")
    assert not dana_owns("2020-01-01")


def test_undated_ties_are_always_active(store):
    assert any(e.subtype == "sibling" for e in store.iter_edges(types=["FAMILY"], at="1900"))


def test_layer_filter(store):
    assert {e.type for e in store.iter_edges(layers=["money"])} == {"AWARDED_BY", "AWARDED_TO"}
    assert "MEMBER_OF" not in {e.type for e in store.iter_edges(clustering_only=True)}
    with pytest.raises(ValidationError):
        list(store.iter_edges(layers=["astrology"]))


def test_bad_import_writes_nothing_and_reports_everything(registry, sample_data):
    data = copy.deepcopy(sample_data)
    data["edges"][0]["target"] = "party:missing"
    data["edges"][1]["evidence"] = []
    data["nodes"][0]["properties"]["colour"] = "blue"
    with GraphStore(":memory:", registry) as fresh:
        with pytest.raises(ValidationError) as info:
            fresh.import_data(data)
        assert len(info.value.errors) == 3
        assert fresh.stats()["nodes"] == {}


def test_upsert_edge_refuses_invalid(store):
    with pytest.raises(ValidationError):
        store.upsert_edge(Edge(type="MEMBER_OF", source="person:ana-exemplu", target="company:firma-demo"))


def test_edge_round_trip(store):
    edge = next(e for e in store.iter_edges(types=["ADMINISTRATOR"]))
    assert edge.end_reason == "inferred"
    assert edge.confidence == "reported"
    assert edge.from_precision == "year" and edge.valid_to == "2022-12-31"
    assert edge.evidence[0].url.startswith("https://example.org/")


def test_empty_value_removes_a_property():
    from conngraph.store import Node
    old = Node("person:x", "Person", "X", {"summary": "old", "birth_year": 1970}, [])
    new = Node("person:x", "Person", "X", {"summary": "", "dossier_summary": "new"}, [])
    merged = GraphStore.merge_nodes(old, new)
    assert merged.properties == {"birth_year": 1970, "dossier_summary": "new"}
