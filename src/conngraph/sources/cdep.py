"""cdep.ro: the Romanian Chamber of Deputies.

Four kinds of pages, each with a pure parser (HTML in, dict out) so they can be tested offline:
- bill search results  (upl_pck2015.lista)
- a bill               (upl_pck2015.proiect): initiators, stage, resulting law, recorded votes
- a nominal vote       (evot2015.Nominal):    every deputy's vote and parliamentary group
- a deputy's profile   (structura2015.mp):    dated party membership

``crawl`` ties them together and returns import data for the graph.
"""

from __future__ import annotations

import re
import sys
from typing import Any, Callable, Iterable

from bs4 import BeautifulSoup, Tag

from ..models import Edge

from .common import (CHAMBER_ID, GOVERNMENT_ID, SENATE_ID, clean, day_month_year, dotted_date,
                     display_name, institution_node, month_year, slug)
from .fetch import Document, Fetcher
from .opensanctions import cdep_key, name_key
from .tax_direction import annotate as annotate_tax_direction
from .tax_rates import annotate as annotate_tax_rates
from .tax_sector import annotate as annotate_tax_sectors
from .cdep_background import profile_extras

BASE = "https://www.cdep.ro"
SEARCH_URL = BASE + "/ords/pls/proiecte/upl_pck2015.lista?cam=2"
BILL_URL = BASE + "/ords/pls/proiecte/upl_pck2015.proiect?cam=2&idp={idp}"
VOTE_URL = BASE + "/ords/pls/steno/evot2015.Nominal?idv={idv}"
PROFILE_URL = BASE + "/ords/pls/parlam/structura2015.mp?idm={idm}&cam={cam}&leg={leg}"

DEFAULT_TERMS = ("Codul fiscal", "fiscal-bugetare")
# Not parties: 1000 "Indep.", 1001 "Fără adeziune la formațiunea politică…" (no party).
NOT_A_PARTY_IDS = {1000, 1001}

# Last day of each legislature. Used only as the "last seen" date of a membership whose end
# the profile does not give, never as a documented end date.
LEGISLATURE_END = {
    "2004": "2008-12-12", "2008": "2012-12-18", "2012": "2016-12-20",
    "2016": "2020-12-20", "2020": "2024-12-20",
}

VOTE_OPTIONS = {"DA": "for", "NU": "against", "AB": "abstain", "-": "not_voting", "": "not_voting"}

_PROFILE_LINK = re.compile(r"structura2015\.mp\?(?=.*idm=(\d+))(?=.*leg=(\d{4}))(?=.*cam=(\d))")
_IDP = re.compile(r"upl_pck2015\.proiect\?.*?idp=(\d+)")
_IDV = re.compile(r"evot2015\.Nominal\?idv=(\d+)", re.I)
_PARTY_LINK = re.compile(r"structura2015\.fp\?.*?idp=(\d+)")
_LAW = re.compile(r"Lege\s+(\d+/\d{4})")


def _soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, "html.parser")


def _profile_ids(href: str) -> tuple[str, str, str] | None:
    """(cam, leg, idm) from a profile link."""
    match = _PROFILE_LINK.search(href or "")
    if not match:
        return None
    idm, leg, cam = match.groups()
    return cam, leg, idm


def _labelled_cells(soup: BeautifulSoup) -> dict[str, Tag]:
    """Rows shaped like <tr><td>Label:</td><td>value</td></tr> -> {label: value cell}."""
    cells: dict[str, Tag] = {}
    for row in soup.find_all("tr"):
        tds = row.find_all("td", recursive=False)
        if len(tds) >= 2:
            label = clean(tds[0].get_text(" ")).rstrip(":").strip().lower()
            if label and len(label) < 40 and label not in cells:
                cells[label] = tds[1]
    return cells


# ---- search ------------------------------------------------------------------

