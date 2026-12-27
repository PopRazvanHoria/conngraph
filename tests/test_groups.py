"""Wikidata conversion and group finding. All people and places are invented."""

import json
from datetime import date

from conngraph import GraphStore
from conngraph.analysis.groups import analyse, build_ties, cross_party_ties
from conngraph.export.groups_notes import write_groups
from conngraph.sources import wikidata

E = "http://www.wikidata.org/entity/"


class Doc:
    def __init__(self, rows):
        self._text = json.dumps({"results": {"bindings": rows}})

    def text(self):
        return self._text


def uri(q):
    return {"value": E + q}


def lit(v):
    return {"value": v}


class FakeWikidata:
    """Answers the three kinds of query wikidata.py sends."""

    asked: list = []

    def get(self, url, data=None, suffix=".html"):
        q = data["query"]
        if "BIND(\"P19\"" in q:
            wanted = {part.split(":")[1] for part in q.split("VALUES ?person {")[1].split("}")[0].split()}
            self.asked.append(wanted)
            return Doc([r for r in [
                {"person": uri("Q8"), "prop": lit("P19"), "value": uri("Q100"), "valueLabel": lit("Satu Mic")},
                {"person": uri("Q1"), "prop": lit("P19"), "value": uri("Q100"), "valueLabel": lit("Satu Mic")},
                {"person": uri("Q2"), "prop": lit("P19"), "value": uri("Q100"), "valueLabel": lit("Satu Mic")},
                {"person": uri("Q1"), "prop": lit("P69"), "value": uri("Q300"),
                 "valueLabel": lit("Universitatea din București"), "start": lit("1990-01-01T00:00:00Z"),
                 "end": lit("1994-01-01T00:00:00Z")},
                {"person": uri("Q1"), "prop": lit("P26"), "value": uri("Q2"), "valueLabel": lit("Doi")},
                {"person": uri("Q2"), "prop": lit("P26"), "value": uri("Q1"), "valueLabel": lit("Unu")},
                {"person": uri("Q1"), "prop": lit("P40"), "value": uri("Q9"), "valueLabel": lit("Copil Mic")},
                {"person": uri("Q1"), "prop": lit("P40"), "value": uri("Q8"), "valueLabel": lit("Fiu Mare")},
            ] if r["person"]["value"].rsplit("/", 1)[1] in wanted])
        if "?office" in q:
            rows = [
                {"item": uri("Q100"), "itemLabel": lit("Satu Mic"), "class": uri("Q532"), "siruta": lit("1"),
                 "parent": uri("Q200"), "country": uri("Q218")},
                {"item": uri("Q200"), "itemLabel": lit("Comuna Mare"), "class": uri("Q659103"), "siruta": lit("2"),
                 "parent": uri("Q400"), "country": uri("Q218")},
                {"item": uri("Q400"), "itemLabel": lit("Județul Exemplu"), "class": uri("Q1776764"),
                 "country": uri("Q218")},
                {"item": uri("Q300"), "itemLabel": lit("Universitatea din București"), "class": uri("Q3918")},
                {"item": uri("Q9"), "itemLabel": lit("Copil Mic"), "born": lit("2015-01-01T00:00:00Z")},
                {"item": uri("Q8"), "itemLabel": lit("Fiu Mare"), "born": lit("1990-01-01T00:00:00Z"),
                 "office": lit("true")},
            ]
            wanted = {part.split(":")[1] for part in q.split("VALUES ?item {")[1].split("}")[0].split()}
            return Doc([r for r in rows if r["item"]["value"].rsplit("/", 1)[1] in wanted])
        return Doc([])


def test_wikidata_import(registry):
    people = [{"id": "person:Q1", "wikidata_id": "Q1"}, {"id": "person:Q2", "wikidata_id": "Q2"}]
    fake = FakeWikidata()
    data = wikidata.to_import(fake, people, today=date(2026, 12, 21), log=lambda m: None)
    edges = {(e["type"], e.get("subtype"), e["source"], e["target"]) for e in data["edges"]}
    # The adult relative is looked up in the same run (one level), the minor never.
    assert ("BORN_IN", None, "person:Q8", "place:Q100") in edges
    assert {"Q8"} in fake.asked and not any("Q9" in w for w in fake.asked)
    assert ("BORN_IN", None, "person:Q1", "place:Q100") in edges
    assert ("LOCATED_IN", None, "place:Q100", "place:Q200") in edges
    assert ("LOCATED_IN", None, "place:Q200", "place:Q400") in edges
    assert ("STUDIED_AT", None, "person:Q1", "school:universitatea-din-bucuresti") in edges
    assert ("FAMILY", "spouse", "person:Q1", "person:Q2") in edges
    assert sum(1 for e in edges if e[1] == "spouse") == 1      # listed on both sides, kept once
    assert ("FAMILY", "parent", "person:Q1", "person:Q8") in edges
    assert not any("Q9" in e[3] for e in edges)                # a minor is left out
    village = next(n for n in data["nodes"] if n["id"] == "place:Q100")
    assert village["properties"] == {"kind": "village", "wikidata_id": "Q100", "siruta": "1",
                                     "county": "Județul Exemplu"}
    with GraphStore(":memory:", registry) as store:
        store.import_data({"nodes": [{"id": "person:Q1", "type": "Person", "label": "Unu"},
                                     {"id": "person:Q2", "type": "Person", "label": "Doi"}], "edges": []})
        store.import_data(data)


