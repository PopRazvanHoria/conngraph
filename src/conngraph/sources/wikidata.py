"""Birthplaces, schools and family ties from Wikidata (CC0), for people already in the graph.

`conngraph fetch wikidata` reads the people in the database who carry a Wikidata id, asks the
Wikidata query service about them in batches, and writes:

  - BORN_IN to a Place, and LOCATED_IN up the chain village -> commune -> county
    (Romanian places carry their SIRUTA code, so the same village is one node);
  - STUDIED_AT to a School, with start and end years when Wikidata has them;
  - FAMILY ties (spouse, parent, sibling, relative) to people who have a Wikidata item of
    their own. People born less than 18 years ago are left out.

It also turns the birthplace written in a cdep.ro CV ("Slobozia, județul Ialomița") into a
Place, for people Wikidata has no birthplace for: the locality is looked up among all Romanian
localities by name and county, and kept only when that gives exactly one place.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from datetime import date
from typing import Any, Callable, Iterable

from .cdep_background import place_text_key, school_key
from .common import CHAMBER_ID, GOVERNMENT_ID, SENATE_ID, slug
from .fetch import Fetcher

SPARQL = "https://query.wikidata.org/sparql"
WIKIDATA = "https://www.wikidata.org/wiki/"
ROMANIA = "Q218"

PLACE_KINDS = {
    "Q532": "village", "Q15921247": "village", "Q659103": "commune", "Q16858213": "town",
    "Q640364": "city", "Q1776764": "county", "Q6256": "country", "Q3624078": "country",
}
KIND_RANK = ["county", "city", "town", "commune", "village"]  # when an item has several classes

FAMILY = {"P26": "spouse", "P22": "parent", "P25": "parent", "P40": "child", "P3373": "sibling", "P1038": "relative"}
HIGH_SCHOOL_CLASSES = {"Q9826", "Q159334", "Q2418495", "Q1244442", "Q2085411"}  # high school, secondary school, ...


def _query(fetcher: Fetcher, sparql: str) -> list[dict[str, Any]]:
    doc = fetcher.get(SPARQL, data={"query": sparql, "format": "json"}, suffix=".json")
    try:
        return json.loads(doc.text())["results"]["bindings"]
    except (ValueError, KeyError) as exc:
        # The service cuts off answers to queries that run too long; do not keep the broken copy.
        Path(doc.path).unlink(missing_ok=True)
        raise ValueError(f"Wikidata sent an incomplete answer (query too heavy?): {exc}") from exc


def _q(binding: dict, key: str) -> str | None:
    value = binding.get(key, {}).get("value")
    if value and value.startswith("http://www.wikidata.org/entity/"):
        return value.rsplit("/", 1)[1]
    if value and value.startswith(("http://", "https://")):
        return None  # "unknown value" placeholders are not items
    return value


def _batches(items: list[str], size: int) -> Iterable[list[str]]:
    for i in range(0, len(items), size):
        yield items[i:i + size]


def _year(value: str | None) -> str | None:
    return value[:4] if value and value[:4].isdigit() and not value.startswith("-") else None


def person_facts(fetcher: Fetcher, qids: list[str]) -> list[dict[str, Any]]:
    """Rows of (person, prop, value, label, start, end) for birthplace, schools and family."""
    rows = []
    for batch in _batches(sorted(set(qids)), 80):
        values = " ".join(f"wd:{q}" for q in batch)
        family = " UNION ".join(f'{{ ?person wdt:{p} ?value BIND("{p}" AS ?prop) }}' for p in FAMILY)
        sparql = f"""SELECT ?person ?prop ?value ?valueLabel ?start ?end WHERE {{
  VALUES ?person {{ {values} }}
  {{ ?person wdt:P19 ?value BIND("P19" AS ?prop) }}
  UNION {{ ?person p:P69 ?st . ?st ps:P69 ?value . OPTIONAL {{ ?st pq:P580 ?start }} OPTIONAL {{ ?st pq:P582 ?end }}
          BIND("P69" AS ?prop) }}
  UNION {family}
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "ro,en". }}
}}"""
        for b in _query(fetcher, sparql):
            rows.append({"person": _q(b, "person"), "prop": b["prop"]["value"], "value": _q(b, "value"),
                         "label": b.get("valueLabel", {}).get("value"), "start": _year(b.get("start", {}).get("value")),
                         "end": _year(b.get("end", {}).get("value"))})
    return rows


def positions(fetcher: Fetcher, qids: list[str]) -> list[dict[str, Any]]:
    """Rows of (person, position, label, start, end) for the offices people held (P39)."""
    rows = []
    for batch in _batches(sorted(set(qids)), 80):
        values = " ".join(f"wd:{q}" for q in batch)
        sparql = f"""SELECT ?person ?value ?valueLabel ?valueEnLabel ?start ?end WHERE {{
  VALUES ?person {{ {values} }}
  ?person p:P39 ?st . ?st ps:P39 ?value .
  OPTIONAL {{ ?st pq:P580 ?start }} OPTIONAL {{ ?st pq:P582 ?end }}
  OPTIONAL {{ ?value rdfs:label ?valueEnLabel FILTER(LANG(?valueEnLabel) = "en") }}
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "ro,en". ?value rdfs:label ?valueLabel }}
}}"""
        for b in _query(fetcher, sparql):
            rows.append({"person": _q(b, "person"), "value": _q(b, "value"),
                         "label": b.get("valueLabel", {}).get("value"),
                         "label_en": b.get("valueEnLabel", {}).get("value"),
                         "start": (b.get("start", {}).get("value") or "")[:10] or None,
                         "end": (b.get("end", {}).get("value") or "")[:10] or None})
    return rows


def parties(fetcher: Fetcher, qids: list[str]) -> dict[str, str]:
    """Each person's most recent party on Wikidata (P102): the one with no end, else the latest start."""
    best: dict[str, tuple[tuple, str]] = {}
    for batch in _batches(sorted(set(qids)), 150):
        values = " ".join(f"wd:{q}" for q in batch)
        sparql = f"""SELECT ?person ?partyLabel ?start ?end WHERE {{
  VALUES ?person {{ {values} }}
  ?person p:P102 ?st . ?st ps:P102 ?party .
  OPTIONAL {{ ?st pq:P580 ?start }} OPTIONAL {{ ?st pq:P582 ?end }}
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "ro,en". }}
}}"""
        for b in _query(fetcher, sparql):
            person, label = _q(b, "person"), b.get("partyLabel", {}).get("value")
            if not label:
                continue
            end, start = b.get("end", {}).get("value") or "", b.get("start", {}).get("value") or ""
            rank = (not end, end, start)
            if person not in best or rank > best[person][0]:
                best[person] = (rank, label)
    return {person: label for person, (_, label) in best.items()}