def parse_search(html: str) -> list[dict[str, Any]]:
    results = []
    for row in _soup(html).find_all("tr"):
        link = row.find("a", href=_IDP)
        tds = row.find_all("td", recursive=False)
        if not link or len(tds) < 4:
            continue
        number_text = clean(link.get_text())
        stage_cell = tds[3]
        stage_text = clean(stage_cell.get_text(" "))
        law = _LAW.search(stage_text)
        results.append({
            "idp": int(_IDP.search(link["href"]).group(1)),
            "number": number_text.split("/")[0] + "/" + number_text.rsplit(".", 1)[-1] if "." in number_text else number_text,
            "registered": dotted_date(number_text),
            "title": clean(tds[2].get_text(" ")),
            "stage": stage_text,
            "law": f"Legea {law.group(1)}" if law else None,
            "law_date": dotted_date(stage_text) if law else None,
        })
    return results


# ---- bill --------------------------------------------------------------------

def parse_bill(html: str) -> dict[str, Any]:
    soup = _soup(html)
    cells = _labelled_cells(soup)

    def text(label: str) -> str | None:
        cell = cells.get(label)
        return clean(cell.get_text(" ")) if cell is not None else None

    initiators: list[dict[str, Any]] = []
    initiative_type = "other"
    cell = cells.get("initiator")
    if cell is not None:
        initiator_text = clean(cell.get_text(" ")).lower()
        if initiator_text.startswith("guvern"):
            initiative_type = "government"
        elif "cetățeni" in initiator_text or "cetateni" in initiator_text:
            initiative_type = "citizens"
        for link in cell.find_all("a", href=_PROFILE_LINK):
            cam, leg, idm = _profile_ids(link["href"])
            group = None
            row = link.find_parent("tr")
            if row is not None and row.find_parent("td") is cell:
                first = row.find("td")
                label = clean(first.get_text(" ")).rstrip(":") if first else ""
                group = label.split(" - ", 1)[1].strip() if " - " in label else None
            initiators.append({"cam": cam, "leg": leg, "idm": idm,
                               "name": clean(link.get_text(" ")), "group": group})
        if initiators:
            initiative_type = "parliament"

    stage_cell = cells.get("stadiu")
    stage = clean(stage_cell.get_text(" ")) if stage_cell is not None else None
    law = _LAW.search(stage or "")
    registered = dotted_date(text("- camera deputaților") or text("- camera deputaţilor") or "")
    urgent = text("procedura de urgenta")
    summary = text("obiect de reglementare")
    return {
        "registered": registered,
        "initiative_type": initiative_type,
        "initiators": initiators,
        "character": text("caracter"),
        "urgent": None if urgent is None else urgent.lower().startswith("da"),
        "stage": stage[:300] if stage else None,
        "law": f"Legea {law.group(1)}" if law else None,
        "summary": summary[:1500] if summary else None,
        "vote_ids": sorted({int(m) for m in _IDV.findall(html)}),
    }


# ---- vote --------------------------------------------------------------------

def parse_vote(html: str) -> dict[str, Any]:
    soup = _soup(html)
    date_link = soup.find("a", href=re.compile(r"evot2015\.data\?dat=\d{8}"))
    date = None
    if date_link is not None:
        raw = re.search(r"dat=(\d{4})(\d{2})(\d{2})", date_link["href"])
        date = f"{raw.group(1)}-{raw.group(2)}-{raw.group(3)}"
    cells = _labelled_cells(soup)
    subject_cell = cells.get("subiect vot")
    subject = None
    bill_idp = None
    if subject_cell is not None:
        bold = subject_cell.find("b")
        subject = clean(bold.get_text(" ")) if bold else clean(subject_cell.get_text(" "))[:120]
        bill_link = subject_cell.find("a", href=_IDP)
        if bill_link is not None:
            bill_idp = int(_IDP.search(bill_link["href"]).group(1))
    session = clean(cells["sedinta"].get_text(" ")) if "sedinta" in cells else ""

    votes = []
    for row in soup.find_all("tr"):
        link = row.find("a", href=_PROFILE_LINK)
        tds = row.find_all("td", recursive=False)
        if link is None or len(tds) < 4:
            continue
        cam, leg, idm = _profile_ids(link["href"])
        option = clean(tds[3].get_text(" ")).upper()
        votes.append({"cam": cam, "leg": leg, "idm": idm, "name": clean(link.get_text(" ")),
                      "group": clean(tds[2].get_text(" ")) or None,
                      "option": VOTE_OPTIONS.get(option, "not_voting")})
    return {"date": date, "subject": subject, "bill_idp": bill_idp, "session": session, "votes": votes}


