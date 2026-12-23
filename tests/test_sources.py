"""Source parsers and crawl, offline. Fixtures mimic the real page structure with invented names."""

import collections
from pathlib import Path

import pytest

from conngraph import GraphStore
from conngraph.sources import cdep, opensanctions
from conngraph.sources.common import day_month_year, display_name, dotted_date, month_year, slug

FIXTURES = Path(__file__).parent / "fixtures" / "cdep"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


# ---- helpers -------------------------------------------------------------------

def test_romanian_dates():
    assert month_year("noi. 2021") == "2021-11"
    assert month_year("sep. 2024") == "2024-09"
    assert month_year("nonsense") is None
    assert day_month_year("21 decembrie 2020") == "2020-12-21"
    assert day_month_year("n. 3 mai 1972") == "1972-05-03"
    assert dotted_date("795/18.12.2023") == "2023-12-18"


def test_names():
    assert display_name("Antonel TĂNASE") == "Antonel Tănase"
    assert display_name("Ion POPESCU-TĂRICEANU") == "Ion Popescu-Tăriceanu"
    assert display_name("Simonis Alfred - Robert") == "Simonis Alfred-Robert"
    assert display_name("IVAN Dan") == "Dan Ivan"                    # surname first, in capitals
    assert display_name("POPA ION") == "Popa Ion"                    # all capitals: order unknown, kept
    assert slug("Partidul Naţional Liberal") == "partidul-national-liberal"


# ---- cdep.ro parsers -------------------------------------------------------------

def test_parse_search():
    rows = cdep.parse_search(fixture("search.html"))
    assert [r["idp"] for r in rows] == [9001, 9002, 9003]
    first = rows[0]
    assert first["number"] == "PL-x 795/2023"
    assert first["registered"] == "2023-12-18"
    assert first["law"] == "Legea 74/2024" and first["law_date"] == "2024-04-02"
    assert "Codul fiscal" in first["title"] and "ş" not in first["title"]  # diacritics normalized
    assert rows[1]["law"] is None


def test_parse_bill_by_parliament():
    bill = cdep.parse_bill(fixture("bill_parliament.html"))
    assert bill["initiative_type"] == "parliament"
    assert bill["registered"] == "2023-12-18"
    assert bill["law"] == "Legea 74/2024"
    assert bill["character"] == "ordinar" and bill["urgent"] is False
    assert bill["vote_ids"] == [500, 501]
    groups = [(i["cam"], i["idm"], i["group"]) for i in bill["initiators"]]
    assert groups == [("2", "10", "PSD"), ("2", "11", "PNL"), ("2", "12", "PNL"), ("1", "5", "PSD")]
    assert "donatorii de sânge" in bill["summary"]


def test_parse_bill_by_government():
    bill = cdep.parse_bill(fixture("bill_government.html"))
    assert bill["initiative_type"] == "government"
    assert bill["initiators"] == []
    assert bill["urgent"] is True and bill["law"] is None


def test_parse_vote():
    vote = cdep.parse_vote(fixture("vote.html"))
    assert vote["date"] == "2024-03-05"
    assert vote["subject"] == "Vot final"
    assert vote["bill_idp"] == 9001
    assert [v["option"] for v in vote["votes"]] == ["for", "against", "abstain", "not_voting"]
    assert vote["votes"][3]["group"] == "Neafil."


def test_parse_profile():
    profile = cdep.parse_profile(fixture("profile.html"))
    assert profile["name"] == "Ana-Maria EXEMPLU"
    assert profile["birth_date"] == "1972-05-21"
    assert profile["mandate_start"] == "2020-12-21"
    assert profile["photo_url"] == "https://www.cdep.ro/parlamentari/l2020/ExempluAna.JPG"
    assert [(p["cdep_id"], p["from"], p["to"]) for p in profile["parties"]] == [
        (27, None, "2021-11"), (1001, "2021-11", "2024-09"), (79, "2024-09", None)]
    assert [p["logo_url"] for p in profile["parties"]] == [
        "https://www.cdep.ro/x.jpg", None, "https://www.cdep.ro/y.png"]


# ---- crawl -------------------------------------------------------------------------

class FakeDoc:
    def __init__(self, url, html):
        self.url, self._html = url, html
        self.id, self.retrieved_at = "doc-" + str(abs(hash(url)) % 10**8), "2026-12-20T00:00:00+00:00"

    def text(self):
        return self._html


class FakeFetcher:
    """Serves fixtures instead of the network."""

    def __init__(self):
        self.requests = []

    def get(self, url, data=None, suffix=".html"):
        self.requests.append(url)
        if "upl_pck2015.lista" in url:
            return FakeDoc(url, fixture("search.html"))
        if "idp=9001" in url:
            return FakeDoc(url, fixture("bill_parliament.html"))
        if "idp=9002" in url:
            return FakeDoc(url, fixture("bill_government.html"))
        if "evot2015.Nominal" in url:
            return FakeDoc(url, fixture("vote.html"))
        if "structura2015.mp" in url and "idm=10&" in url and "cam=2" in url:
            return FakeDoc(url, fixture("profile.html"))
        return FakeDoc(url, "<html><body>no profile data</body></html>")


