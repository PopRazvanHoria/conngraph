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
# Diverging: cuts and raises at the poles, the two grays in between.
DIRECTION_SEGMENTS = [charts.Segment("lowers", "lowers taxes", charts.BLUE),
                      charts.Segment("mixed", "mixed", charts.MID),
                      charts.Segment("neutral", "no clear direction", charts.MID_LIGHT),
                      charts.Segment("raises", "raises taxes", charts.RED)]
SEGMENT_LABEL = {s.key: s.label for s in DIRECTION_SEGMENTS}
DIRECTION_WORD = {"lowers": "lowers", "raises": "raises", "mixed": "mixed", "neutral": "—", "unknown": "?"}
from conngraph.sources.common import GOVERNMENT_ID
from conngraph.sources.tax_sector import SECTOR_LABELS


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
        names = file_names(all_nodes, store)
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

        def direction(bill) -> str:
            return DIRECTION_WORD.get(bill.properties.get("tax_direction", "unknown"), "?")
        people = {n.id: n for n in store.iter_nodes(["Person"])}
        initiated = list(store.iter_edges(types=["INITIATED"]))
        votes = list(store.iter_edges(types=["VOTED"]))
        if not bills:
            print("No bills in the database. Run: conngraph fetch cdep")
            return 1

        print(f"# Who decides taxation: {len(bills)} tax bills in the Chamber of Deputies\n")

        print("Links go to the notes in this vault; every note links to its sources on cdep.ro.\n")
        glance_section(print, bills, link, about)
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
        print("| bill | about | taxes | sectors | law | days in Parliament |")
        print("|---|---|---|---|---|---|")
        passed_gov = [b for b in by_type.get("government", []) if b.properties.get("law")]
        for b in sorted(passed_gov, key=lambda b: b.properties.get("law_date") or ""):
            p = b.properties
            days = _days(p["registered"], p["law_date"]) if p.get("registered") and p.get("law_date") else ""
            print(f"| {link(b.id)} | {about(b.id)} | {direction(b)} | {_sectors(b)} | {p['law']} ({p.get('law_date', '')}) | {days} |")

        directions_section(print, chart, bills, by_type, initiated, votes, link, group, about, direction)
        sectors_section(print, chart, bills, votes, link, group, about, direction)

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
        laws_table(print, bills, link, about)
    return 0


def _sectors(bill) -> str:
    return ", ".join(SECTOR_LABELS.get(k, k) for k in bill.properties.get("tax_sectors") or ["general"])


def _pct(n: int, total: int) -> str:
    return f"{n} ({n / total:.0%})" if total else "0"


