"""Obsidian export: one note per node, connections as [[links]], so Obsidian's graph view
shows the network. Each connection line carries its dates and source.

Also writes .obsidian/graph.json so nodes are colored by type (colors from node_types.yaml).
Edge types with `style.summarize_at_target` (e.g. VOTED) appear on the target as a tally,
not as hundreds of lines.
"""

from __future__ import annotations

import json
import re
from datetime import date
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable, Iterable

import yaml

from ..models import Edge, Node, format_date
from ..store import GraphStore
from . import charts

_BAD_CHARS = re.compile(r'[\\/:*?"<>|#^\[\]]')
_LONG_PROPERTIES = ("summary", "dossier_summary")  # shown in the note body instead of the frontmatter
_WIKILINK = re.compile(r"\[\[([^\]|#]+)(?:\|([^\]]+))?\]\]")


def _base_name(label: str, node_id: str) -> str:
    """The label made safe for a file name. A long label keeps its ending "(…)", such as a
    committee's term "(2024–2028)", so names cut at the same length stay apart."""
    name = _BAD_CHARS.sub("-", label).strip(" .")
    if len(name) > 120:
        tail = re.search(r"\s*\([^()]{1,30}\)$", name)
        keep = tail.group(0) if tail else ""
        name = name[:120 - len(keep)].rstrip(" .,-") + ("…" if keep else "") + keep
    return name.rstrip(" .") or node_id


def file_names(nodes: list[Node], store: GraphStore | None = None) -> dict[str, str]:
    """A unique, filesystem-safe note name per node (Obsidian links resolve by name).

    Two nodes with the same label get a word a reader understands, never an id where avoidable:
    "Brașov (city)" and "Brașov (county)", a village by its county ("Valea Mare (Argeș)"), a person by
    birth year ("Ion Popescu (born 1970)"), a committee by its legislature. Pass the store so places
    can be named by their county (from LOCATED_IN).
    """
    county: dict[str, str] = {}
    if store is not None:
        labels = {n.id: n.label for n in nodes}
        kinds = {n.id: n.properties.get("kind") for n in nodes}
        for edge in store.iter_edges(types=["LOCATED_IN"]):
            if kinds.get(edge.target) == "county" and edge.target in labels:
                county.setdefault(edge.source, labels[edge.target])

    def qualifiers(node: Node) -> list[str]:
        props = node.properties
        found = []
        kind = props.get("kind")
        if isinstance(kind, str) and kind:
            found.append(kind.replace("_", " "))
        if node.id in county:
            found.append(county[node.id])
        if (born := str(props.get("birth_date") or "")[:4]).isdigit():
            found.append(f"born {born}")
        if props.get("legislature"):
            found.append(str(props["legislature"]))
        found.append(node.type.lower())
        return found

    bases = {node.id: _base_name(node.label, node.id) for node in nodes}
    by_base: dict[str, list[Node]] = defaultdict(list)
    for node in nodes:
        by_base[bases[node.id].lower()].append(node)
    names: dict[str, str] = {}
    used: set[str] = set()
    for node in nodes:
        base = bases[node.id]
        group = by_base[base.lower()]
        name = base
        if len(group) > 1:
            # The first qualifier that tells this group apart; else the id.
            name = f"{base} ({_BAD_CHARS.sub('-', node.id)})"
            others = {word for n in group if n is not node for word in qualifiers(n)}
            for word in qualifiers(node):
                if word not in others:
                    name = f"{base} ({_BAD_CHARS.sub('-', word)})"
                    break
        if name.lower() in used:
            name = f"{base} ({_BAD_CHARS.sub('-', node.id)})"
        used.add(name.lower())
        names[node.id] = name
    return names