# ---- profile -----------------------------------------------------------------

def parse_profile(html: str) -> dict[str, Any]:
    soup = _soup(html)
    heading = soup.find("h1", class_=re.compile("mp-profile-name"))
    photo_box = soup.find(class_=re.compile("mp-profile-photo"))
    photo = photo_box.find("img") if photo_box else None
    photo_url = photo["src"] if photo is not None and photo.get("src") else None
    if photo_url and photo_url.startswith("/"):
        photo_url = BASE + photo_url
    page_text = clean(soup.get_text(" "))
    birth = re.search(r"\bn\.\s+(\d{1,2}\s+\w+\s+\d{4})", page_text)
    validated = re.search(r"data validării:\s*(\d{1,2}\s+\w+\s+\d{4})", page_text)
    ended = re.search(r"(?:încetarea|încetare)[^:]{0,40}:\s*(\d{1,2}\s+\w+\s+\d{4})", page_text)

    parties = []
    seen = set()
    for link in soup.find_all("a", href=_PARTY_LINK):
        party_id = int(_PARTY_LINK.search(link["href"]).group(1))
        cell = link.find_parent("td") or link.parent
        after = clean(cell.get_text(" ")).replace(clean(link.get_text(" ")), "", 1)
        since = re.search(r"\bdin\s+([a-zăâî]+\.?\s+\d{4})", after)
        until = re.search(r"până în\s+([a-zăâî]+\.?\s+\d{4})", after)
        key = (party_id, after)
        if key in seen:
            continue
        seen.add(key)
        row = link.find_parent("tr")
        logo = row.find("img") if row is not None else None
        logo_url = logo["src"] if logo is not None and logo.get("src") else None
        if logo_url and logo_url.startswith("/"):
            logo_url = BASE + logo_url
        parties.append({
            "cdep_id": party_id,
            "name": clean(link.get_text(" ")),
            "from": month_year(since.group(1)) if since else None,
            "to": month_year(until.group(1)) if until else None,
            "logo_url": logo_url,
        })
    return {
        "name": clean(heading.get_text(" ")) if heading else None,
        "birth_date": day_month_year(birth.group(1)) if birth else None,
        "mandate_start": day_month_year(validated.group(1)) if validated else None,
        "mandate_end": day_month_year(ended.group(1)) if ended else None,
        "photo_url": photo_url,
        "parties": parties,
    }


# ---- crawl -------------------------------------------------------------------

def _short_title(title: str, limit: int = 70) -> str:
    title = re.sub(r"^(Proiect(ul)? de Lege|Propunere(a)? legislativă)\s+(pentru|privind)?\s*", "", title, flags=re.I)
    title = title[0].upper() + title[1:] if title else title
    return title if len(title) <= limit else title[: limit - 1].rstrip() + "…"


def _evidence(doc: Document, doc_type: str) -> list[dict]:
    return [{"url": doc.url, "doc_type": doc_type, "retrieved_at": doc.retrieved_at, "document_id": doc.id}]


def is_party(party: dict) -> bool:
    return party["cdep_id"] not in NOT_A_PARTY_IDS and not party["name"].lower().startswith("grupul parlamentar")