def item_details(fetcher: Fetcher, qids: Iterable[str]) -> dict[str, dict[str, Any]]:
    """Label, classes, SIRUTA code, parents (P131), country, birth date and 'held a public office'."""
    details: dict[str, dict[str, Any]] = {}
    for batch in _batches(sorted(set(qids)), 150):
        values = " ".join(f"wd:{q}" for q in batch)
        sparql = f"""SELECT ?item ?itemLabel ?class ?siruta ?parent ?country ?born ?office WHERE {{
  VALUES ?item {{ {values} }}
  OPTIONAL {{ ?item wdt:P31 ?class }}
  OPTIONAL {{ ?item wdt:P843 ?siruta }}
  OPTIONAL {{ ?item wdt:P131 ?parent }}
  OPTIONAL {{ ?item wdt:P17 ?country }}
  OPTIONAL {{ ?item wdt:P569 ?born }}
  BIND(EXISTS {{ ?item wdt:P39 ?position }} AS ?office)
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "ro,en". }}
}}"""
        for b in _query(fetcher, sparql):
            q = _q(b, "item")
            d = details.setdefault(q, {"label": b.get("itemLabel", {}).get("value"), "classes": set(),
                                       "parents": set(), "siruta": None, "country": None, "born": None,
                                       "office": False})
            for key in ("class", "parent"):
                if b.get(key):
                    d[key + ("es" if key == "class" else "s")].add(_q(b, key))
            d["siruta"] = d["siruta"] or b.get("siruta", {}).get("value")
            d["country"] = d["country"] or _q(b, "country")
            d["born"] = d["born"] or b.get("born", {}).get("value", "")[:10] or None
            d["office"] = d["office"] or b.get("office", {}).get("value") == "true"
    return details