def glance_section(print, bills, link, about) -> None:
    """The headline numbers on raises, cuts and sectors, and how to read them on a bill note."""
    all_bills = list(bills.values())
    laws = [b for b in all_bills if b.properties.get("law")]
    print("## At a glance: do tax bills raise or lower taxes, and on what?\n")
    print("| | all tax bills | became law |")
    print("|---|---|---|")
    c_all, c_law = _direction_counts(all_bills), _direction_counts(laws)
    for seg in DIRECTION_SEGMENTS:
        print(f"| {seg.label} | {_pct(c_all[seg.key], len(all_bills))} | {_pct(c_law[seg.key], len(laws))} |")
    print(f"| **total** | {len(all_bills)} | {len(laws)} |")
    print()

    by_sector: dict[str, list] = defaultdict(list)
    for b in all_bills:
        for k in b.properties.get("tax_sectors") or ["general"]:
            by_sector[k].append(b)
    print("### Percentages by sector\n")
    print(f"*Share of bills* is out of all {len(all_bills)}; a bill can be in several sectors, so it adds up to "
          "more than 100%. The other percentages are out of the sector's own bills.\n")
    print("| sector | bills | share of bills | lower taxes | raise taxes | mixed | no clear direction | became law |")
    print("|---|---|---|---|---|---|---|---|")
    for k in sorted(by_sector, key=lambda k: (k == "general", -len(by_sector[k]))):
        items = by_sector[k]
        n, c = len(items), _direction_counts(items)
        cells = [c["lowers"], c["raises"], c["mixed"], c["neutral"],
                 sum(1 for b in items if b.properties.get("law"))]
        print(f"| {SECTOR_LABELS[k]} | {n} | {n / len(all_bills):.0%} | "
              + " | ".join(f"{x / n:.0%}" for x in cells) + " |")
    print()

    manual_dir = sum(1 for b in all_bills if b.properties.get("tax_direction_method") == "manual")
    manual_sec = sum(1 for b in all_bills if b.properties.get("tax_sectors_basis") == "set by hand")
    no_summary = sum(1 for b in all_bills if not b.properties.get("summary"))
    multi = sum(1 for b in all_bills if len(b.properties.get("tax_sectors") or []) > 1)
    print(f"**How sure is this?** Both are guesses from the words of each bill's title and summary on "
          f"cdep.ro, which states neither. {len(all_bills) - manual_dir} directions are keyword guesses and "
          f"{manual_dir} were set by hand; {manual_sec} sector lists were set by hand. {no_summary} bills have "
          f"no summary yet. {multi} bills touch more than one sector. The counts are bills, not money.\n")

    example = next((b for b in sorted(laws, key=lambda b: b.properties.get("law_date") or "", reverse=True)
                    if b.properties.get("tax_direction") in ("lowers", "raises")
                    and (b.properties.get("tax_sectors") or ["general"]) != ["general"]), None)
    if example:
        p = example.properties
        print(f"**How to read it on a bill.** Every bill note shows the guess and the words it rests on, "
              f"near the top. For example {link(example.id).replace(chr(92) + '|', '|')} ({about(example.id)}):\n")
        print(f"> **Tax direction:** {SEGMENT_LABEL.get(p['tax_direction'])}  ")
        print(f"> *Based on:* {p.get('tax_direction_basis', '')}  ")
        print(f"> **Sectors:** {_sectors(example)}  ")
        print(f"> *Based on:* {p.get('tax_sectors_basis', '')}\n")
    rated = sorted((b for b in all_bills if b.properties.get("tax_rates")),
                   key=lambda b: b.properties.get("registered") or "", reverse=True)
    print("### Bills that state a percentage\n")
    print(f"{len(rated)} of the {len(all_bills)} bills give a percentage in their title or summary; newest first. "
          "\"19% → 5%\" means the text gives both the old and the new rate. A single number can be a tax rate, "
          "but also a deduction or a ceiling: the last column quotes the text.\n")
    print("| bill | percentage | sector | direction | law | in the text |")
    print("|---|---|---|---|---|---|")
    for b in rated:
        p = b.properties
        quote = (p.get("tax_rates_basis") or "").replace("|", "\\|")
        print(f"| {link(b.id)} | {', '.join(p['tax_rates'])} | {_sectors(b)} | "
              f"{SEGMENT_LABEL.get(p.get('tax_direction'), 'no clear direction')} | {p.get('law') or '—'} | {quote} |")
    print()

    print("The full list of laws, with both guesses and their words, is at the end: "
          "[[#All tax bills that became law]].\n")


def laws_table(print, bills, link, about) -> None:
    """Every tax bill that became law, with its direction, sectors and the words behind both."""
    laws = sorted((b for b in bills.values() if b.properties.get("law")),
                  key=lambda b: b.properties.get("law_date") or "")
    print("\n## All tax bills that became law\n")
    c = _direction_counts(laws)
    print(f"{len(laws)} laws: " + ", ".join(f"{c[s.key]} {s.label}" for s in DIRECTION_SEGMENTS) + ". "
          "Oldest first. *Based on* quotes the words each guess rests on; \"set by hand\" marks a correction "
          "from `data/manual/tax_direction.yaml`.\n")
    print("| law | bill | proposed by | about | direction | percentage | sectors | based on |")
    print("|---|---|---|---|---|---|---|---|")
    for b in laws:
        p = b.properties
        who = "Government" if p.get("initiative_type") == "government" else "MPs"
        basis = " · ".join(x for x in (p.get("tax_direction_basis"), p.get("tax_sectors_basis")) if x)
        basis = basis.replace("|", "\\|")
        print(f"| {p['law']} ({p.get('law_date', '')}) | {link(b.id)} | {who} | {about(b.id, 60)} | "
              f"{SEGMENT_LABEL.get(p.get('tax_direction'), 'no clear direction')} | {', '.join(p.get('tax_rates') or []) or '—'} | {_sectors(b)} | {basis} |")


def _direction_counts(items) -> dict[str, int]:
    """Bills per direction, with "unknown" (no summary) counted with "no clear direction"."""
    counts = Counter(b.properties.get("tax_direction", "unknown") for b in items)
    counts["neutral"] += counts.pop("unknown", 0)
    return {s.key: counts.get(s.key, 0) for s in DIRECTION_SEGMENTS}