class _People:
    """Resolves cdep.ro profile ids to person nodes.

    Deputies: OpenSanctions links each person to their cdep.ro ids. Senators: cdep.ro has no
    shared id with the Senate dataset, so they are matched by exact name (only unique names).
    """

    def __init__(self, known: dict[str, str], senators_by_name: dict[str, str]):
        self.known = dict(known)
        self.senators_by_name = senators_by_name
        self.nodes: dict[str, dict] = {}
        self.keys: dict[str, tuple[str, str, str]] = {}
        self.unresolved = 0
        self.by_name = 0

    def get(self, cam: str, leg: str, idm: str, name: str) -> str:
        key = cdep_key(cam, leg, idm)
        if key not in self.known and cam == "1" and name:
            match = self.senators_by_name.get(name_key(name))
            if match:
                self.known[key] = match
                self.by_name += 1
        node_id = self.known.get(key)
        if node_id is None:
            node_id = f"person:cdep-{cam}-{leg}-{idm}"
        if node_id not in self.nodes:
            if key not in self.known:
                self.unresolved += 1
            self.nodes[node_id] = {"id": node_id, "type": "Person", "label": display_name(name),
                                   "properties": {"is_public_figure": True}}
        self.keys[key] = (cam, leg, idm)
        return node_id


class _NodeView(dict):
    """New nodes go into ``nodes``; people are looked up in ``people`` (so a CV can add to a person)."""

    def __init__(self, nodes: dict, people: dict):
        super().__init__()
        self.nodes, self.people = nodes, people

    def get(self, key, default=None):
        return self.people.get(key) or self.nodes.get(key, default)

    def setdefault(self, key, default=None):
        return self.nodes.setdefault(key, default)


def _memberships(person: str, profile: dict, leg: str, doc: Document) -> list[dict]:
    """Dated party memberships from one legislature's profile (SPEC.md, section 3.2)."""
    edges = []
    mandate_start = profile.get("mandate_start")
    mandate_end = profile.get("mandate_end") or LEGISLATURE_END.get(leg)
    for party in profile["parties"]:
        if not is_party(party):
            continue
        edge = {"type": "MEMBER_OF", "source": person, "target": f"party:cdep-{party['cdep_id']}",
                "evidence": _evidence(doc, "cdep_profile")}
        start = party["from"] or mandate_start
        if start:
            edge["valid_from"] = start
        if not party["from"]:
            edge["evidence"][0]["note"] = "start date is the mandate start; membership may be older"
        if party["to"]:
            edge["valid_to"] = party["to"]
        elif mandate_end:
            # Still a member when the legislature ended; what happened next is not on this page.
            edge["end_reason"] = "unknown"
            edge["last_seen"] = mandate_end
        if edge.get("valid_from") and edge.get("valid_to") and edge["valid_from"][:7] > edge["valid_to"][:7]:
            continue
        edges.append(edge)
    return edges


def _letters(text: str) -> str:
    return re.sub(r"[^A-Z]", "", slug(text).upper().replace("-", " ").replace(" ", ""))


def _initials(name: str) -> str:
    """Initials of the capitalized words: 'Alianța pentru Unirea Românilor' -> 'AUR'."""
    return "".join(w[0] for w in clean(name).split() if w[:1].isupper())


def _label_matches(label: str, party_name: str) -> bool:
    letters = _letters(label)
    initials = re.sub(r"[^A-Z]", "", slug(_initials(party_name)).upper())
    return bool(letters) and (letters == initials or letters in _letters(party_name))


def infer_group_parties(edges: list[dict], party_names: dict[str, str],
                        min_share: float = 0.9, min_count: int = 50) -> dict[str, str]:
    """Which party a parliamentary group label ("PSD") stands for: group label -> party node id.

    cdep.ro writes the group on votes and initiatives but never maps it to a party. For each
    vote or initiative, take the party the person belonged to on that day; a label maps to a
    party only if nearly all its uses agree (min_share), it is used often (min_count), and the
    label fits the party's name (initials or letters). Groups of several parties ("Minoritati"),
    independents and alliance groups stay unlinked.
    """
    memberships: dict[str, list[Edge]] = {}
    for raw in edges:
        if raw["type"] == "MEMBER_OF":
            edge = Edge.from_dict(raw)
            memberships.setdefault(edge.source, []).append(edge)
    counts: dict[str, dict[str, int]] = {}
    for raw in edges:
        group = (raw.get("properties") or {}).get("group")
        if raw["type"] not in ("VOTED", "INITIATED") or not group or not raw.get("valid_from"):
            continue
        for membership in memberships.get(raw["source"], []):
            if membership.active_at(raw["valid_from"]):
                party_counts = counts.setdefault(group, {})
                party_counts[membership.target] = party_counts.get(membership.target, 0) + 1
    result = {}
    for group, party_counts in counts.items():
        party, top = max(party_counts.items(), key=lambda kv: kv[1])
        total = sum(party_counts.values())
        if top / total >= min_share and total >= min_count and _label_matches(group, party_names.get(party, "")):
            result[group] = party
    return result


