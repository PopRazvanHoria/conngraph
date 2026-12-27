"""Groups that emerge from shared ties, and how far they cut across parties.

People are tied to each other through things they share: a village, a school in the same
years, a company, an association, a committee, a family tie. Each shared thing becomes a tie
between every pair of its people, weighted by kind and divided among its members (a 40-member
committee or a 2,000-graduate university says little about any one pair). Communities are then
found with Louvain, run with several seeds; a group's stability is the share of its member pairs
that stay together in every run.

Lenses choose which ties count:
  personal  - family, birthplace (village, commune), schoolmates, companies, associations
  work      - committees, friendship groups, delegations, bills co-signed
  all       - both
"""

from __future__ import annotations

import itertools
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

import networkx as nx

from ..store import GraphStore

# (weight, lens) per kind of shared thing. The weight is split over the members of the thing.
TIES: dict[str, tuple[float, str]] = {
    "family": (6.0, "personal"),
    "company": (4.0, "personal"),          # a stake in a small firm (SRL) or a board seat
    "shares": (0.3, "personal"),           # shares in a joint-stock company (SA): often just an investment
    "schoolmates": (3.0, "personal"),
    "association": (3.0, "personal"),
    "professional": (0.8, "personal"),     # bar, college of physicians, unions: thousands of members
    "village": (3.0, "personal"),
    "commune": (1.5, "personal"),
    "university": (1.0, "personal"),
    "committee": (1.0, "work"),
    "delegation": (0.8, "work"),
    "friendship_group": (0.3, "work"),
    "cosigned": (1.0, "work"),
}
LENSES = {"personal": {"personal"}, "work": {"work"}, "all": {"personal", "work"}}
# Being born in the same village says more than being born in the same city.
PLACE_FACTOR = {"village": 1.0, "commune": 1.0, "town": 0.6, "city": 0.25}  # county, country: nothing
SCHOOL_YEARS_APART = 3
_JOINT_STOCK = re.compile(r"\bS\.?\s?A\.?$|\bS\.?A\.?\b|\bSIF\b|fondul|banca|\bBRD\b|petrom|transgaz|transelectrica|"
                          r"romgaz|nuclearelectrica|hidroelectrica|electrica", re.I)  # graduation years at most this far apart still count as the same years
MAX_GROUP_FOR_PAIRS = 400  # things shared by more people than this are skipped (too broad)


@dataclass
class Tie:
    weight: float = 0.0
    reasons: list[str] = field(default_factory=list)


@dataclass
class Group:
    members: list[str]
    stability: float
    parties: Counter
    reasons: Counter
    internal_weight: float

    @property
    def cross_party(self) -> float:
        """1 - share of the largest party among members with a known party (0 = one party)."""
        known = sum(n for p, n in self.parties.items() if p)
        return 1 - max((n for p, n in self.parties.items() if p), default=0) / known if known else 0.0


def _year(value: str | None) -> int | None:
    return int(value[:4]) if value and value[:4].isdigit() else None


def _same_years(a: dict, b: dict, high_school: bool) -> bool:
    """Were two people at a school at the same time? Overlapping periods, or graduation years
    close together; for a high school with no years, birth years close together."""
    a_from, a_to, b_from, b_to = (_year(a.get("from")), _year(a.get("to")), _year(b.get("from")), _year(b.get("to")))
    if a_from and a_to and b_from and b_to:
        return a_from <= b_to and b_from <= a_to
    a_end, b_end = a_to or a_from, b_to or b_from
    if a_end and b_end:
        return abs(a_end - b_end) <= SCHOOL_YEARS_APART
    if high_school and a.get("born") and b.get("born"):
        return abs(a["born"] - b["born"]) <= 2
    return False


