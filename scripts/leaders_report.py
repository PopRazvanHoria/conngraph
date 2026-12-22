"""What do the people who reached the top have in common? A report for the Obsidian vault.

Usage:  python scripts/leaders_report.py [--db data/graph.db] [--out "exports/taxation-vault/Who reaches the top.md"]
"""

from __future__ import annotations

import argparse
import io
import sys
from collections import Counter

from conngraph import GraphStore, Registry
from conngraph.analysis.leaders import (LOCAL, TOP, careers, party_counts, path_stats, share, top_counties,
                                        top_schools, traits)
from conngraph.export.obsidian import file_names


def _pct(n: int, d: int) -> str:
    return f"{n / d:.0%} ({n} of {d})" if d else "—"


def report(args: argparse.Namespace, out: io.StringIO) -> int:
    def print(*parts: str) -> None:  # noqa: A001
        out.write(" ".join(str(p) for p in parts) + "\n")

    with GraphStore(args.db, Registry.load(args.schema)) as store:
        names = file_names(list(store.iter_nodes(["Person"])))
        everyone = careers(store)

    def link(c) -> str:
        name = names.get(c.person)
        if not name:
            return c.label
        return f"[[{name}]]" if name == c.label else f"[[{name}\\|{c.label}]]"

    leaders = [c for c in everyone.values() if c.leader]
    others = [c for c in everyone.values() if not c.leader]
    if not leaders:
        print("No ministers in the database. Run: conngraph fetch wikidata")
        return 1

    print("# Who reaches the top?\n")
    print(f"Of the **{len(everyone)} people who sat in Parliament** in this graph, **{len(leaders)}** also became "
          "prime minister, deputy prime minister, minister or president of a chamber: the *leaders* below. "
          f"The other {len(others)} are the comparison. Offices come from Wikidata (property P39), seats from "
          "the Chamber and OpenSanctions, schools, birthplaces and family from Wikidata and the MPs' CVs, "
          "companies from their declarations of interests.\n")
    print("> [!warning] Read with care\n> A trait counts only when a source records it. Wikidata knows far more "
          "about ministers than about backbench MPs, so the leaders look *better documented* on every "
          "\"has a record\" line; the lines that compare like with like are marked *of those with ...*. "
          "Declarations of interests cover only recent MPs. This describes who got to the top, not what "
          "made them get there.\n")

    print("## Leaders and other MPs, side by side\n")
    print("| trait | leaders | other MPs | ratio |")
    print("|---|---|---|---|")
    for t in traits():
        a, da = share(leaders, t)
        b, db = share(others, t)
        ratio = f"{(a / da) / (b / db):.1f}×" if da and db and b else "—"
        print(f"| {t.name} | {_pct(a, da)} | {_pct(b, db)} | {ratio} |")
    print()

    p = path_stats(leaders)
    print("## The path to the top\n")
    if p["dated"]:
        print(f"- **{_pct(p['mp_before_top'], p['dated'])}** of the leaders (with both dates known) sat in "
              "Parliament before their first top office.")
    if p["years_seat_to_top"] is not None:
        print(f"- From the first seat in Parliament to the first top office: a median of "
              f"**{p['years_seat_to_top']:.0f} years**.")
    if p["age_at_top"] is not None:
        print(f"- Median age at the first top office: **{p['age_at_top']:.0f}**.")
    print(f"- {p['secretary_first']} leaders were secretary of state before becoming minister.\n")

    print("## By party\n")
    print("Each person's most recent party. *Share* is the party's MPs in this graph who reached a top office.\n")
    lp, op = party_counts(leaders), party_counts(others)
    print("| party | leaders | other MPs | share |")
    print("|---|---|---|---|")
    for party, n in lp.most_common():
        total = n + op.get(party, 0)
        print(f"| {party} | {n} | {op.get(party, 0)} | {n / total:.0%} |")
    print()

    print("## Where they studied and were born\n")
    print("The schools most common among the leaders, and how many other MPs went there; then the counties "
          "where most leaders were born.\n")
    print("| university or school | leaders | other MPs | | county of birth | leaders | other MPs |")
    print("|---|---|---|---|---|---|---|")
    schools, counties = top_schools(leaders, 10), top_counties(leaders, 10)
    other_schools = Counter(s for c in others for s in set(c.schools))
    other_counties = Counter(c.born_county for c in others if c.born_county)
    for i in range(max(len(schools), len(counties))):
        s_name, s_n = schools[i] if i < len(schools) else ("", "")
        c_name, c_n = counties[i] if i < len(counties) else ("", "")
        print(f"| {s_name} | {s_n} | {other_schools.get(s_name, '') if s_name else ''} | | {c_name} | {c_n} | "
              f"{other_counties.get(c_name, '') if c_name else ''} |")
    print()

    print("## Every leader\n")
    print("Sorted by first top office. *Local* is the first local or county office on record.\n")
    print("| leader | party | born | first seat | first local office | secretary of state | first top office |")
    print("|---|---|---|---|---|---|---|")
    for c in sorted(leaders, key=lambda c: (c.first(TOP) or 9999, c.label)):
        print(f"| {link(c)} | {c.party or ''} | {c.birth_year or ''} | {c.first_seat or ''} | "
              f"{c.first(LOCAL) or ('yes' if c.held(LOCAL) else '')} | "
              f"{c.first({'secretary_of_state'}) or ('yes' if c.held({'secretary_of_state'}) else '')} | "
              f"{c.first(TOP) or 'yes'} |")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="data/graph.db")
    parser.add_argument("--schema", default="schema")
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


if __name__ == "__main__":
    raise SystemExit(main())