def directions_section(print, chart, bills, by_type, initiated, votes, link, group, about, direction) -> None:
    """Do the bills raise or lower taxes? By initiator, by outcome, by group, and in the votes."""
    all_bills = list(bills.values())
    manual = sum(1 for b in all_bills if b.properties.get("tax_direction_method") == "manual")
    print("\n## Do the bills raise or lower taxes?\n")
    print("cdep.ro does not say, so each bill's direction is **a guess from the words of its summary** "
          "(\"scutire\", \"cotă redusă\", \"deducere\" for a cut; \"majorarea accizei\", \"impozit "
          "suplimentar\", \"nedeductibil\" for a raise). Each bill note shows the words the guess rests on. "
          f"{manual} guesses were corrected by hand in `data/manual/tax_direction.yaml`; add a line there to "
          "correct another. A bill with no clear direction is mostly procedure (deadlines, ANAF powers, "
          "declarations) or has no summary yet. Count bills, not money: a small exemption and a large "
          "excise rise count the same.\n")
    kinds = [("government", "Government"), ("parliament", "MPs")]
    rows = []
    print("| proposed by | | lowers | mixed | no clear direction | raises | bills |")
    print("|---|---|---|---|---|---|---|")
    for kind, name in kinds:
        items = by_type.get(kind, [])
        for scope, chosen in (("all bills", items), ("became law", [b for b in items if b.properties.get("law")])):
            c = _direction_counts(chosen)
            rows.append((f"{name}, {scope}", c))
            print(f"| {name} | {scope} | {c['lowers']} | {c['mixed']} | {c['neutral']} | {c['raises']} | {len(chosen)} |")
    print()
    chart("taxation-direction.svg", charts.stacked_bars(
        rows, DIRECTION_SEGMENTS, title="Do the tax bills raise or lower taxes?",
        subtitle="Share of bills, guessed from each summary · number = share that lower taxes",
        tip="lowers", percent=True))

    laws = [b for b in all_bills if b.properties.get("law")]
    raised = [b for b in laws if b.properties.get("tax_direction") in ("raises", "mixed")]
    print("**What this misses.** The largest tax rises of these years are not here: packages such as "
          "Law 296/2023 and Law 141/2025 went through Parliament with the Government assuming "
          "responsibility, which does not show up in the Chamber's bill search (see SPEC.md, known gaps). "
          "And many Government bills only *approve an emergency ordinance* already in force; their summary "
          "says \"aprobarea Ordonanței de urgență nr. …\" without saying what the ordinance did, so they "
          "land in \"no clear direction\" even when the ordinance raised a tax."
          + ("" if raised else " In these data, no bill that became law clearly raises taxes.") + "\n")
    for wanted, heading in (("raises", "Laws that raise taxes"), ("mixed", "Laws that raise some taxes and lower others"),
                            ("lowers", "Laws that lower taxes")):
        chosen = sorted((b for b in laws if b.properties.get("tax_direction") == wanted),
                        key=lambda b: b.properties.get("law_date") or "")
        if not chosen:
            continue
        print(f"\n### {heading}\n")
        print("| bill | proposed by | about | law | based on |")
        print("|---|---|---|---|---|")
        for b in chosen:
            p = b.properties
            who = "Government" if p.get("initiative_type") == "government" else "MPs"
            basis = (p.get("tax_direction_basis") or "").replace("|", "\\|")
            print(f"| {link(b.id)} | {who} | {about(b.id)} | {p['law']} ({p.get('law_date', '')}) | {basis} |")

    print("\n### Which groups sign bills that cut or raise taxes\n")
    print("Bills co-signed by at least one MP of the group.\n")
    signed: dict[str, set] = defaultdict(set)
    for e in initiated:
        if e.source.startswith("person:") and e.properties.get("group") and e.target in bills:
            signed[e.properties["group"]].add(e.target)
    print("| group | lowers | mixed | no clear direction | raises | bills |")
    print("|---|---|---|---|---|---|")
    for g, ids in sorted(signed.items(), key=lambda kv: -len(kv[1])):
        c = _direction_counts(bills[i] for i in ids)
        print(f"| {group(g)} | {c['lowers']} | {c['mixed']} | {c['neutral']} | {c['raises']} | {len(ids)} |")

    finals = [v for v in votes if (v.properties.get("subject") or "").lower().startswith("vot final")
              and v.target in bills]
    on_cuts = {v.properties["vote_id"] for v in finals if bills[v.target].properties.get("tax_direction") == "lowers"}
    on_raises = sorted({v.target for v in finals if bills[v.target].properties.get("tax_direction") in ("raises", "mixed")})

    def plain(node_id: str) -> str:  # a link outside a table needs no escaped pipe
        return link(node_id).replace("\\|", "|")

    print("\n### Do the groups vote differently on tax cuts? (final votes)\n")
    print(f"{len(on_cuts)} of the {len({v.properties['vote_id'] for v in finals})} final votes are on bills that "
          "lower taxes. Share of each group's votes cast 'for', not voting left out. Too few bills that raise "
          "taxes reach a final vote to compare them on their own"
          + (f" ({', '.join(plain(b) for b in on_raises)})" if on_raises else "") + ".\n")
    share: dict[str, dict[bool, Counter]] = defaultdict(lambda: defaultdict(Counter))
    for v in finals:
        if v.properties["option"] != "not_voting":
            share[v.properties.get("group") or "?"][v.properties["vote_id"] in on_cuts][v.properties["option"]] += 1
    print("| group | 'for' on tax cuts | votes | 'for' on the other tax bills | votes |")
    print("|---|---|---|---|---|")
    for g, by_kind in sorted(share.items(), key=lambda kv: -sum(sum(c.values()) for c in kv[1].values())):
        if sum(sum(c.values()) for c in by_kind.values()) < 50:
            continue
        cells = []
        for cut in (True, False):
            c = by_kind.get(cut, Counter())
            n = sum(c.values())
            cells += [f"{c['for'] / n:.0%}" if n else "—", str(n)]
        print(f"| {group(g)} | " + " | ".join(cells) + " |")