def localities(fetcher: Fetcher) -> dict[tuple[str, str], list[str]]:
    """Every Romanian locality with a SIRUTA code: (name slug, county slug) -> item ids.

    One light query (name, class and direct parent of each item); the county is found by walking
    the parents here, since communes and counties have SIRUTA codes too.
    """
    sparql = """SELECT ?item ?label ?parent ?county WHERE {
  ?item wdt:P843 ?siruta ; rdfs:label ?label .
  FILTER(LANG(?label) = "ro")
  OPTIONAL { ?item wdt:P131 ?parent }
  OPTIONAL { ?item wdt:P31 wd:Q1776764 . BIND(1 AS ?county) }
}"""
    labels: dict[str, str] = {}
    parents: dict[str, set[str]] = defaultdict(set)
    counties: set[str] = set()
    for b in _query(fetcher, sparql):
        q = _q(b, "item")
        labels.setdefault(q, b["label"]["value"])
        if b.get("parent") and _q(b, "parent"):
            parents[q].add(_q(b, "parent"))
        if b.get("county"):
            counties.add(q)

    def county_of(q: str) -> str:
        seen, todo = set(), [q]
        while todo:
            item = todo.pop(0)
            if item in counties:
                return slug(labels.get(item, "")).replace("judetul-", "")
            if item not in seen:
                seen.add(item)
                todo += sorted(parents.get(item, ()))
        return ""

    index: dict[tuple[str, str], list[str]] = defaultdict(list)
    for q, label in labels.items():
        key = (slug(label), county_of(q))
        if q not in index[key]:
            index[key].append(q)
    # A town and its central locality share a name; the locality lies inside the town. Keep the town.
    for key, items in index.items():
        if len(items) > 1:
            outer = [q for q in items if not (parents.get(q, set()) & set(items))]
            index[key] = outer or items
    return index


def _place_kind(classes: set[str]) -> str:
    kinds = {PLACE_KINDS[c] for c in classes if c in PLACE_KINDS}
    return next((k for k in KIND_RANK if k in kinds), next(iter(kinds), "other"))


def _evidence(q: str, note: str | None = None) -> list[dict]:
    ev = {"url": WIKIDATA + q, "doc_type": "wikidata"}
    if note:
        ev["note"] = note
    return [ev]


# Offices (P39), by their English label: (kind, level, pattern). The first match wins. Seats in
# Parliament are already known from the Chamber and OpenSanctions, so they are left out here.
OFFICE_KINDS = [
    ("parliament", None, r"^member of the (chamber of deputies|senate) of romania$|^senator$|^deputy$"),
    ("prime_minister", "national", r"^(deputy )?prime[ -]minister of romania"),
    ("chamber_president", "national", r"^president of the (chamber of deputies|senate) of romania"),
    ("minister", "national", r"^(former )?minister\b|^minister-delegate"),
    ("secretary_of_state", "national", r"^secretary of state$"),
    ("constitutional_court", "national", r"constitutional court of romania"),
    ("mep", "european", r"^member of the european parliament$"),
    ("county_council", "county", r"county council|county councillor|general council of bucharest"),
    ("prefect", "county", r"^(sub-?)?prefect of "),
    ("mayor", "local", r"^(general )?mayor of "),
    ("deputy_mayor", "local", r"^deputy mayor of "),
    ("local_council", "local", r"local council(lor)? of |^city councillor of "),
]
# Generic items name a role, not a place ("council member", "director"): one node for them would join
# everyone who ever held such a title anywhere, so they are only linked when the role has one home.
GENERIC_HOME = {"secretary_of_state": GOVERNMENT_ID}


def office_kind(label_en: str | None) -> tuple[str, str | None] | None:
    """(kind, level) of an office by its English label, or None for one that is not tracked."""
    text = (label_en or "").strip().lower()
    for kind, level, pattern in OFFICE_KINDS:
        if re.search(pattern, text):
            return kind, level
    return None


def _offices(rows: list[dict], by_q: dict[str, str], nodes: dict, edges: list) -> Counter:
    counts: Counter = Counter()
    seen = set()
    for r in rows:
        if r["start"] and r["end"] and r["end"] < r["start"]:
            r = {**r, "end": None}  # inverted dates on Wikidata: keep the start only
        found = office_kind(r["label_en"])
        if not found or not r["value"]:
            continue
        kind, level = found
        if kind == "parliament":
            # Seats from 2004 on come from OpenSanctions and the Chamber; Wikidata fills in the earlier ones.
            if not r["start"] or r["start"] >= "2004" or "senate" not in r["label_en"].lower() and \
                    "chamber" not in r["label_en"].lower():
                continue
            senate = "senate" in r["label_en"].lower()
            target, role = (SENATE_ID, "senator") if senate else (CHAMBER_ID, "deputat")
            key = (by_q[r["person"]], target, r["start"], r["end"])
            if key not in seen:
                seen.add(key)
                edges.append({"type": "HOLDS_ROLE", "source": key[0], "target": target,
                              "properties": {"role": role, "kind": "parliament"}, "valid_from": r["start"],
                              **({"valid_to": r["end"]} if r["end"] else {}),
                              "evidence": _evidence(r["person"], f"position held: {r['label_en']}")})
                counts["parliament (before 2004)"] += 1
            continue
        target = GENERIC_HOME.get(kind) or f"inst:wd-{r['value'].lower()}"
        if target == GOVERNMENT_ID:
            nodes.setdefault(target, {"id": target, "type": "Institution", "label": "Guvernul României",
                                      "properties": {"level": "national"}})
        else:
            nodes.setdefault(target, {"id": target, "type": "Institution", "label": r["label"] or r["label_en"],
                                      "properties": {"level": level, "wikidata_id": r["value"]}})
        key = (by_q[r["person"]], target, r["start"], r["end"])
        if key in seen:
            continue
        seen.add(key)
        edge = {"type": "HOLDS_ROLE", "source": key[0], "target": target,
                "properties": {"role": r["label"] or r["label_en"], "kind": kind},
                "evidence": _evidence(r["person"], f"position held: {r['label_en']}")}
        if r["start"]:
            edge["valid_from"] = r["start"]
        if r["end"]:
            edge["valid_to"] = r["end"]
        edges.append(edge)
        counts[kind] += 1
    return counts


