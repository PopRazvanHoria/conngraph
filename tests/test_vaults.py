"""One vault per topic: --only-connected, --no-dossiers and --around, on invented people."""

from conngraph import GraphStore
from conngraph.export.obsidian import export_obsidian

EV = [{"url": "https://example.org/a", "doc_type": "press"}]
DATA = {
    "nodes": [
        {"id": "person:subject", "type": "Person", "label": "Ana Subiect", "properties": {"dossier": "ana"}},
        {"id": "person:mp", "type": "Person", "label": "Ion Deputat"},
        {"id": "person:other", "type": "Person", "label": "Dan Alt"},
        {"id": "party:x", "type": "Party", "label": "Partidul X"},
        {"id": "case:1", "type": "Case", "label": "Dosarul 1", "properties": {"status": "on_trial"}},
    ],
    "edges": [
        {"type": "MEMBER_OF", "source": "person:mp", "target": "party:x", "evidence": EV},
        {"type": "MEMBER_OF", "source": "person:subject", "target": "party:x", "evidence": EV},
        {"type": "DEFENDANT_IN", "source": "person:subject", "target": "case:1", "evidence": EV},
        {"type": "DEFENDANT_IN", "source": "person:other", "target": "case:1", "evidence": EV},
    ],
}


def _notes(path):
    return {p.stem for p in path.rglob("*.md")}


def test_topic_vault_leaves_out_dossier_people(registry, tmp_path):
    with GraphStore(":memory:", registry) as store:
        store.import_data(DATA)
        export_obsidian(store, tmp_path, layers=["political"], only_connected=True, no_dossiers=True)
    assert _notes(tmp_path) == {"Ion Deputat", "Partidul X"}


def test_person_vault_goes_through_cases_not_parties(registry, tmp_path):
    with GraphStore(":memory:", registry) as store:
        store.import_data(DATA)
        export_obsidian(store, tmp_path, only_connected=True, around="person:subject")
    # The co-defendant comes in through the case; the party's other members do not.
    assert _notes(tmp_path) == {"Ana Subiect", "Partidul X", "Dosarul 1", "Dan Alt"}