def build_ties(store: GraphStore, lens: str = "personal", at: str | None = None) -> dict[tuple[str, str], Tie]:
    """Person-to-person ties from shared things, for one lens."""
    kinds = {k for k, (_, l) in TIES.items() if l in LENSES[lens]}
    nodes = {n.id: n for n in store.iter_nodes()}
    # Dossier subjects have a vault of their own and stay out of the groups.
    people = {k for k, n in nodes.items() if n.type == "Person" and not n.properties.get("dossier")}
    born = {k: _year(nodes[k].properties.get("birth_date")) or nodes[k].properties.get("birth_year") for k in people}
    shared: dict[tuple[str, str], dict[str, dict]] = defaultdict(dict)  # (kind, thing) -> person -> info
    parent_of: dict[str, list[str]] = defaultdict(list)
    birthplace: dict[str, str] = {}
    ties: dict[tuple[str, str], Tie] = defaultdict(Tie)

    def add(a: str, b: str, weight: float, reason: str) -> None:
        if a == b or a not in people or b not in people:
            return
        tie = ties[tuple(sorted((a, b)))]
        tie.weight += weight
        if reason not in tie.reasons:
            tie.reasons.append(reason)

    for edge in store.iter_edges(at=at):
        t = edge.type
        if t == "LOCATED_IN":
            parent_of[edge.source].append(edge.target)
        elif t == "FAMILY" and "family" in kinds:
            add(edge.source, edge.target, TIES["family"][0], f"family ({edge.subtype})")
        elif t == "BORN_IN":
            place_kind = nodes[edge.target].properties.get("kind") if edge.target in nodes else None
            if place_kind not in PLACE_FACTOR:
                continue  # a county or a country is too broad to tie two people
            shared[("village", edge.target)][edge.source] = {}
            birthplace[edge.source] = edge.target
        elif t == "STUDIED_AT":
            school = nodes.get(edge.target)
            kind = "schoolmates" if school and school.properties.get("kind") == "high_school" else "university"
            shared[(kind, edge.target)].setdefault(edge.source, {"from": edge.valid_from, "to": edge.valid_to,
                                                                 "born": born.get(edge.source)})
        elif t in ("SHAREHOLDER", "ADMINISTRATOR"):
            name = nodes[edge.target].label if edge.target in nodes else ""
            joint_stock = t == "SHAREHOLDER" and _JOINT_STOCK.search(name)
            shared[("shares" if joint_stock else "company", edge.target)][edge.source] = {}
        elif t == "INVOLVED_IN":
            org = nodes.get(edge.target)
            broad = org is not None and org.properties.get("kind") in ("professional", "union")
            shared[("professional" if broad else "association", edge.target)][edge.source] = {}
        elif t == "SITS_ON":
            body = nodes.get(edge.target)
            kind = body.properties.get("kind") if body else "committee"
            shared[(kind if kind in TIES else "committee", edge.target)][edge.source] = {}
        elif t == "INITIATED" and edge.source in people:
            shared[("cosigned", edge.target)][edge.source] = {}

    # Same commune: people born in different villages of one commune (or in the commune itself).
    for (kind, place), members in list(shared.items()):
        if kind == "village":
            for parent in parent_of.get(place, []):
                if nodes.get(parent) and nodes[parent].properties.get("kind") == "commune":
                    shared[("commune", parent)].update(members)

    for (kind, thing), members in shared.items():
        if kind not in kinds or len(members) < 2 or len(members) > MAX_GROUP_FOR_PAIRS:
            continue
        name = nodes[thing].label if thing in nodes else thing
        base = TIES[kind][0]
        if kind in ("schoolmates", "university"):
            pairs = [(a, b) for a, b in itertools.combinations(sorted(members), 2)
                     if _same_years(members[a], members[b], kind == "schoolmates")]
            together = len({p for pair in pairs for p in pair})
            # A high school class is small: split gently. A university year is large: split fully.
            split = math.sqrt(max(0, together - 1)) if kind == "schoolmates" else together - 1
            share = base / max(1.0, split) if pairs else 0
            school_kind = nodes[thing].properties.get("kind") if thing in nodes else None
            label = ("schoolmates" if kind == "schoolmates" else
                     "same university, same years" if school_kind == "university" else "same institution, same years")
            for a, b in pairs:
                add(a, b, share, f"{label}: {name}")
            continue
        if kind == "commune":
            share = base / (len(members) - 1)
            for a, b in itertools.combinations(sorted(members), 2):
                if birthplace.get(a) != birthplace.get(b):  # same village is counted above
                    add(a, b, share, f"same commune: {name}")
            continue
        share = base / (len(members) - 1)
        if kind == "village":
            share *= PLACE_FACTOR.get(nodes[thing].properties.get("kind"), 0)
        reason = {"village": "born in", "company": "company", "shares": "shares in",
                  "professional": "professional body", "association": "association",
                  "committee": "committee", "delegation": "delegation", "friendship_group": "friendship group",
                  "cosigned": "co-signed"}[kind]
        for a, b in itertools.combinations(sorted(members), 2):
            add(a, b, share, f"{reason}: {name}" if kind != "cosigned" else "co-signed bills")
    return dict(ties)