@pytest.fixture
def crawled():
    known = {"2:2020:10": "person:Q1"}
    return cdep.crawl(FakeFetcher(), known, terms=["Codul fiscal"], since=2021, log=lambda m: None)


def _edges(data, edge_type):
    return [e for e in data["edges"] if e["type"] == edge_type]


def test_crawl_bills_and_initiators(crawled):
    nodes = {n["id"]: n for n in crawled["nodes"]}
    assert "bill:cdep-9003" not in nodes  # registered 2003, before --since
    bill = nodes["bill:cdep-9001"]["properties"]
    assert bill["law"] == "Legea 74/2024" and bill["initiative_type"] == "parliament"
    assert nodes["bill:cdep-9002"]["properties"]["initiative_type"] == "government"
    assert {nodes[b]["properties"]["tax_direction_method"] for b in ("bill:cdep-9001", "bill:cdep-9002")} == {"keywords"}
    initiated = {(e["source"], e["target"]) for e in _edges(crawled, "INITIATED")}
    assert ("inst:guvernul-romaniei", "bill:cdep-9002") in initiated
    assert ("person:Q1", "bill:cdep-9001") in initiated           # matched through OpenSanctions
    assert ("person:cdep-1-2020-5", "bill:cdep-9001") in initiated  # senator, not matched


def test_crawl_votes(crawled):
    votes = _edges(crawled, "VOTED")
    assert len(votes) == 8  # 2 recorded votes x 4 deputies
    assert len({e["id"] for e in votes}) == 8
    options = collections.Counter(e["properties"]["option"] for e in votes)
    assert options == {"for": 2, "against": 2, "abstain": 2, "not_voting": 2}
    assert all(e["valid_from"] == e["valid_to"] == "2024-03-05" for e in votes)


def test_crawl_party_membership_is_dated(crawled):
    members = {e["target"]: e for e in _edges(crawled, "MEMBER_OF") if e["source"] == "person:Q1"}
    assert set(members) == {"party:cdep-27", "party:cdep-79"}  # "no party" is not a party
    first, last = members["party:cdep-27"], members["party:cdep-79"]
    assert first["valid_from"] == "2020-12-21" and first["valid_to"] == "2021-11"
    assert "mandate start" in first["evidence"][0]["note"]
    assert last["valid_from"] == "2024-09"
    assert last["end_reason"] == "unknown" and last["last_seen"] == "2024-12-20"


def test_crawl_output_passes_validation(registry, crawled):
    with GraphStore(":memory:", registry) as store:
        nodes, edges = store.import_data(crawled)
        assert edges == len(crawled["edges"])
        q1 = store.get_node("person:Q1")
        assert q1.label == "Ana-Maria Exemplu"
        assert q1.properties["birth_date"] == "1972-05-21"
        assert q1.properties["photo_url"].endswith("/ExempluAna.JPG")
        assert q1.properties["photo_credit"] == "Camera Deputaților (cdep.ro)"
        member_2022 = [e.target for e in store.iter_edges(types=["MEMBER_OF"], at="2022-06")
                       if e.source == "person:Q1"]
        assert member_2022 == []  # independent between Nov 2021 and Sep 2024


# ---- OpenSanctions ----------------------------------------------------------------

FTM = [
    {"id": "Q1", "schema": "Person", "caption": "Ana-Maria EXEMPLU", "properties": {
        "name": ["Ana-Maria EXEMPLU"], "birthDate": ["1972-05-21"],
        "sourceUrl": ["https://www.cdep.ro/ords/pls/parlam/structura2015.mp?idm=10&cam=2&leg=2020&idl=2",
                      "https://www.cdep.ro/ords/pls/parlam/structura2015.mp?idm=44&cam=2&leg=2024&idl=2"]}},
    {"id": "abc123", "schema": "Person", "caption": "Bogdan MODEL", "properties": {
        "name": ["Bogdan MODEL"], "birthDate": ["1980"], "sourceUrl": []}},
    {"id": "Q17556530", "schema": "Position", "properties": {"name": ["Member of the Chamber of Deputies"]}},
    {"id": "occ1", "schema": "Occupancy", "properties": {
        "holder": ["Q1"], "post": ["Q17556530"], "startDate": ["2020-12-21"], "endDate": ["2024-12-20"], "status": ["ended"]}},
    {"id": "occ2", "schema": "Occupancy", "properties": {
        "holder": ["Q1"], "post": ["Q17556530"], "startDate": ["2024-12-21"], "status": ["current"]}},
    {"id": "occ3", "schema": "Occupancy", "properties": {
        "holder": ["abc123"], "post": ["Q17556530"], "startDate": ["2016-12-21"], "status": ["ended"]}},
]


def test_opensanctions_links_one_person_across_legislatures():
    mapping = opensanctions.cdep_map(FTM)
    assert mapping == {"2:2020:10": "person:Q1", "2:2024:44": "person:Q1"}


