"""Write the groups into an Obsidian vault: one overview note and one note per group."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from ..analysis.groups import LENSES, TIES, Group, analyse, cross_party_ties, describe
from ..store import GraphStore
from .obsidian import file_names

LENS_TEXT = {
    "personal": "family, birthplace (same village or commune), schoolmates, companies and associations",
    "work": "committees, delegations, friendship groups and bills signed together",
    "all": "every kind of tie: personal and work",
}


def write_groups(store: GraphStore, vault: str | Path, lens: str = "personal", at: str | None = None,
                 seeds: int = 5, min_size: int = 3, top_ties: int = 30) -> tuple[int, Path]:
    """Return (number of groups, path of the overview note)."""
    vault = Path(vault)
    groups, ties, parties = analyse(store, lens, at, seeds=seeds, min_size=min_size)
    nodes = list(store.iter_nodes())
    names = file_names(nodes, store)
    labels = {n.id: n.label for n in nodes}
    party_ids = {}
    for n in nodes:
        if n.type == "Party":
            party_ids[n.properties.get("abbreviation") or n.label] = n.id

    def link(node_id: str, in_table: bool = True) -> str:
        if node_id not in names:
            return labels.get(node_id, node_id)
        name, label = names[node_id], labels.get(node_id, node_id)
        if name == label:
            return f"[[{name}]]"
        return f"[[{name}\\|{label}]]" if in_table else f"[[{name}|{label}]]"

    def party(abbr: str | None) -> str:
        if not abbr:
            return "—"
        if abbr not in party_ids:
            return abbr
        name = names.get(party_ids[abbr], abbr)
        return f"[[{abbr}]]" if name == abbr else f"[[{name}\\|{abbr}]]"

    def mix(counter: Counter) -> str:
        parts = [f"{party(p)} {n}" for p, n in counter.most_common() if p]
        if counter.get(None):
            parts.append(f"no party known {counter[None]}")
        return ", ".join(parts)

    folder = vault / "Group"
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob(f"{lens.capitalize()} group *.md"):
        old.unlink()
    title = f"Groups ({lens} ties)"
    lines = [f"# {title}", "",
             f"Groups found from **{LENS_TEXT[lens]}**" + (f", as of {at}" if at else "") + ".",
             "",
             "How: everything two people share (a village, a school in the same years, a company, an association, "
             "a committee, a family tie) becomes a tie between them. Kinds weigh differently "
             "(" + ", ".join(f"{k.replace('_', ' ')} {w:g}" for k, (w, l) in TIES.items() if l in LENSES[lens]) + "), "
             "and a thing shared by many people is split among them, so a big committee or university "
             "cannot glue everyone together. Groups are Louvain communities over these ties, run with "
             f"{seeds} seeds; **stability** is the share of a group's pairs that stay together in every run "
             "(low stability: the group's edges are soft). **Across parties** is 1 minus the share of the "
             "largest party: 0% means one party, 50% means a real mix.",
             "",
             f"{len(ties)} ties between {len({p for pair in ties for p in pair})} people; {len(groups)} groups of "
             f"{min_size} or more.", ""]
    if not groups:
        lines += ["*No groups: there are no ties of this kind yet. Run `conngraph fetch cdep` and "
                  "`conngraph fetch wikidata` first.*"]
    else:
        lines += ["| group | people | stability | across parties | parties | what binds them |",
                  "|---|---|---|---|---|---|"]
        for i, g in enumerate(groups, 1):
            note = f"{lens.capitalize()} group {i}"
            lines.append(f"| [[{note}]] | {len(g.members)} | {g.stability:.0%} | {g.cross_party:.0%} | "
                         f"{mix(g.parties)} | {describe(g).replace('|', '/')} |")
            _write_group(folder / f"{note}.md", note, lens, g, ties, parties, link, party, mix, title)
        cross = cross_party_ties(ties, parties, top_ties)
        if cross:
            lines += ["", "## Strongest ties across party lines", "",
                      "| person | party | person | party | weight | why |", "|---|---|---|---|---|---|"]
            for a, b, tie in cross:
                lines.append(f"| {link(a)} | {party(parties.get(a))} | {link(b)} | {party(parties.get(b))} | "
                             f"{tie.weight:.2f} | {'; '.join(tie.reasons[:3]).replace('|', '/')} |")
    path = vault / f"{title}.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(groups), path


def _write_group(path: Path, note: str, lens: str, g: Group, ties, parties, link, party, mix, overview: str) -> None:
    per_person: dict[str, Counter] = {m: Counter() for m in g.members}
    strength: Counter = Counter()
    members = set(g.members)
    for (a, b), tie in ties.items():
        if a in members and b in members:
            strength[a] += tie.weight
            strength[b] += tie.weight
            for r in tie.reasons:
                per_person[a][r] += 1
                per_person[b][r] += 1
    lines = ["---", "type: Group", "tags: [Group]", f"lens: {lens}", f"size: {len(g.members)}",
             f"stability: {g.stability:.2f}", f"cross_party: {g.cross_party:.2f}", "---", "",
             f"# {note}", "", f"Part of [[{overview}]]. {len(g.members)} people; stability {g.stability:.0%}; "
             f"across parties {g.cross_party:.0%}.", "", f"**Parties:** {mix(g.parties).replace(chr(92) + '|', '|')}", "",
             "**What binds them:**", ""]
    lines += [f"- {r} ({n} pairs)" for r, n in g.reasons.most_common(8)]
    lines += ["", "| person | party | tie strength in the group | ties |", "|---|---|---|---|"]
    for m in sorted(g.members, key=lambda m: -strength[m]):
        lines.append(f"| {link(m)} | {party(parties.get(m))} | {strength[m]:.2f} | "
                     f"{'; '.join(r for r, _ in per_person[m].most_common(3)).replace('|', '/')} |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
