"""Who decides taxation? A first summary of the cdep.ro tax bills in the graph.

Usage:  python scripts/taxation_report.py [--db data/graph.db] [--out exports/taxation-vault/Who decides taxation.md]

People, bills and institutions are written as Obsidian [[links]] to the notes made by
`conngraph export obsidian`, so the report can sit in the vault and be clicked through.
"""

from __future__ import annotations

import argparse
import io
import re
import statistics
import sys
from collections import Counter, defaultdict
from datetime import date

from conngraph import GraphStore, Registry
from pathlib import Path

from conngraph.export import charts
from conngraph.export.obsidian import CHART_FOLDER, file_names, link_index, make_linker

LAW = charts.Segment("law", "became law", charts.BLUE)
NOT_LAW = charts.Segment("other", "not (yet) law", charts.CONTEXT)
from conngraph.sources.common import GOVERNMENT_ID


def _days(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="data/graph.db")
    parser.add_argument("--schema", default="schema")
    parser.add_argument("--top", type=int, default=15)
    parser.add_argument("--out", help="write the report to this file (default: print it)")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    buffer = io.StringIO()
    code = report(args, buffer)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(buffer.getvalue())
        print(f"wrote {args.out}")
    else:
        sys.stdout.write(buffer.getvalue())
    return code