def crawl(
    fetcher: Fetcher,
    known_people: dict[str, str] | None = None,
    senators_by_name: dict[str, str] | None = None,
    terms: Iterable[str] = DEFAULT_TERMS,
    since: int = 2021,
    limit: int | None = None,
    profiles: bool = True,
    log: Callable[[str], None] = lambda msg: print(msg, file=sys.stderr),
    tax_overrides: dict[str, dict[str, str]] | None = None,
    background: bool = True,
) -> dict:
    people = _People(known_people or {}, senators_by_name or {})
    nodes: dict[str, dict] = {k: institution_node(k) for k in (GOVERNMENT_ID, CHAMBER_ID)}
    edges: list[dict] = []

    found: dict[int, dict] = {}
    for term in terms:
        doc = fetcher.get(SEARCH_URL, data={"sir": term})
        rows = parse_search(doc.text())
        log(f"search {term!r}: {len(rows)} bills")
        for row in rows:
            year = int((row["registered"] or "0")[:4])
            if year >= since:
                found.setdefault(row["idp"], row)
    bills = sorted(found.values(), key=lambda r: r["registered"] or "")
    if limit:
        bills = bills[-limit:]
    log(f"{len(bills)} bills registered since {since}")

    vote_ids: dict[int, int] = {}
    for i, row in enumerate(bills, 1):
        doc = fetcher.get(BILL_URL.format(idp=row["idp"]))
        bill = parse_bill(doc.text())
        bill_id = f"bill:cdep-{row['idp']}"
        registered = bill["registered"] or row["registered"]
        props = {
            "number": row["number"], "title": row["title"], "registered": registered,
            "initiative_type": bill["initiative_type"], "character": bill["character"],
            "urgent": bill["urgent"], "stage": bill["stage"] or row["stage"],
            "law": bill["law"] or row["law"], "law_date": row["law_date"],
            "summary": bill["summary"], "topic": "fiscal", "cdep_idp": row["idp"],
        }
        annotate_tax_direction(props, tax_overrides)
        annotate_tax_sectors(props, tax_overrides)
        annotate_tax_rates(props)
        nodes[bill_id] = {"id": bill_id, "type": "Bill", "label": f"{row['number']} {_short_title(row['title'])}",
                          "properties": {k: v for k, v in props.items() if v is not None}}
        event = {"valid_from": registered, "valid_to": registered} if registered else {}
        if bill["initiative_type"] == "government":
            edges.append({"type": "INITIATED", "source": GOVERNMENT_ID, "target": bill_id, **event,
                          "evidence": _evidence(doc, "cdep_bill")})
        for who in bill["initiators"]:
            person = people.get(who["cam"], who["leg"], who["idm"], who["name"])
            edges.append({"type": "INITIATED", "source": person, "target": bill_id, **event,
                          "properties": {"group": who["group"]} if who["group"] else {},
                          "evidence": _evidence(doc, "cdep_bill")})
        for idv in bill["vote_ids"]:
            vote_ids.setdefault(idv, row["idp"])
        if i % 25 == 0:
            log(f"  bills {i}/{len(bills)}")
    log(f"{len(vote_ids)} recorded votes")

    for i, (idv, idp) in enumerate(sorted(vote_ids.items()), 1):
        doc = fetcher.get(VOTE_URL.format(idv=idv))
        vote = parse_vote(doc.text())
        bill_id = f"bill:cdep-{vote['bill_idp'] or idp}"
        if bill_id not in nodes or not vote["date"]:
            continue
        for v in vote["votes"]:
            person = people.get(v["cam"], v["leg"], v["idm"], v["name"])
            props = {"option": v["option"], "vote_id": str(idv), "subject": vote["subject"],
                     "group": v["group"], "chamber": "deputies" if v["cam"] == "2" else "senate"}
            edges.append({"id": f"e:vote:{idv}:{person}", "type": "VOTED", "source": person, "target": bill_id,
                          "valid_from": vote["date"], "valid_to": vote["date"],
                          "properties": {k: x for k, x in props.items() if x is not None},
                          "evidence": _evidence(doc, "cdep_vote")})
        if i % 25 == 0:
            log(f"  votes {i}/{len(vote_ids)}")

    if profiles:
        keys = sorted(people.keys.values())
        log(f"{len(keys)} profiles")
        extras: dict[str, int] = {}
        for i, (cam, leg, idm) in enumerate(keys, 1):
            doc = fetcher.get(PROFILE_URL.format(idm=idm, cam=cam, leg=leg))
            profile = parse_profile(doc.text())
            person = people.get(cam, leg, idm, profile["name"] or "")
            if profile["name"]:
                people.nodes[person]["label"] = display_name(profile["name"])
            if profile["birth_date"]:
                people.nodes[person]["properties"]["birth_date"] = profile["birth_date"]
            if profile["photo_url"]:  # profiles are visited oldest legislature first: the newest photo wins
                people.nodes[person]["properties"]["photo_url"] = profile["photo_url"]
                people.nodes[person]["properties"]["photo_credit"] = "Camera Deputaților (cdep.ro)"
            # OpenSanctions already gives the terms of matched people; add the mandate for the rest.
            if person.startswith("person:cdep-") and profile["mandate_start"]:
                chamber = SENATE_ID if cam == "1" else CHAMBER_ID
                nodes.setdefault(chamber, institution_node(chamber))
                role = {"type": "HOLDS_ROLE", "source": person, "target": chamber,
                        "valid_from": profile["mandate_start"],
                        "properties": {"role": "senator" if cam == "1" else "deputat"},
                        "evidence": _evidence(doc, "cdep_profile")}
                end = profile["mandate_end"] or LEGISLATURE_END.get(leg)
                if profile["mandate_end"]:
                    role["valid_to"] = profile["mandate_end"]
                elif end:
                    role.update(end_reason="unknown", last_seen=end)
                edges.append(role)
            for party in profile["parties"]:
                if is_party(party):
                    node = nodes.setdefault(f"party:cdep-{party['cdep_id']}", {
                        "id": f"party:cdep-{party['cdep_id']}", "type": "Party", "label": party["name"],
                        "properties": {"cdep_id": party["cdep_id"]}})
                    if party["logo_url"]:  # newest legislature last: its logo wins
                        node["properties"]["logo_url"] = party["logo_url"]
                        node["properties"]["logo_credit"] = "Camera Deputaților (cdep.ro)"
            edges += _memberships(person, profile, leg, doc)
            profile_extras(person, PROFILE_URL.format(idm=idm, cam=cam, leg=leg), cam, leg, doc, profile,
                           fetcher, _NodeView(nodes, people.nodes),
                           edges, LEGISLATURE_END.get(leg), background=background, stats=extras)
            if i % 50 == 0:
                log(f"  profiles {i}/{len(keys)}")

    if profiles:
        log("from profiles, CVs and declarations: " + ", ".join(f"{k} {v}" for k, v in sorted(extras.items())))
    party_names = {k: n["label"] for k, n in nodes.items() if n["type"] == "Party"}
    labels = infer_group_parties(edges, party_names)
    for group, party in sorted(labels.items(), key=lambda kv: len(kv[0])):
        props = nodes[party]["properties"]
        props.setdefault("abbreviation", group)
        aliases = nodes[party].setdefault("aliases", [])
        if group not in aliases:
            aliases.append(group)
    log(f"group labels linked to parties: {', '.join(sorted(labels)) or 'none'}")

    log(f"people: {len(people.nodes)} ({people.by_name} senators matched by name, "
        f"{people.unresolved} not matched to OpenSanctions)")
    return {"nodes": [*nodes.values(), *people.nodes.values()], "edges": edges}
