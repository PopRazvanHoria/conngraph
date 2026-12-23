"""Committees, CVs and declarations of interests. All names are invented."""

from conngraph import GraphStore
from conngraph.sources import cdep
from conngraph.sources.cdep_background import (org_key, parse_bodies, parse_cv, parse_interests,
                                                 place_text_key, school_key)

from test_sources import FakeDoc, FakeFetcher, fixture


def test_bodies_with_roles_and_dates():
    bodies = parse_bodies(fixture("profile.html"))
    by_name = {b["name"]: b for b in bodies}
    budget = by_name["Comisia pentru buget, finanțe și bănci"]
    assert (budget["kind"], budget["id"], budget["role"], budget["from"]) == ("committee", "2", "Secretar", "2022-03")
    assert by_name["Comisia pentru tineret și sport"]["role"] is None
    friendship = by_name["Grupul parlamentar de prietenie cu Republica Exemplară"]
    assert friendship["kind"] == "friendship_group" and friendship["role"] == "Președinte"


def test_cv_education_and_birthplace():
    cv = parse_cv(fixture("cv.html"))
    assert cv["birthplace"] == "Satu Exemplar, județul Ilfovia"
    schools = [(e["from"], e["to"], school_key(e["school"])[1] if school_key(e["school"]) else None, e["level"])
               for e in cv["education"]]
    assert schools == [
        ("1995", "1999", "Universitatea din București", "bachelor"),
        ("2003", "2005", "Academia de Studii Economice din București", "master"),
        ("1990", None, "Colegiul Național Mihai Exemplu, Ploiești", "high_school"),
        (None, None, None, "high_school"),  # a high school with no town is not matched to anything
    ]  # the courses section is left out


def test_school_keys_meet():
    assert school_key("Universitatea din Bucuresti, Facultatea de Drept")[0] == \
        school_key("UNIVERSITATEA DIN BUCUREȘTI")[0]
    assert school_key("A.S.E. București")[0] == school_key("Academia de Studii Economice")[0]
    assert school_key("Studii universitare de master") is None
    high = school_key("Liceul “Vlaicu Vodă” (secția reală) din municipiul Curtea de Argeș")
    assert high[0] == "liceul-vlaicu-voda@curtea-de-arges" and high[2] == "high_school"


def test_declaration_of_interests():
    entries = parse_interests(fixture("interests.txt"))
    assert [(e["section"], e["name"], e["kind"], e["role"]) for e in entries] == [
        (1, "Exemplu Construct SRL", "company", "asociat"),
        (1, "ASOCIATIA PRIETENII PARCULUI", "organization", "membru"),
        (2, "Fundatia Exemplara", "organization", "Membru fondator"),
        (3, "Baroul Ilfovia", "organization", "avocat suspendat"),
    ]  # party posts (section 4) are not read; personal codes are never read
    assert entries[3]["org_kind"] == "professional"
    assert org_key("SC Exemplu Construct S.R.L.") == org_key("EXEMPLU CONSTRUCT SRL")


def test_place_text_key():
    assert place_text_key("Satu Exemplar, judeţul Ilfovia") == ("Satu Exemplar", "ilfovia")
    assert place_text_key("com. Popești, jud. Bihor") == ("Popești", "bihor")


class BackgroundFetcher(FakeFetcher):
    def get(self, url, data=None, suffix=".html"):
        if "pag=0" in url:
            self.requests.append(url)
            return FakeDoc(url, fixture("cv.html"))
        if "pag=6" in url:
            self.requests.append(url)
            return FakeDoc(url, fixture("interests_page.html"))
        if url.endswith(".pdf"):
            self.requests.append(url)
            doc = FakeDoc(url, "")
            doc.path = "interests.pdf"
            return doc
        return super().get(url, data, suffix)


def test_crawl_adds_background(registry, monkeypatch):
    from conngraph.sources import cdep_background
    monkeypatch.setattr(cdep_background, "pdf_text", lambda path: fixture("interests.txt"))
    data = cdep.crawl(BackgroundFetcher(), {"2:2020:10": "person:Q1"}, terms=["Codul fiscal"], since=2021,
                      log=lambda m: None)
    edges = {(e["type"], e["target"]) for e in data["edges"] if e["source"] == "person:Q1"}
    assert ("SITS_ON", "body:cdep-co-2-2020-2") in edges
    assert ("STUDIED_AT", "school:universitatea-din-bucuresti") in edges
    assert ("STUDIED_AT", "school:colegiul-national-mihai-exemplu@ploiesti") in edges
    assert ("SHAREHOLDER", "company:exemplu-construct") in edges
    assert ("INVOLVED_IN", "org:fundatia-exemplara") in edges
    person = next(n for n in data["nodes"] if n["id"] == "person:Q1")
    assert person["properties"]["birthplace_text"] == "Satu Exemplar, județul Ilfovia"
    assert "ana@example.org" not in str(data)  # contact details are not read
    graduation = next(e for e in data["edges"] if e["type"] == "STUDIED_AT" and "ploiesti" in e["target"])
    assert graduation["valid_to"] == "1990" and "valid_from" not in graduation
    declared = next(e for e in data["edges"] if e["type"] == "SHAREHOLDER")
    assert declared["last_seen"] == "2025-01-16" and declared.get("end_reason") is None
    with GraphStore(":memory:", registry) as store:
        store.import_data(data)  # passes the schema
