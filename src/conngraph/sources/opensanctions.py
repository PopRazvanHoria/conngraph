"""OpenSanctions datasets in FollowTheMoney (FtM) format.

ro_cdep_deputies gives Romanian deputies from 2004 on, with birth dates, Wikidata ids, dated
terms (Occupancy) and, most usefully, each person's cdep.ro profile ids in every legislature,
which links one person across terms.

Its party list ("political") has no dates, so party membership comes from cdep.ro instead.
Licence: OpenSanctions data is free for non-commercial use (CC BY-NC 4.0); check before other uses.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Iterable, Iterator

from .common import CHAMBER_ID, SENATE_ID, display_name, institution_node, slug
from .fetch import Fetcher

DATASET_URL = "https://data.opensanctions.org/datasets/latest/{name}/entities.ftm.json"
ENTITY_URL = "https://www.opensanctions.org/entities/{id}/"

# Which institution and role each dataset's positions (Occupancy.post) stand for.
DATASETS = {
    "ro_cdep_deputies": (CHAMBER_ID, "deputat"),
    "ro_senate": (SENATE_ID, "senator"),
}
_CDEP_PROFILE = re.compile(r"structura2015\.mp\?.*?idm=(\d+).*?cam=(\d).*?leg=(\d{4})")


def download(fetcher: Fetcher, name: str = "ro_cdep_deputies") -> Path:
    return fetcher.get(DATASET_URL.format(name=name), suffix=".ftm.json").path


def read_entities(path: str | Path) -> Iterator[dict]:
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def person_id(entity_id: str) -> str:
    """Wikidata ids are stable across sources, so prefer them."""
    return f"person:{entity_id}" if re.fullmatch(r"Q\d+", entity_id) else f"person:os-{entity_id}"


def cdep_key(cam: str | int, leg: str | int, idm: str | int) -> str:
    return f"{cam}:{leg}:{idm}"


def cdep_map(entities: Iterable[dict]) -> dict[str, str]:
    """cdep.ro profile key (chamber:legislature:idm) -> person node id."""
    mapping = {}
    for entity in entities:
        if entity["schema"] != "Person":
            continue
        for url in entity["properties"].get("sourceUrl", []):
            match = _CDEP_PROFILE.search(url)
            if match:
                idm, cam, leg = match.groups()
                mapping[cdep_key(cam, leg, idm)] = person_id(entity["id"])
    return mapping


def load_cdep_map(path: str | Path) -> dict[str, str]:
    return cdep_map(read_entities(path))


def name_key(name: str) -> str:
    """Order-independent name key: 'IVAN Dan' and 'Dan Ivan' give the same key."""
    return " ".join(sorted(slug(name).split("-")))


def name_index(entities: Iterable[dict]) -> dict[str, str]:
    """Name key -> person node id, only for names that belong to exactly one person."""
    seen: dict[str, set[str]] = {}
    for entity in entities:
        if entity["schema"] == "Person":
            for name in entity["properties"].get("name", []):
                seen.setdefault(name_key(name), set()).add(person_id(entity["id"]))
    return {key: next(iter(ids)) for key, ids in seen.items() if len(ids) == 1}


def to_import(entities: Iterable[dict], dataset: str = "ro_cdep_deputies") -> dict:
    entities = list(entities)
    institution, role = DATASETS[dataset]
    people = {e["id"]: e for e in entities if e["schema"] == "Person"}
    posts = {e["id"] for e in entities if e["schema"] == "Position"}
    nodes = [institution_node(institution)]
    edges = []

    for entity in people.values():
        props = entity["properties"]
        name = props.get("name", [entity.get("caption", entity["id"])])[0]
        node_props = {"is_public_figure": True, "opensanctions_id": entity["id"]}
        if re.fullmatch(r"Q\d+", entity["id"]):
            node_props["wikidata_id"] = entity["id"]
        birth = sorted(props.get("birthDate", []), key=len, reverse=True)
        if birth:
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", birth[0]):
                node_props["birth_date"] = birth[0]
            node_props["birth_year"] = int(birth[0][:4])
        label = display_name(name)
        aliases = [n for n in props.get("name", []) if n != label]
        nodes.append({"id": person_id(entity["id"]), "type": "Person", "label": label,
                      "properties": node_props, "aliases": aliases})

    for entity in entities:
        if entity["schema"] != "Occupancy":
            continue
        props = entity["properties"]
        holder = props.get("holder", [None])[0]
        if holder not in people or not posts.intersection(props.get("post", [])):
            continue
        start = min(props.get("startDate", []), default=None)
        end = max(props.get("endDate", []), default=None)
        status = props.get("status", ["unknown"])[0]
        edge = {
            "type": "HOLDS_ROLE", "source": person_id(holder), "target": institution,
            "valid_from": start, "properties": {"role": role},
            "evidence": [{"url": ENTITY_URL.format(id=holder), "doc_type": "opensanctions",
                          "note": f"dataset {dataset}, occupancy {entity['id']}"}],
        }
        if end:
            edge["valid_to"] = end
        elif status != "current":
            # Ended, but the date is not in the data: only "it was held from start" is known.
            edge["end_reason"] = "unknown"
            edge["last_seen"] = start
        edges.append(edge)
    return {"nodes": nodes, "edges": edges}