def test_opensanctions_import(registry):
    data = opensanctions.to_import(FTM)
    people = {n["id"]: n for n in data["nodes"] if n["type"] == "Person"}
    assert people["person:Q1"]["label"] == "Ana-Maria Exemplu"
    assert people["person:Q1"]["properties"]["wikidata_id"] == "Q1"
    assert people["person:os-abc123"]["properties"] == {
        "is_public_figure": True, "opensanctions_id": "abc123", "birth_year": 1980}
    roles = {e["properties"]["role"] for e in data["edges"]}
    assert roles == {"deputat"}
    with GraphStore(":memory:", registry) as store:
        store.import_data(data)
        assert [e.source for e in store.iter_edges(types=["HOLDS_ROLE"], at="2026-01-01")] == ["person:Q1"]
        ended = next(e for e in store.iter_edges(types=["HOLDS_ROLE"]) if e.source == "person:os-abc123")
        assert ended.end_reason == "unknown"


def test_name_index_skips_ambiguous_names():
    entities = [
        {"id": "Q1", "schema": "Person", "properties": {"name": ["IVAN Dan"]}},
        {"id": "Q2", "schema": "Person", "properties": {"name": ["POPA Ana"]}},
        {"id": "Q3", "schema": "Person", "properties": {"name": ["Ana POPA"]}},
    ]
    index = opensanctions.name_index(entities)
    assert index == {opensanctions.name_key("Dan Ivan"): "person:Q1"}


def test_crawl_matches_senators_by_name(registry):
    senators = {opensanctions.name_key("Dan Fictiv"): "person:Q9"}
    data = cdep.crawl(FakeFetcher(), {"2:2020:10": "person:Q1"}, senators,
                      terms=["Codul fiscal"], since=2021, log=lambda m: None)
    initiated = {e["source"] for e in _edges(data, "INITIATED")}
    assert "person:Q9" in initiated and "person:cdep-1-2020-5" not in initiated
    # matched people get their terms from OpenSanctions, so no extra HOLDS_ROLE from cdep.ro
    assert not any(e["source"] == "person:Q9" for e in _edges(data, "HOLDS_ROLE"))


def test_not_parties_are_skipped():
    assert not cdep.is_party({"cdep_id": 1000, "name": "Indep."})
    assert not cdep.is_party({"cdep_id": 1001, "name": "Fără adeziune"})
    assert not cdep.is_party({"cdep_id": 84, "name": "Grupul parlamentar Uniți pentru România"})
    assert cdep.is_party({"cdep_id": 27, "name": "Partidul Național Liberal"})


def test_opensanctions_senate_dataset(registry):
    senate = [
        {"id": "Q9", "schema": "Person", "properties": {"name": ["FICTIV Dan"], "birthDate": ["1978-09-05"]}},
        {"id": "Q16", "schema": "Position", "properties": {"name": ["Member of the Senate of Romania"]}},
        {"id": "o9", "schema": "Occupancy", "properties": {
            "holder": ["Q9"], "post": ["Q16"], "startDate": ["2020-12-21"], "status": ["current"]}},
    ]
    data = opensanctions.to_import(senate, "ro_senate")
    edge = data["edges"][0]
    assert edge["target"] == "inst:senatul-romaniei" and edge["properties"]["role"] == "senator"
    assert next(n for n in data["nodes"] if n["id"] == "person:Q9")["label"] == "Dan Fictiv"


def _vote(person, group, day="2024-03-05"):
    return {"type": "VOTED", "source": person, "target": "bill:1", "valid_from": day, "valid_to": day,
            "properties": {"group": group, "option": "for", "vote_id": "1"}, "evidence": []}


def _member(person, party, start="2020-12", end=None):
    edge = {"type": "MEMBER_OF", "source": person, "target": party, "valid_from": start, "evidence": []}
    if end:
        edge["valid_to"] = end
    return edge


def test_group_labels_map_to_parties_only_when_clear():
    names = {"party:psd": "Partidul Social Democrat", "party:pot": "Partidul Oamenilor Tineri",
             "party:a": "Uniunea Elenă din România", "party:b": "Uniunea Polonezilor din România"}
    edges = [_member("p1", "party:psd"), _member("p2", "party:psd"), _member("p3", "party:pot"),
             _member("p4", "party:a"), _member("p5", "party:b"),
             _member("p6", "party:psd", start="2019", end="2020-01")]  # left before the vote
    edges += [_vote("p1", "PSD"), _vote("p2", "PSD"), _vote("p6", "PSD")]
    edges += [_vote("p3", "UPR")]                                      # group, not the party's name
    edges += [_vote("p4", "Minoritati"), _vote("p5", "Minoritati")]   # several parties
    result = cdep.infer_group_parties(edges, names, min_count=1)
    assert result == {"PSD": "party:psd"}


def test_crawl_gives_parties_their_logo(crawled):
    party = next(n for n in crawled["nodes"] if n["id"] == "party:cdep-79")
    assert party["properties"]["logo_url"] == "https://www.cdep.ro/y.png"
    assert party["properties"]["logo_credit"] == "Camera Deputaților (cdep.ro)"