def sectors_section(print, chart, bills, votes, link, group, about, direction) -> None:
    """Which sectors do the tax bills touch, which way, and how the groups vote on each."""
    all_bills = list(bills.values())
    by_sector: dict[str, list] = defaultdict(list)
    for b in all_bills:
        for sector in b.properties.get("tax_sectors") or ["general"]:
            by_sector[sector].append(b)
    order = sorted(by_sector, key=lambda k: (k == "general", -len(by_sector[k])))
    print("\n## Which sectors do the tax bills touch?\n")
    print("Also **a guess from the words of the title and summary**: each sector has its own words "
          "(\"energie electrică\", \"gaze naturale\" for energy; \"carburanți\", \"motorină\" for fuel; "
          "\"pensii\" for pensions; \"alimente\", \"pâine\" for food, and so on). A bill can touch several "
          "sectors, so the rows add up to more than the number of bills. A bill that names no sector is under "
          "*General tax rules*. Each bill note shows its sectors and the words they rest on; correct a bill "
          "with `sectors: [energy, fuel]` under its number in `data/manual/tax_direction.yaml`.\n")
    print("| sector | lowers | mixed | no clear direction | raises | bills | became law |")
    print("|---|---|---|---|---|---|---|")
    rows = []
    for k in order:
        items = by_sector[k]
        c = _direction_counts(items)
        rows.append((SECTOR_LABELS.get(k, k), c))
        laws = sum(1 for b in items if b.properties.get("law"))
        print(f"| {SECTOR_LABELS.get(k, k)} | {c['lowers']} | {c['mixed']} | {c['neutral']} | {c['raises']} "
              f"| {len(items)} | {laws} |")
    print()
    chart("taxation-sectors.svg", charts.stacked_bars(
        rows, DIRECTION_SEGMENTS, title="Which sectors do the tax bills touch?",
        subtitle="Number of bills per sector, by direction · a bill can be in several sectors",
        tip="total"))

    finals = [v for v in votes if (v.properties.get("subject") or "").lower().startswith("vot final")
              and v.target in bills and v.properties["option"] != "not_voting"]
    sizes = Counter(v.properties.get("group") or "?" for v in finals)
    groups = [g for g, n in sizes.most_common() if n >= 200][:7]
    if finals and groups:
        print("### How the groups vote, by sector (final votes)\n")
        print("Share of each group's votes cast 'for' on the final votes of bills in the sector, not voting "
              "left out; in brackets, how many bills of the sector reached a final vote. Low shares mark the "
              "sectors where a group is in opposition.\n")
        print("| sector | " + " | ".join(group(g) for g in groups) + " |")
        print("|---|" + "---|" * len(groups))
        for k in order:
            ids = {b.id for b in by_sector[k]}
            here = [v for v in finals if v.target in ids]
            voted = {v.target for v in here}
            if len(voted) < 2:
                continue
            cells = []
            for g in groups:
                mine = [v for v in here if (v.properties.get("group") or "?") == g]
                cells.append(f"{sum(v.properties['option'] == 'for' for v in mine) / len(mine):.0%}" if mine else "—")
            print(f"| {SECTOR_LABELS.get(k, k)} ({len(voted)}) | " + " | ".join(cells) + " |")

    print("\n### Laws by sector\n")
    print("Bills that became law, oldest first, with the direction guessed for each.\n")
    for k in order:
        laws = sorted((b for b in by_sector[k] if b.properties.get("law")),
                      key=lambda b: b.properties.get("law_date") or "")
        if not laws:
            continue
        print(f"**{SECTOR_LABELS.get(k, k)}** ({len(laws)})\n")
        for b in laws:
            p = b.properties
            print(f"- {link(b.id).replace(chr(92) + '|', '|')} · {SEGMENT_LABEL.get(p.get('tax_direction'), 'no clear direction')} · {p['law']} · {about(b.id)}")
        print()


if __name__ == "__main__":
    raise SystemExit(main())