def _ev():
    return [{"url": "https://example.org", "doc_type": "test"}]


def _world(store):
    people = ["a", "b", "c", "d", "e", "f"]
    nodes = [{"id": f"person:{p}", "type": "Person", "label": f"Persoana {p.upper()}"} for p in people]
    nodes += [
        {"id": "party:x", "type": "Party", "label": "Partidul X", "properties": {"abbreviation": "PX"}},
        {"id": "party:y", "type": "Party", "label": "Partidul Y", "properties": {"abbreviation": "PY"}},
        {"id": "place:v1", "type": "Place", "label": "Satu Mic", "properties": {"kind": "village"}},
        {"id": "place:v2", "type": "Place", "label": "Satu Mare", "properties": {"kind": "village"}},
        {"id": "place:c", "type": "Place", "label": "Comuna", "properties": {"kind": "commune"}},
        {"id": "school:l", "type": "School", "label": "Liceul Unu, Oraș", "properties": {"kind": "high_school"}},
        {"id": "org:club", "type": "Organization", "label": "Clubul Exemplu", "properties": {"kind": "association"}},
    ]
    edges = [
        {"type": "MEMBER_OF", "source": "person:a", "target": "party:x", "valid_from": "2020"},
        {"type": "MEMBER_OF", "source": "person:b", "target": "party:y", "valid_from": "2020"},
        {"type": "MEMBER_OF", "source": "person:c", "target": "party:x", "valid_from": "2020"},
        {"type": "MEMBER_OF", "source": "person:d", "target": "party:y", "valid_from": "2020"},
        {"type": "LOCATED_IN", "source": "place:v1", "target": "place:c"},
        {"type": "LOCATED_IN", "source": "place:v2", "target": "place:c"},
        {"type": "BORN_IN", "source": "person:a", "target": "place:v1"},
        {"type": "BORN_IN", "source": "person:b", "target": "place:v1"},
        {"type": "BORN_IN", "source": "person:c", "target": "place:v2"},
        {"type": "STUDIED_AT", "source": "person:a", "target": "school:l", "valid_to": "1990"},
        {"type": "STUDIED_AT", "source": "person:b", "target": "school:l", "valid_to": "1992"},
        {"type": "STUDIED_AT", "source": "person:d", "target": "school:l", "valid_to": "2005"},  # other years
        {"type": "INVOLVED_IN", "source": "person:e", "target": "org:club", "properties": {"role": "member"}},
        {"type": "INVOLVED_IN", "source": "person:f", "target": "org:club", "properties": {"role": "member"}},
        {"type": "FAMILY", "subtype": "sibling", "source": "person:d", "target": "person:e"},
    ]
    for e in edges:
        e["evidence"] = _ev()
    store.import_data({"nodes": nodes, "edges": edges})


def test_ties_from_shared_things(registry):
    with GraphStore(":memory:", registry) as store:
        _world(store)
        ties = build_ties(store, "personal")
    ab = ties[("person:a", "person:b")]
    assert "born in: Satu Mic" in ab.reasons and "schoolmates: Liceul Unu, Oraș" in ab.reasons
    assert ties[("person:a", "person:c")].reasons == ["same commune: Comuna"]   # different villages, one commune
    assert ("person:a", "person:d") not in ties                                 # same school, 15 years apart
    assert ties[("person:d", "person:e")].reasons == ["family (sibling)"]


def test_groups_and_cross_party_ties(registry, tmp_path):
    with GraphStore(":memory:", registry) as store:
        _world(store)
        groups, ties, parties = analyse(store, "personal", min_size=2)
        count, path = write_groups(store, tmp_path, "personal", min_size=2)
    members = [set(g.members) for g in groups]
    assert {"person:a", "person:b", "person:c"} in members
    village = next(g for g in groups if "person:a" in g.members)
    assert village.cross_party > 0 and village.stability == 1.0
    a, b, tie = cross_party_ties(ties, parties)[0]
    assert {a, b} == {"person:a", "person:b"}
    overview = path.read_text(encoding="utf-8")
    assert "## Strongest ties across party lines" in overview and "[[Personal group 1]]" in overview
    assert (tmp_path / "Group" / "Personal group 1.md").exists()
