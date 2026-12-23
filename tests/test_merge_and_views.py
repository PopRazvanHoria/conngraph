"""Merging nodes from several sources, type filters, and the Obsidian vote tally and colors."""

import json

import pytest

from conngraph import GraphStore, Node, ValidationError
from conngraph.export.obsidian import export_obsidian

EVIDENCE = [{"url": "https://example.org/demo", "doc_type": "fictional"}]


def test_sources_merge_instead_of_overwriting(registry):
    with GraphStore(":memory:", registry) as store:
        store.import_data({"nodes": [{"id": "person:x", "type": "Person", "label": "Ana Exemplu",
                                      "properties": {"birth_date": "1972-05-21"}}]})
        store.import_data({"nodes": [{"id": "person:x", "type": "Person", "label": "Exemplu Ana",
                                      "properties": {"county": "Demo", "birth_date": None}}]})
        node = store.get_node("person:x")
        assert node.label == "Ana Exemplu"          # first label kept
        assert node.aliases == ["Exemplu Ana"]       # the other spelling is an alias
        assert node.properties == {"birth_date": "1972-05-21", "county": "Demo"}


def test_duplicate_nodes_in_one_import_merge(registry):
    with GraphStore(":memory:", registry) as store:
        store.import_data({"nodes": [
            {"id": "person:x", "type": "Person", "label": "A", "properties": {"birth_year": 1970}},
            {"id": "person:x", "type": "Person", "label": "A", "properties": {"county": "Demo"}},
        ]})
        assert store.get_node("person:x").properties == {"birth_year": 1970, "county": "Demo"}


def test_node_cannot_change_type(registry):
    with GraphStore(":memory:", registry) as store:
        store.upsert_node(Node("x", "Person", "X"))
        with pytest.raises(ValidationError, match="already stored as Person"):
            store.upsert_node(Node("x", "Company", "X"))


@pytest.fixture
def vote_store(registry):
    data = {
        "nodes": [
            {"id": "bill:1", "type": "Bill", "label": "PL-x 1-2024 Test bill", "properties": {"number": "PL-x 1/2024"}},
            *[{"id": f"person:{i}", "type": "Person", "label": f"Deputat {i}"} for i in range(4)],
            {"id": "party:a", "type": "Party", "label": "Partidul A"},
        ],
        "edges": [
            *[{"id": f"v{i}", "type": "VOTED", "source": f"person:{i}", "target": "bill:1",
               "valid_from": "2024-03-05", "valid_to": "2024-03-05", "evidence": EVIDENCE,
               "properties": {"option": opt, "vote_id": "500", "group": grp, "subject": "Vot final"}}
              for i, (opt, grp) in enumerate([("for", "PSD"), ("for", "PSD"), ("against", "PNL"), ("abstain", "PNL")])],
            {"type": "MEMBER_OF", "source": "person:0", "target": "party:a", "valid_from": "2020", "evidence": EVIDENCE},
        ],
    }
    with GraphStore(":memory:", registry) as store:
        store.import_data(data)
        yield store


def test_exclude_types(vote_store):
    assert {e.type for e in vote_store.iter_edges(exclude_types=["VOTED"])} == {"MEMBER_OF"}
    assert {e.type for e in vote_store.iter_edges(layers=["legislative"], exclude_types=["VOTED"])} == set()


def test_obsidian_tallies_votes_on_the_bill(vote_store, tmp_path):
    export_obsidian(vote_store, tmp_path)
    bill = next((tmp_path / "Bill").glob("*.md")).read_text(encoding="utf-8")
    assert "## VOTED" in bill
    assert "| group | abstain | against | for | total |" in bill
    assert "| PSD |  |  | 2 | 2 |" in bill
    assert "| **total** | 1 | 1 | 2 | 4 |" in bill
    assert "[[Deputat" not in bill  # no line per voter on the bill
    deputy = (tmp_path / "Person" / "Deputat 0.md").read_text(encoding="utf-8")
    assert "**VOTED** → [[PL-x 1-2024 Test bill]] · 2024-03-05 · option: for" in deputy


def test_obsidian_colors_nodes_by_type(vote_store, tmp_path):
    settings = tmp_path / ".obsidian" / "graph.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"showTags": True}), encoding="utf-8")
    export_obsidian(vote_store, tmp_path)
    saved = json.loads(settings.read_text(encoding="utf-8"))
    assert saved["showTags"] is True  # the user's own settings are kept
    person = next(g for g in saved["colorGroups"] if g["query"] == "tag:#Person")
    assert person["color"]["rgb"] == int("3b6fd4", 16)


PHOTO = "https://www.cdep.ro/parlamentari/l2020/Deputat0.JPG"


@pytest.fixture
def photo_store(registry):
    with GraphStore(":memory:", registry) as store:
        store.import_data({"nodes": [{"id": "person:Q1", "type": "Person", "label": "Deputat Unu", "properties": {
            "photo_url": PHOTO, "photo_credit": "Camera Deputaților (cdep.ro)"}}]})
        yield store


def test_obsidian_shows_photo_from_source(photo_store, tmp_path):
    export_obsidian(photo_store, tmp_path)
    note = (tmp_path / "Person" / "Deputat Unu.md").read_text(encoding="utf-8")
    assert f"![Deputat Unu|180]({PHOTO})" in note
    assert "*Photo: Camera Deputaților (cdep.ro)*" in note
    assert "photo_url" not in note.split("---")[1]  # not repeated in the frontmatter