def find_groups(ties: dict[tuple[str, str], Tie], seeds: int = 5, min_size: int = 3,
                resolution: float = 1.0) -> list[Group]:
    """Louvain communities over the ties; stability across seeds."""
    graph = nx.Graph()
    for (a, b), tie in ties.items():
        graph.add_edge(a, b, weight=tie.weight)
    if graph.number_of_edges() == 0:
        return []
    runs = [nx.community.louvain_communities(graph, weight="weight", resolution=resolution, seed=s)
            for s in range(seeds)]
    member_of = [{p: i for i, c in enumerate(run) for p in c} for run in runs]
    groups = []
    for community in runs[0]:
        if len(community) < min_size:
            continue
        members = sorted(community)
        pairs = list(itertools.combinations(members, 2))
        together = sum(all(m[a] == m[b] for m in member_of) for a, b in pairs)
        reasons: Counter = Counter()
        weight = 0.0
        for a, b in pairs:
            tie = ties.get((a, b))
            if tie:
                weight += tie.weight
                for r in tie.reasons:
                    reasons[r] += 1
        groups.append(Group(members=members, stability=together / len(pairs) if pairs else 1.0,
                            parties=Counter(), reasons=reasons, internal_weight=weight))
    return sorted(groups, key=lambda g: -g.internal_weight)


def party_of(store: GraphStore, at: str | None = None) -> dict[str, str]:
    """Each person's party: the membership active at ``at``, else the most recent one."""
    parties = {n.id: n.properties.get("abbreviation") or n.label for n in store.iter_nodes(["Party"])}
    latest: dict[str, tuple[str, str]] = {}
    for edge in store.iter_edges(types=["MEMBER_OF"]):
        if at and not edge.active_at(at):
            continue
        key = edge.valid_from or ""
        if edge.source not in latest or key > latest[edge.source][0]:
            latest[edge.source] = (key, parties.get(edge.target, edge.target))
    return {person: party for person, (_, party) in latest.items()}


def analyse(store: GraphStore, lens: str = "personal", at: str | None = None, seeds: int = 5,
            min_size: int = 3) -> tuple[list[Group], dict[tuple[str, str], Tie], dict[str, str]]:
    ties = build_ties(store, lens, at)
    groups = find_groups(ties, seeds=seeds, min_size=min_size)
    parties = party_of(store, at)
    for g in groups:
        g.parties = Counter(parties.get(m) for m in g.members)
    return groups, ties, parties


def cross_party_ties(ties: dict[tuple[str, str], Tie], parties: dict[str, str],
                     limit: int = 30) -> list[tuple[str, str, Tie]]:
    """The strongest ties between people of different parties."""
    found = [(a, b, t) for (a, b), t in ties.items()
             if parties.get(a) and parties.get(b) and parties[a] != parties[b]]
    return sorted(found, key=lambda x: -x[2].weight)[:limit]


def describe(group: Group, limit: int = 3) -> str:
    return "; ".join(r for r, _ in group.reasons.most_common(limit)) or "—"


__all__: list[Any] = ["analyse", "build_ties", "find_groups", "cross_party_ties", "party_of", "TIES", "LENSES"]