def _period(edge: Edge) -> str | None:
    start = format_date(edge.valid_from, edge.from_precision)
    if edge.valid_to is not None:
        end = format_date(edge.valid_to, edge.to_precision)
        if edge.end_reason == "inferred":
            end = f"~{end} (inferred)"
        if end == start:
            return start
    elif edge.end_reason == "unknown":
        end = f"? (ended, last seen {format_date(edge.last_seen, edge.seen_precision)})"
    elif edge.last_seen:
        end = f"? (still so on {format_date(edge.last_seen, edge.seen_precision)})"
    else:
        end = "now"
    if start is None and end == "now":
        return None
    return f"{start or '?'} – {end}"


LinkValue = Callable[[str, str, Any, bool], str]


def link_index(nodes: list[Node], names: dict[str, str]) -> dict[str, dict[str, str]]:
    """node type -> {label, alias or abbreviation -> note name}, for values that name a node."""
    index: dict[str, dict[str, str]] = defaultdict(dict)
    for node in nodes:
        keys = [node.label, *node.aliases]
        if node.properties.get("abbreviation"):
            keys.append(node.properties["abbreviation"])
        for key in keys:
            index[node.type].setdefault(str(key), names[node.id])
    return index


def make_linker(store: GraphStore, index: dict[str, dict[str, str]]) -> LinkValue:
    """Returns link(edge_type, property, value, in_table): the value as an Obsidian link when the
    schema says the property names a node (`links_to`) and such a node exists; else the value."""
    def link(edge_type: str, prop: str, value: Any, in_table: bool = False) -> str:
        et = store.registry.edge_types.get(edge_type)
        spec = et.properties.get(prop) if et else None
        target = index.get(spec.links_to, {}).get(str(value)) if spec and spec.links_to else None
        if target is None:
            return str(value)
        if target == str(value):
            return f"[[{target}]]"
        return f"[[{target}\\|{value}]]" if in_table else f"[[{target}|{value}]]"
    return link


def _line(edge: Edge, arrow: str, other: str, link: LinkValue | None = None) -> str:
    label = edge.type if edge.subtype is None else f"{edge.type} ({edge.subtype})"
    parts = [f"**{label}** {arrow} [[{other}]]"]
    if (period := _period(edge)) is not None:
        parts.append(period)
    parts += [f"{k}: {link(edge.type, k, v, False) if link else v}"
              for k, v in edge.properties.items() if v is not None]
    if edge.confidence != "documented":
        parts.append(f"*{edge.confidence}*")
    parts += [f"[{e.doc_type}]({e.url})" for e in edge.evidence]
    return "- " + " · ".join(parts)


def _tallies(edges: list[Edge], per: str, by: list[str], link: LinkValue | None = None) -> list[str]:
    """One table per `per` value (e.g. per vote): rows = first `by` key, columns = second."""
    lines: list[str] = []
    groups: dict[str, list[Edge]] = defaultdict(list)
    for edge in edges:
        groups[str(edge.properties.get(per, ""))].append(edge)
    for key, members in sorted(groups.items(), key=lambda kv: (kv[1][0].valid_from or "", kv[0])):
        first = members[0]
        row_key, col_key = (by + [None, None])[:2]
        columns = sorted({str(e.properties.get(col_key, "")) for e in members}) if col_key else ["count"]
        counts: Counter = Counter()
        for e in members:
            counts[(str(e.properties.get(row_key, "—")), str(e.properties.get(col_key, "")) if col_key else "count")] += 1
        rows = sorted({r for r, _ in counts})
        title = " · ".join(str(x) for x in (first.type, format_date(first.valid_from, first.from_precision),
                                            first.properties.get("subject"), f"{per} {key}") if x)
        source = f"[{first.evidence[0].doc_type}]({first.evidence[0].url})" if first.evidence else ""
        lines += [f"**{title}** {source}", "",
                  f"| {row_key or ''} | " + " | ".join(columns) + " | total |",
                  "|---|" + "---|" * (len(columns) + 1)]
        for r in rows:
            cells = [counts[(r, c)] for c in columns]
            shown = link(first.type, row_key, r, True) if link and row_key else r
            lines.append(f"| {shown} | " + " | ".join(str(c or "") for c in cells) + f" | {sum(cells)} |")
        totals = [sum(counts[(r, c)] for r in rows) for c in columns]
        lines += [f"| **total** | " + " | ".join(str(t) for t in totals) + f" | {sum(totals)} |", ""]
    return lines