def report(args: argparse.Namespace, out: io.StringIO) -> int:
    def print(*parts: str) -> None:  # noqa: A001 - the report is built with print-style calls
        out.write(" ".join(str(p) for p in parts) + "\n")

    with GraphStore(args.db, Registry.load(args.schema)) as store:
        all_nodes = list(store.iter_nodes())
        names = file_names(all_nodes)
        link_value = make_linker(store, link_index(all_nodes, names))
        nodes_by_id = {}

        chart_dir = Path(args.out).parent / CHART_FOLDER if args.out else None

        def chart(name: str, svg: str) -> None:
            """Write the chart into the vault and embed it (only when writing into a vault)."""
            if chart_dir is None:
                return
            chart_dir.mkdir(parents=True, exist_ok=True)
            (chart_dir / name).write_text(svg, encoding="utf-8")
            print(f"![[{name}]]\n")

        def group(name: str, in_table: bool = True) -> str:
            return link_value("VOTED", "group", name, in_table)

        def link(node_id: str) -> str:
            """An Obsidian link that also works inside a table (the alias pipe is escaped)."""
            if node_id not in names:
                return node_id
            node = nodes_by_id.get(node_id) or store.get_node(node_id)
            nodes_by_id[node_id] = node
            text = node.properties.get("number", node.label) if node.type == "Bill" else node.label
            if names[node_id] == text:
                return f"[[{text}]]"
            return f"[[{names[node_id]}\\|{text}]]"

        def about(bill_id: str, limit: int = 70) -> str:
            title = re.sub(r"^(Proiect(ul)? de Lege|Propunere(a)? legislativă)\s+(pentru|privind)?\s*", "",
                           bills[bill_id].properties.get("title", ""), flags=re.I)
            title = title[:1].upper() + title[1:]
            return title if len(title) <= limit else title[: limit - 1].rstrip() + "…"

        bills = {n.id: n for n in store.iter_nodes(["Bill"])}
        people = {n.id: n for n in store.iter_nodes(["Person"])}
        initiated = list(store.iter_edges(types=["INITIATED"]))
        votes = list(store.iter_edges(types=["VOTED"]))
        if not bills:
            print("No bills in the database. Run: conngraph fetch cdep")
            return 1

        print(f"# Who decides taxation: {len(bills)} tax bills in the Chamber of Deputies\n")

        print("Links go to the notes in this vault; every note links to its sources on cdep.ro.\n")
        print("## Who proposes, and who gets laws passed\n")
        print("| initiator | bills | became law | success rate |")
        print("|---|---|---|---|")
        by_type: dict[str, list] = defaultdict(list)
        for bill in bills.values():
            by_type[bill.properties.get("initiative_type", "other")].append(bill)
        for kind, items in sorted(by_type.items(), key=lambda kv: -len(kv[1])):
            laws = sum(1 for b in items if b.properties.get("law"))
            who = link(GOVERNMENT_ID) if kind == "government" else "MPs (parliament)" if kind == "parliament" else kind
            print(f"| {who} | {len(items)} | {laws} | {laws / len(items):.0%} |")

        kinds = [("government", "Government"), ("parliament", "MPs")]
        print()
        chart("taxation-initiators.svg", charts.stacked_bars(
            [(name, {"law": sum(1 for b in by_type.get(k, []) if b.properties.get("law")),
                     "other": sum(1 for b in by_type.get(k, []) if not b.properties.get("law"))})
             for k, name in kinds],
            [LAW, NOT_LAW], title="Who gets tax bills passed",
            subtitle="Tax bills registered in the Chamber since 2021 · number = share that became law",
            tip="law", percent=True))
        years = sorted({(b.properties.get("registered") or "")[:4] for b in bills.values()} - {""})
        chart("taxation-bills-per-year.svg", charts.stacked_columns(
            years,
            [(charts.Segment("government", "Government", charts.BLUE),
              [sum(1 for b in by_type.get("government", []) if b.properties.get("registered", "").startswith(y)) for y in years]),
             (charts.Segment("parliament", "MPs", charts.ORANGE),
              [sum(1 for b in by_type.get("parliament", []) if b.properties.get("registered", "").startswith(y)) for y in years])],
            title="Tax bills registered per year, by initiator",
            subtitle="Chamber of Deputies · the last year is not over yet"))

        ordinances = [b for b in by_type.get("government", [])
                      if re.search(r"Ordonan", b.properties.get("title", ""))]
        lags = [_days(b.properties["registered"], b.properties["law_date"]) for b in ordinances
                if b.properties.get("registered") and b.properties.get("law_date")]
        print(f"\n{len(ordinances)} of the Government's bills approve an ordinance it had already adopted "
              f"(the measure applies immediately; Parliament only confirms it later).")
        if lags:
            print(f"For those that became law, Parliament took a median of {statistics.median(lags):.0f} days "
                  f"from registration to the law (longest: {max(lags)} days).")

        print("\n### Government tax bills that became law\n")
        print("| bill | about | law | days in Parliament |")
        print("|---|---|---|---|")
        passed_gov = [b for b in by_type.get("government", []) if b.properties.get("law")]
        for b in sorted(passed_gov, key=lambda b: b.properties.get("law_date") or ""):
            p = b.properties
            days = _days(p["registered"], p["law_date"]) if p.get("registered") and p.get("law_date") else ""
            print(f"| {link(b.id)} | {about(b.id)} | {p['law']} ({p.get('law_date', '')}) | {days} |")

        print("\n## Most active MPs proposing tax changes\n")
        per_person: Counter = Counter()
        groups: dict[str, Counter] = defaultdict(Counter)
        passed: Counter = Counter()
        for e in initiated:
            if e.source.startswith("person:"):
                per_person[e.source] += 1
                if e.properties.get("group"):
                    groups[e.source][e.properties["group"]] += 1
                if bills.get(e.target) and bills[e.target].properties.get("law"):
                    passed[e.source] += 1
        print("| MP | group(s) when proposing | bills | became law |")
        print("|---|---|---|---|")
        for pid, n in per_person.most_common(args.top):
            label = link(pid)
            grp = ", ".join(group(g) for g, _ in groups[pid].most_common())
            print(f"| {label} | {grp} | {n} | {passed[pid]} |")

        top = per_person.most_common(args.top)
        print()
        chart("taxation-top-mps.svg", charts.stacked_bars(
            [((people[pid].label if pid in people else pid), {"law": passed[pid], "other": n - passed[pid]})
             for pid, n in top],
            [LAW, NOT_LAW], title=f"The {len(top)} MPs who proposed the most tax bills",
            subtitle="Bills each MP initiated or co-signed · number = total bills"))

        group_bills: Counter = Counter()
        for bill_id in {e.target for e in initiated if e.source.startswith("person:")}:
            for g in {e.properties.get("group") for e in initiated
                      if e.target == bill_id and e.properties.get("group")}:
                group_bills[g] += 1
        print("\nBills co-signed by at least one MP of each group: "
              + ", ".join(f"{group(g, False)} {n}" for g, n in group_bills.most_common()))

        print("\n## How the groups vote on tax bills (final votes in the Chamber)\n")
        finals = [v for v in votes if (v.properties.get("subject") or "").lower().startswith("vot final")]
        print(f"{len({v.properties['vote_id'] for v in finals})} final votes, {len(finals)} individual votes.\n")
        tally: dict[str, Counter] = defaultdict(Counter)
        for v in finals:
            tally[v.properties.get("group") or "?"][v.properties["option"]] += 1
        main_groups = sorted((kv for kv in tally.items() if sum(kv[1].values()) >= 100),
                             key=lambda kv: -kv[1]["for"] / sum(kv[1].values()))
        chart("taxation-group-votes.svg", charts.stacked_bars(
            [(g, dict(c)) for g, c in main_groups], charts.vote_segments(),
            title="How the groups vote on tax bills",
            subtitle="Final votes in the Chamber since 2021, groups with 100+ votes · number = share 'for'",
            tip="for", percent=True))
        print("| group | for | against | abstain | not voting | share 'for' |")
        print("|---|---|---|---|---|---|")
        for g, c in sorted(tally.items(), key=lambda kv: -sum(kv[1].values())):
            total = sum(c.values())
            print(f"| {group(g)} | {c['for']} | {c['against']} | {c['abstain']} | {c['not_voting']} | {c['for'] / total:.0%} |")

        # Rebels: voted against the majority of their own group on a final vote.
        by_vote: dict[tuple, list] = defaultdict(list)
        for v in finals:
            by_vote[(v.properties["vote_id"], v.properties.get("group"))].append(v)
        rebels: Counter = Counter()
        for (_, group), members in by_vote.items():
            options = Counter(m.properties["option"] for m in members if m.properties["option"] != "not_voting")
            if not options or group in (None, "Neafil."):
                continue
            majority, count = options.most_common(1)[0]
            if count / sum(options.values()) < 0.6:
                continue
            for m in members:
                if m.properties["option"] not in (majority, "not_voting"):
                    rebels[m.source] += 1
        print("\n## Who breaks with their own group most often (final votes)\n")
        print("| MP | times |")
        print("|---|---|")
        for pid, n in rebels.most_common(10):
            print(f"| {link(pid)} | {n} |")

        contested = []
        for vote_id in {v.properties["vote_id"] for v in finals}:
            members = [v for v in finals if v.properties["vote_id"] == vote_id]
            c = Counter(m.properties["option"] for m in members)
            if c["for"] and c["against"]:
                contested.append((c["against"] / (c["for"] + c["against"]), vote_id, members[0], c))
        print("\n## Most contested final votes\n")
        print("| date | bill | about | for | against | abstain |")
        print("|---|---|---|---|---|---|")
        for _, vote_id, v, c in sorted(contested, key=lambda x: -x[0])[:10]:
            print(f"| {v.valid_from} | {link(v.target)} | {about(v.target)} | {c['for']} | {c['against']} | {c['abstain']} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
