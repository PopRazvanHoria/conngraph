"""What do the people who reached the top have in common?

"Leaders" are the MPs (past and present) who also became prime minister, deputy prime minister,
minister or president of a chamber. They are compared with the MPs who did not, on traits the graph
records: career path, age, education, birthplace, family, business ties and party. Every trait is
"known for": a missing record means the source did not say, not that it is false.
"""

from __future__ import annotations

import re
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from ..store import GraphStore
from .groups import party_of

TOP = {"prime_minister", "minister", "chamber_president"}
LOCAL = {"mayor", "deputy_mayor", "local_council", "county_council", "prefect"}
PARLIAMENT_ROLES = {"deputat", "senator"}


def _year(value: str | None) -> int | None:
    return int(value[:4]) if value and value[:4].isdigit() else None


@dataclass
class Career:
    person: str
    label: str
    party: str | None = None
    birth_year: int | None = None
    seats: list[int] = field(default_factory=list)          # start year of each term in Parliament
    offices: dict[str, list[int | None]] = field(default_factory=lambda: defaultdict(list))
    schools: list[str] = field(default_factory=list)
    born_kind: str | None = None
    born_county: str | None = None
    born_label: str | None = None
    family: int = 0
    companies: int = 0

    @property
    def leader(self) -> bool:
        return any(k in TOP for k in self.offices)

    @property
    def first_seat(self) -> int | None:
        return min(self.seats) if self.seats else None

    def first(self, kinds: set[str]) -> int | None:
        years = [y for k in kinds for y in self.offices.get(k, []) if y]
        return min(years) if years else None

    def held(self, kinds: set[str]) -> bool:
        return any(k in self.offices for k in kinds)


def careers(store: GraphStore) -> dict[str, Career]:
    """One Career per person who sat in Parliament."""
    people = {n.id: n for n in store.iter_nodes(["Person"])}
    places = {n.id: n for n in store.iter_nodes(["Place"])}
    schools = {n.id: n.label for n in store.iter_nodes(["School"])}
    out: dict[str, Career] = {}
    roles = list(store.iter_edges(types=["HOLDS_ROLE"]))
    for e in roles:
        if e.properties.get("role") in PARLIAMENT_ROLES and e.source in people:
            c = out.setdefault(e.source, Career(e.source, people[e.source].label,
                                                birth_year=people[e.source].properties.get("birth_year")))
            if (y := _year(e.valid_from)) is not None:
                c.seats.append(y)
    for e in roles:
        if e.source in out and (kind := e.properties.get("kind")):
            out[e.source].offices[kind].append(_year(e.valid_from))
    for e in store.iter_edges(types=["STUDIED_AT"]):
        if e.source in out and e.target in schools:
            out[e.source].schools.append(schools[e.target])
    for e in store.iter_edges(types=["BORN_IN"]):
        if e.source in out and e.target in places:
            p = places[e.target]
            out[e.source].born_kind = p.properties.get("kind")
            out[e.source].born_county = p.properties.get("county") or (p.label if p.properties.get("kind") == "county" else None)
            out[e.source].born_label = p.label
    public = {i for i, n in people.items() if n.properties.get("is_public_figure")} | set(out)
    for e in store.iter_edges(types=["FAMILY"]):
        for a, b in ((e.source, e.target), (e.target, e.source)):
            if a in out and b in public:
                out[a].family += 1
    for e in store.iter_edges(types=["SHAREHOLDER", "ADMINISTRATOR"]):
        if e.source in out:
            out[e.source].companies += 1
    for person, party in party_of(store).items():
        if person in out:
            out[person].party = party
    # Earlier terms: the most recent party on Wikidata, written the way the Party notes abbreviate it.
    short = {n.label.lower(): n.properties.get("abbreviation") or n.label for n in store.iter_nodes(["Party"])}
    for c in out.values():
        if not c.party and (name := people[c.person].properties.get("wikidata_party")):
            c.party = short.get(name.lower(), name)
    return out


_BUCHAREST = re.compile(r"bucure[șs]ti|bucharest", re.I)


@dataclass
class Trait:
    name: str
    test: object            # Career -> bool, or None when unknown for that person
    known: object = None    # Career -> bool: whether the trait can be judged at all


def share(items: list[Career], trait: Trait) -> tuple[int, int]:
    """(people with the trait, people for whom it is known)."""
    known = [c for c in items if trait.known is None or trait.known(c)]
    return sum(1 for c in known if trait.test(c)), len(known)


def traits() -> list[Trait]:
    def local_before_seat(c: Career) -> bool:
        local, seat = c.first(LOCAL), c.first_seat
        return bool(local and seat and local < seat)

    return [
        Trait("held a local or county office (mayor, councillor, prefect)", lambda c: c.held(LOCAL)),
        Trait("… before first entering Parliament", local_before_seat),
        Trait("was a secretary of state", lambda c: c.held({"secretary_of_state"})),
        Trait("was a member of the European Parliament", lambda c: c.held({"mep"})),
        Trait("served 3 or more terms in Parliament", lambda c: len(c.seats) >= 3),
        Trait("entered Parliament before 2000", lambda c: (c.first_seat or 9999) < 2000, lambda c: bool(c.seats)),
        Trait("entered Parliament under 35", lambda c: c.first_seat - c.birth_year < 35,
              lambda c: bool(c.seats and c.birth_year)),
        Trait("studied in Bucharest (of those with a school on record)",
              lambda c: any(_BUCHAREST.search(s) for s in c.schools), lambda c: bool(c.schools)),
        Trait("has a school or university on record", lambda c: bool(c.schools)),
        Trait("born in Bucharest", lambda c: c.born_county in ("București", "Municipiul București")
              or (c.born_label or "").startswith("București"), lambda c: bool(c.born_label)),
        Trait("born in a village or commune", lambda c: c.born_kind in ("village", "commune"),
              lambda c: bool(c.born_kind)),
        Trait("has a relative who is a public figure", lambda c: c.family > 0),
        Trait("declared a company stake or board seat", lambda c: c.companies > 0),
    ]


def median(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


def path_stats(leaders: list[Career]) -> dict[str, object]:
    """How long and by which steps the leaders got to the top."""
    to_top = [c.first(TOP) - c.first_seat for c in leaders if c.first(TOP) and c.first_seat]
    age_top = [c.first(TOP) - c.birth_year for c in leaders if c.first(TOP) and c.birth_year]
    mp_first = sum(1 for c in leaders if c.first(TOP) and c.first_seat and c.first_seat <= c.first(TOP))
    dated = sum(1 for c in leaders if c.first(TOP) and c.first_seat)
    state_first = sum(1 for c in leaders if c.first({"secretary_of_state"}) and c.first(TOP)
                      and c.first({"secretary_of_state"}) < c.first(TOP))
    return {"years_seat_to_top": median(to_top), "age_at_top": median(age_top), "mp_before_top": mp_first,
            "dated": dated, "secretary_first": state_first}


def party_counts(items: list[Career]) -> Counter:
    return Counter(c.party or "unknown" for c in items)


def top_schools(items: list[Career], n: int = 8) -> list[tuple[str, int]]:
    return Counter(s for c in items for s in set(c.schools)).most_common(n)


def top_counties(items: list[Career], n: int = 8) -> list[tuple[str, int]]:
    return Counter(c.born_county for c in items if c.born_county).most_common(n)