def _color_groups(store: GraphStore) -> list[dict[str, Any]]:
    groups = []
    for name, node_type in store.registry.node_types.items():
        color = str(node_type.style.get("color", "")).lstrip("#")
        if re.fullmatch(r"[0-9a-fA-F]{6}", color):
            groups.append({"query": f"tag:#{name}", "color": {"a": 1, "rgb": int(color, 16)}})
    return groups


def _write_settings(store: GraphStore, out_dir: Path) -> None:
    settings_dir = out_dir / ".obsidian"
    settings_dir.mkdir(parents=True, exist_ok=True)
    graph_file = settings_dir / "graph.json"
    settings: dict[str, Any] = {}
    if graph_file.exists():
        try:
            settings = json.loads(graph_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            settings = {}
    settings["colorGroups"] = _color_groups(store)
    graph_file.write_text(json.dumps(settings, indent=2), encoding="utf-8")


PHOTO_MODES = ("remote", "download", "none")
PHOTO_FOLDER = "_photos"


TAX_DIRECTION_TEXT = {
    "raises": "raises taxes", "lowers": "lowers taxes", "mixed": "raises some taxes, lowers others",
    "neutral": "no clear raise or cut (procedure, administration or unclear)",
    "unknown": "unknown (no summary yet)",
}


def _tax_direction_line(props: dict[str, Any]) -> str:
    """One line saying which way the bill goes, how that was decided, and on what words."""
    direction = props["tax_direction"]
    how = "set by hand" if props.get("tax_direction_method") == "manual" else "guessed from the summary below"
    basis = props.get("tax_direction_basis")
    return (f"**Tax direction:** {TAX_DIRECTION_TEXT.get(direction, direction)} *({how})*"
            + (f"  \n*Based on:* {basis}" if basis and props.get("tax_direction_method") != "manual"
               else f"  \n*Note:* {basis}" if basis and basis != "set by hand" else ""))


def _tax_sectors_line(props: dict[str, Any]) -> str:
    """Which sectors the bill touches, and the words that guess rests on."""
    from ..sources.tax_sector import SECTOR_LABELS

    names = ", ".join(SECTOR_LABELS.get(s, s) for s in props["tax_sectors"])
    basis = props.get("tax_sectors_basis")
    manual = basis == "set by hand"
    return (f"**Sectors:** {names} *({'set by hand' if manual else 'guessed from the summary below'})*"
            + (f"  \n*Based on:* {basis}" if basis and not manual else ""))


# Image properties shown at the top of a note: (url property, credit property).
IMAGE_PROPERTIES = (("photo_url", "photo_credit", "Photo"), ("logo_url", "logo_credit", "Logo"))
_HIDDEN_PROPERTIES = {p for url, credit, _ in IMAGE_PROPERTIES for p in (url, credit)}


def _photo_markdown(node: Node, mode: str, out_dir: Path, photo_cache: Path | None) -> list[str]:
    """The photo (person) or logo (party) at the top of a note.

    remote:   shown straight from the source site (nothing is downloaded).
    download: saved once into raw/photos (cached) and copied into the vault, for offline use.
    """
    url = credit = None
    kind = "Photo"
    for url_key, credit_key, kind_name in IMAGE_PROPERTIES:
        if node.properties.get(url_key):
            url, credit, kind = node.properties[url_key], node.properties.get(credit_key), kind_name
            break
    if not url or mode == "none":
        return []
    caption = [f"*{kind}: {credit}*", ""] if credit else [""]
    if mode == "remote":
        return [f"![{node.label}|180]({url})", *caption]
    from ..sources.fetch import Fetcher  # only needed when downloading

    suffix = Path(url.split("?")[0]).suffix.lower() or ".jpg"
    doc = Fetcher(photo_cache or Path("raw/photos")).get(url, suffix=suffix)
    target = out_dir / PHOTO_FOLDER / f"{_BAD_CHARS.sub('-', node.id).replace(':', '-')}{suffix}"
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists() or target.stat().st_size != doc.path.stat().st_size:
        target.write_bytes(doc.path.read_bytes())
    return [f"![[{target.name}|180]]", *caption]


CHART_FOLDER = "_charts"


def _chart_name(node: Node, kind: str) -> str:
    return f"{_BAD_CHARS.sub('-', node.id).replace(':', '-')}-{kind}.svg"


def _write_chart(out_dir: Path, name: str, svg: str) -> str:
    folder = out_dir / CHART_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(svg, encoding="utf-8")
    return f"![[{name}]]"


def _vote_charts(node: Node, edges: list[Edge], out_dir: Path) -> dict[str, str]:
    """vote_id -> embed of a chart: each group's split for / abstain / not voting / against."""
    embeds = {}
    by_vote: dict[str, list[Edge]] = defaultdict(list)
    for edge in edges:
        by_vote[str(edge.properties.get("vote_id", ""))].append(edge)
    for vote_id, members in by_vote.items():
        groups: dict[str, Counter] = defaultdict(Counter)
        for e in members:
            groups[str(e.properties.get("group") or "—")][e.properties.get("option")] += 1
        rows = sorted(groups.items(), key=lambda kv: -sum(kv[1].values()))
        overall = Counter(e.properties.get("option") for e in members)
        first = members[0]
        svg = charts.stacked_bars(
            [(g, dict(c)) for g, c in rows], charts.vote_segments(),
            title=f"Vote of {first.valid_from}: {first.properties.get('subject') or 'recorded vote'}",
            subtitle=(f"Share of each group's deputies · overall {overall['for']} for, {overall['against']} against, "
                      f"{overall['abstain']} abstain, {overall['not_voting']} not voting · number = share 'for'"),
            tip="for", percent=True)
        embeds[vote_id] = _write_chart(out_dir, _chart_name(node, f"vote-{vote_id}"), svg)
    return embeds


def _membership_chart(node: Node, edges: list[Edge], out_dir: Path) -> str | None:
    """How many members of this party appear in the data, month by month."""
    dated = [e for e in edges if e.valid_from]
    if len(dated) < 2:
        return None
    start = min(e.valid_from for e in dated)[:7]
    end = max((e.effective_to or "9999") for e in dated)
    end = min(end, date.today().isoformat())[:7]
    months = []
    year, month = int(start[:4]), int(start[5:7])
    while f"{year:04d}-{month:02d}" <= end:
        months.append(f"{year:04d}-{month:02d}")
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    if len(months) < 3:
        return None
    points = [(m, sum(1 for e in dated if e.active_at(f"{m}-15"))) for m in months]
    peak = max(v for _, v in points)
    if peak < 2:
        return None
    # Party history only comes from the profiles of recent legislatures: start where the data
    # does (a quarter of the peak), so the line does not show missing coverage as "few members".
    first = next(i for i, (_, v) in enumerate(points) if v >= peak / 4)
    points = points[first:]
    if len(points) < 3:
        return None
    svg = charts.line_chart(
        points, title=f"Members of Parliament in {node.label}, by month",
        subtitle=f"MPs in this data (deputies and senators on tax bills since 2021) · data from {points[0][0]}",
        year_ticks=True)
    return _write_chart(out_dir, _chart_name(node, "members"), svg)


def _person_vote_chart(node: Node, edges: list[Edge], out_dir: Path) -> str | None:
    counts = Counter(e.properties.get("option") for e in edges if e.type == "VOTED")
    if sum(counts.values()) < 2:
        return None
    svg = charts.split_bar(dict(counts), charts.vote_segments(),
                           title=f"Votes on tax bills: {sum(counts.values())} recorded votes")
    return _write_chart(out_dir, _chart_name(node, "votes"), svg)


def export_obsidian(
    store: GraphStore,
    out_dir: str | Path,
    layers: Iterable[str] | None = None,
    at: str | None = None,
    window: tuple[str, str] | None = None,
    types: Iterable[str] | None = None,
    exclude_types: Iterable[str] | None = None,
    photos: str = "remote",
    photo_cache: str | Path | None = None,
    with_charts: bool = True,
    only_connected: bool = False,
    no_dossiers: bool = False,
    around: str | None = None,
    through: Iterable[str] = ("Case", "Election"),
    news_index: str | Path | None = None,
) -> int:
    """Write one note per node.

    only_connected: only the nodes with a tie in this export, so a vault made from some layers holds
    nothing else. no_dossiers: leave out the ties of people with a dossier of their own. around: only the
    ties of this node, of its neighbours of the types in ``through``, and the researched ties of the people
    one step away (a person's vault).
    """
    if photos not in PHOTO_MODES:
        raise ValueError(f"photos must be one of {PHOTO_MODES}")
    out_dir = Path(out_dir)
    registry = store.registry
    nodes = list(store.iter_nodes())
    names = file_names(nodes, store)
    link = make_linker(store, link_index(nodes, names))

    lines: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    summarized: dict[str, dict[str, list[Edge]]] = defaultdict(lambda: defaultdict(list))
    outgoing: dict[str, list[Edge]] = defaultdict(list)
    incoming: dict[str, list[Edge]] = defaultdict(list)
    chosen = list(store.iter_edges(types=types, layers=layers, at=at, window=window, exclude_types=exclude_types))
    if no_dossiers:
        dossiers = {n.id for n in nodes if n.properties.get("dossier")}
        chosen = [e for e in chosen if e.source not in dossiers and e.target not in dossiers]
    if around:
        # A person's vault: their ties; all ties of neighbouring cases and elections; and, for the people
        # one step away, their hand-researched ties (cases layer) and their ties among what is already in.
        kinds = {n.id: n.type for n in nodes}
        near = {e.target if e.source == around else e.source for e in chosen if around in (e.source, e.target)}
        hubs = {around} | {n for n in near if kinds.get(n) in set(through)}
        first = [e for e in chosen if e.source in hubs or e.target in hubs]
        inside = {x for e in first for x in (e.source, e.target)}
        people = {n for n in inside if kinds.get(n) == "Person"} - {around}
        second = [e for e in chosen if e not in first and (e.source in people or e.target in people)
                  and (registry.edge_types[e.type].layer == "cases" or (e.source in inside and e.target in inside)
                       or kinds.get(e.target) in ("Place", "Organization") and e.source in people)]
        chosen = first + second
    for edge in chosen:
        outgoing[edge.source].append(edge)
        incoming[edge.target].append(edge)
        et = registry.edge_types[edge.type]
        forward = "→" if et.directed else "↔"
        backward = "←" if et.directed else "↔"
        lines[edge.source][et.layer].append(_line(edge, forward, names[edge.target], link))
        if et.style.get("summarize_at_target"):
            summarized[edge.target][edge.type].append(edge)
        else:
            lines[edge.target][et.layer].append(_line(edge, backward, names[edge.source], link))

    if only_connected:
        nodes = [n for n in nodes if n.id in outgoing or n.id in incoming]
    # [[Name]] links typed in summaries: point them at the page (file) of the node with that label, and
    # leave plain text where this vault has no such page.
    # When two pages share a label (Brașov the city and Brașov the county), a bare [[Brașov]] means the
    # town: counties are written "județul Brașov" in text.
    page_of: dict[str, str] = {}
    for n in sorted(nodes, key=lambda n: n.properties.get("kind") == "county"):
        page_of.setdefault(n.label, names[n.id])
        page_of.setdefault(names[n.id], names[n.id])

    press = None
    if news_index and Path(news_index).exists():
        from .press import PressSections
        site_names = {}
        sites_file = Path("data/news_sites.yaml")
        if sites_file.exists():
            site_names = {x["domain"]: x["name"] for x in yaml.safe_load(sites_file.read_text(encoding="utf-8"))["sites"]}
        press = PressSections(news_index, site_names)
    in_vault = {n.id for n in nodes}
    label_of = {n.id: n.label for n in store.iter_nodes(["Person"])}

    def person_link(node_id: str) -> str:
        # A link where this vault has the page, plain text where it has not.
        return f"[[{names[node_id]}]]" if node_id in in_vault else label_of.get(node_id, node_id)

    def relink(text: str) -> str:
        def one(m: re.Match) -> str:
            target, shown = m.group(1).strip(), (m.group(2) or m.group(1)).strip()
            page = page_of.get(target)
            if not page:
                return shown
            return f"[[{page}]]" if page == shown else f"[[{page}|{shown}]]"
        return _WIKILINK.sub(one, text)
    if press is not None:
        press.write_articles(out_dir, {n.id for n in nodes if n.type == "Person"}, label_of, person_link)
    for node in nodes:
        front: dict[str, Any] = {"id": node.id, "type": node.type, "tags": [node.type]}
        if node.aliases:
            front["aliases"] = node.aliases
        front.update({k: v for k, v in node.properties.items()
                      if v is not None and k not in _LONG_PROPERTIES and k not in _HIDDEN_PROPERTIES})
        body = ["---", yaml.safe_dump(front, allow_unicode=True, sort_keys=False).strip(), "---",
                "", f"# {node.label}", ""]
        body += _photo_markdown(node, photos, out_dir, Path(photo_cache) if photo_cache else None)
        if with_charts and node.type == "Party":
            members = [e for e in incoming.get(node.id, []) if e.type == "MEMBER_OF"]
            if (embed := _membership_chart(node, members, out_dir)):
                body += [embed, ""]
        if with_charts and node.type == "Person":
            if (embed := _person_vote_chart(node, outgoing.get(node.id, []), out_dir)):
                body += [embed, ""]
        if node.properties.get("tax_direction"):
            body += [_tax_direction_line(node.properties), ""]
        if node.properties.get("tax_sectors"):
            body += [_tax_sectors_line(node.properties), ""]
        if node.properties.get("tax_rates"):
            body += [f"**Percentages in the text:** {', '.join(node.properties['tax_rates'])}  \n"
                     f"*Based on:* {node.properties.get('tax_rates_basis', '')}", ""]
        for key in _LONG_PROPERTIES:
            # dossier_summary: research written for someone's dossier, shown only in that person's vault.
            if node.properties.get(key) and (key != "dossier_summary" or around):
                text = relink(str(node.properties[key]))
                body += ["\n".join(f"> {line}".rstrip() for line in text.splitlines()), ""]
        layers_here = lines.get(node.id, {})
        if layers_here:
            body += ["## Connections", ""]
            for layer in registry.layers:
                if layer in layers_here:
                    body += [f"### {layer}", *sorted(layers_here[layer]), ""]
        for edge_type, edges in summarized.get(node.id, {}).items():
            spec = registry.edge_types[edge_type].style["summarize_at_target"]
            body += [f"## {edge_type}", ""]
            if with_charts and edge_type == "VOTED":
                body += [*_vote_charts(node, edges, out_dir).values(), ""]
            body += _tallies(edges, spec.get("per", "id"), list(spec.get("by", [])), link)
        if not layers_here and node.id not in summarized:
            body.append("*No connections in this export.*")
        if press is not None and node.type == "Person":
            more = press.lines(node.id, person_link, node.label)
            if more:
                body += ["", *more]
        folder = out_dir / node.type
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{names[node.id]}.md").write_text("\n".join(body) + "\n", encoding="utf-8")
    if press is not None:
        press.close()
    _write_settings(store, out_dir)
    return len(nodes)