def test_obsidian_downloaded_photo_goes_into_vault(photo_store, tmp_path):
    from conngraph.sources.fetch import Fetcher
    cache = tmp_path / "cache"
    cache.mkdir()
    doc_id = Fetcher.document_id(PHOTO)
    (cache / f"{doc_id}.jpg").write_bytes(b"fake-jpeg")
    (cache / f"{doc_id}.meta.json").write_text(json.dumps(
        {"url": PHOTO, "sha256": "x", "retrieved_at": "2026-12-20T00:00:00+00:00"}), encoding="utf-8")
    vault = tmp_path / "vault"
    export_obsidian(photo_store, vault, photos="download", photo_cache=cache)
    note = (vault / "Person" / "Deputat Unu.md").read_text(encoding="utf-8")
    assert "![[person-Q1.jpg|180]]" in note
    assert (vault / "_photos" / "person-Q1.jpg").read_bytes() == b"fake-jpeg"


def test_obsidian_without_photos(photo_store, tmp_path):
    export_obsidian(photo_store, tmp_path, photos="none")
    assert "![" not in (tmp_path / "Person" / "Deputat Unu.md").read_text(encoding="utf-8")


def test_group_names_link_to_party_notes(registry, tmp_path):
    with GraphStore(":memory:", registry) as store:
        store.import_data({
            "nodes": [
                {"id": "party:psd", "type": "Party", "label": "Partidul Social Democrat",
                 "properties": {"abbreviation": "PSD", "logo_url": "https://www.cdep.ro/aleg/psd.jpg"}},
                {"id": "person:1", "type": "Person", "label": "Deputat Unu"},
                {"id": "bill:1", "type": "Bill", "label": "PL-x 1-2024 Test", "properties": {"number": "PL-x 1/2024"}},
            ],
            "edges": [
                {"type": "VOTED", "source": "person:1", "target": "bill:1", "valid_from": "2024-03-05",
                 "valid_to": "2024-03-05", "evidence": EVIDENCE,
                 "properties": {"option": "for", "vote_id": "7", "group": "PSD"}},
                {"type": "INITIATED", "source": "person:1", "target": "bill:1", "valid_from": "2024-01-10",
                 "valid_to": "2024-01-10", "evidence": EVIDENCE, "properties": {"group": "Minoritati"}},
            ],
        })
        export_obsidian(store, tmp_path)
    deputy = (tmp_path / "Person" / "Deputat Unu.md").read_text(encoding="utf-8")
    assert "group: [[Partidul Social Democrat|PSD]]" in deputy
    assert "group: Minoritati" in deputy                  # no party with that name: stays text
    bill = (tmp_path / "Bill" / "PL-x 1-2024 Test.md").read_text(encoding="utf-8")
    assert "| [[Partidul Social Democrat\\|PSD]] |" in bill  # pipe escaped inside the table
    party = (tmp_path / "Party" / "Partidul Social Democrat.md").read_text(encoding="utf-8")
    assert "![Partidul Social Democrat|180](https://www.cdep.ro/aleg/psd.jpg)" in party


def test_charts_are_written_and_embedded(registry, tmp_path):
    from conngraph.export import charts
    with GraphStore(":memory:", registry) as store:
        store.import_data({
            "nodes": [{"id": "party:a", "type": "Party", "label": "Partidul A"},
                      {"id": "bill:1", "type": "Bill", "label": "PL-x 1-2024", "properties": {"number": "PL-x 1/2024"}},
                      *[{"id": f"person:{i}", "type": "Person", "label": f"Deputat {i}"} for i in range(3)]],
            "edges": [
                *[{"type": "MEMBER_OF", "source": f"person:{i}", "target": "party:a", "valid_from": "2021-01",
                   "evidence": EVIDENCE} for i in range(3)],
                *[{"id": f"v{i}{k}", "type": "VOTED", "source": f"person:{i}", "target": "bill:1",
                   "valid_from": d, "valid_to": d, "evidence": EVIDENCE,
                   "properties": {"option": "for" if i else "against", "vote_id": k, "group": "PSD"}}
                  for i in range(3) for k, d in (("1", "2024-03-05"), ("2", "2024-04-02"))],
            ],
        })
        export_obsidian(store, tmp_path)
    folder = tmp_path / "_charts"
    assert (folder / "party-a-members.svg").exists()
    assert {p.name for p in folder.glob("bill-1-vote-*.svg")} == {"bill-1-vote-1.svg", "bill-1-vote-2.svg"}
    assert "![[party-a-members.svg]]" in (tmp_path / "Party" / "Partidul A.md").read_text(encoding="utf-8")
    assert "![[person-0-votes.svg]]" in (tmp_path / "Person" / "Deputat 0.md").read_text(encoding="utf-8")
    svg = (folder / "bill-1-vote-1.svg").read_text(encoding="utf-8")
    assert "<title>" in svg and "<desc>" in svg          # readable without seeing colors
    assert charts.BLUE in svg and charts.RED in svg
    with GraphStore(":memory:", registry) as store:
        export_obsidian(store, tmp_path / "plain", with_charts=False)
    assert not (tmp_path / "plain" / "_charts").exists()


def test_bars_round_only_the_data_end():
    from conngraph.export import charts
    svg = charts.stacked_bars([("A", {"for": 3, "against": 1})], charts.vote_segments(), "t", tip="for", percent=True)
    assert svg.count("<path") == 1   # the last segment: rounded end
    assert svg.count("<rect") >= 3   # frame, square first segment, legend swatches
    assert ">75%<" in svg