def to_import(fetcher: Fetcher, people: list[dict[str, Any]], today: date | None = None,
              log: Callable[[str], None] = lambda msg: print(msg, file=sys.stderr)) -> dict:
    """people: [{"id": node id, "wikidata_id": "Q…" or None, "birthplace_text": str or None}].

    One level deep, the same on every run: the people given, and their adult relatives that have a
    Wikidata item (their birthplaces, schools, offices and party, but not *their* relatives).
    """
    today = today or date.today()
    by_q = {p["wikidata_id"]: p["id"] for p in people if p.get("wikidata_id")}
    base_q = set(by_q)
    log(f"wikidata: {len(by_q)} people with a Wikidata id")
    rows = person_facts(fetcher, list(by_q))
    nodes: dict[str, dict] = {}
    edges: list[dict] = []

    # Relatives first, so that their own facts come in the same run. Never minors.
    family_rows = [r for r in rows if r["prop"] in FAMILY and r["value"]]
    relatives = item_details(fetcher, {r["value"] for r in family_rows} - base_q) if family_rows else {}
    adult_before = date(today.year - 18, today.month, min(today.day, 28)).isoformat()
    kin = sorted(q for q in {r["value"] for r in family_rows} - base_q
                 if not (relatives.get(q, {}).get("born") and relatives[q]["born"] > adult_before))
    if kin:
        rows += [r for r in person_facts(fetcher, kin) if r["prop"] in ("P19", "P69")]
        by_q.update({q: f"person:{q}" for q in kin})
    log(f"wikidata: {len(kin)} adult relatives looked up as well")

    # Places: the birthplaces, then their parents up to the county.
    born = {(r["person"], r["value"]) for r in rows if r["prop"] == "P19" and r["value"]}
    cv_places: dict[str, str] = {}
    wanted = [p for p in people if p.get("birthplace_text") and p["id"] not in
              {by_q.get(person) for person, _ in born}]
    if wanted:
        index = localities(fetcher)
        for p in wanted:
            locality, county = place_text_key(p["birthplace_text"])
            matches = index.get((slug(locality), county or ""), []) if county else \
                [q for (name, _), qs in index.items() if name == slug(locality) for q in qs]
            matches = list(dict.fromkeys(matches))
            if len(matches) == 1:
                cv_places[p["id"]] = matches[0]
        log(f"wikidata: {len(cv_places)} of {len(wanted)} CV birthplaces matched to one Romanian locality")

    places: dict[str, dict] = {}
    todo = {q for _, q in born} | set(cv_places.values())
    for _ in range(4):  # village -> commune -> county -> country
        todo -= set(places)
        if not todo:
            break
        details = item_details(fetcher, todo)
        places.update(details)
        todo = {parent for q in details for parent in details[q]["parents"]
                if details[q]["country"] == ROMANIA and _place_kind(details[q]["classes"]) != "county"}

    def place_node(q: str) -> str:
        d = places.get(q, {})
        node_id = f"place:{q}"
        if node_id not in nodes:
            kind = _place_kind(d.get("classes", set()))
            props = {"kind": kind, "wikidata_id": q}
            if d.get("siruta"):
                props["siruta"] = d["siruta"]
            nodes[node_id] = {"id": node_id, "type": "Place", "label": d.get("label") or q, "properties": props}
            if d.get("country") == ROMANIA and kind != "county":
                for parent in sorted(d.get("parents", ())):
                    if parent in places and places[parent].get("country") == ROMANIA:
                        edges.append({"type": "LOCATED_IN", "source": node_id, "target": place_node(parent),
                                      "evidence": _evidence(q)})
        return node_id

    for person_q, place_q in sorted(born):
        edges.append({"type": "BORN_IN", "source": by_q[person_q], "target": place_node(place_q),
                      "evidence": _evidence(person_q)})
    for person_id, place_q in sorted(cv_places.items()):
        edges.append({"type": "BORN_IN", "source": person_id, "target": place_node(place_q),
                      "confidence": "reported",
                      "evidence": [{"url": WIKIDATA + place_q, "doc_type": "wikidata",
                                    "note": "birthplace as written in the cdep.ro CV, matched by name and county"}]})
    # Fill in each place's county name, for notes and grouping.
    for node in nodes.values():
        if node["type"] == "Place":
            county = _county_of(node["properties"]["wikidata_id"], places)
            if county and county != node["label"]:
                node["properties"]["county"] = county

    # Schools.
    school_rows = [r for r in rows if r["prop"] == "P69" and r["value"]]
    school_info = item_details(fetcher, {r["value"] for r in school_rows}) if school_rows else {}
    for r in school_rows:
        info = school_info.get(r["value"], {})
        label = r["label"] or info.get("label") or r["value"]
        high = bool(info.get("classes", set()) & HIGH_SCHOOL_CLASSES)
        key = school_key(label)
        if key is None or (high and key[2] != "high_school"):
            key = (slug(label), label, "high_school" if high else "university")
        school_id = f"school:{key[0]}"
        node = nodes.setdefault(school_id, {"id": school_id, "type": "School", "label": key[1],
                                            "properties": {"kind": key[2]}})
        node["properties"]["wikidata_id"] = r["value"]
        edge = {"type": "STUDIED_AT", "source": by_q[r["person"]], "target": school_id,
                "evidence": _evidence(r["person"])}
        if r["start"]:
            edge["valid_from"] = r["start"]
        if r["end"]:
            edge["valid_to"] = r["end"]
        edges.append(edge)

    # Family: only relatives with their own Wikidata item, never minors.
    seen_pairs = set()
    skipped_minors = 0
    for r in family_rows:
        a, b = by_q[r["person"]], by_q.get(r["value"]) or f"person:{r['value']}"
        if r["value"] not in base_q:
            info = relatives.get(r["value"], {})
            if info.get("born") and info["born"] > adult_before:
                skipped_minors += 1
                continue
            nodes.setdefault(b, {"id": b, "type": "Person", "label": info.get("label") or r["label"] or r["value"],
                                 "properties": {"wikidata_id": r["value"], "is_public_figure": bool(info.get("office"))}})
        subtype = FAMILY[r["prop"]]
        if subtype == "child":  # store parent ties one way: source is the parent of target
            source, target, subtype = a, b, "parent"
        elif subtype == "parent":
            source, target = b, a
        else:
            source, target = sorted((a, b))
        if (source, target, subtype) in seen_pairs:
            continue
        seen_pairs.add((source, target, subtype))
        edges.append({"type": "FAMILY", "subtype": subtype, "source": source, "target": target,
                      "evidence": _evidence(r["person"], "parent: the first person is the parent of the second"
                                            if subtype == "parent" else None)})
    offices = _offices(positions(fetcher, list(by_q)), by_q, nodes, edges)
    labels = {p["id"]: p.get("label") or p["id"] for p in people}
    party = parties(fetcher, list(by_q))
    for q, name in party.items():
        person = by_q[q]
        if person not in nodes and person not in labels:
            continue  # a relative left out (a minor, or no tie written)
        node = nodes.get(person) or nodes.setdefault(
            person, {"id": person, "type": "Person", "label": labels[person], "properties": {}})
        node["properties"]["wikidata_party"] = name
    log(f"wikidata: a party for {len(party)} people")
    log("wikidata: offices held: " + ", ".join(f"{n} {k}" for k, n in offices.most_common()))
    log(f"wikidata: {len(born)} birthplaces, {len(school_rows)} school records, "
        f"{len(seen_pairs)} family ties ({skipped_minors} minors left out)")
    return {"nodes": list(nodes.values()), "edges": edges}


def _county_of(q: str, places: dict[str, dict]) -> str | None:
    seen = set()
    while q in places and q not in seen:
        seen.add(q)
        if _place_kind(places[q]["classes"]) == "county":
            return places[q]["label"]
        parents = [p for p in places[q]["parents"] if p in places]
        if not parents:
            return None
        q = sorted(parents)[0]
    return None
