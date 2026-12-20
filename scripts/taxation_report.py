"""Who decides taxation? A first summary of the cdep.ro tax bills in the graph.

Usage:  python scripts/taxation_report.py [--db data/graph.db]
"""

from __future__ import annotations

import argparse
import re
import statistics
import sys
from collections import Counter, defaultdict
from datetime import date

from conngraph import GraphStore, Registry


def _days(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="data/graph.db")
    parser.add_argument("--schema", default="schema")
    parser.add_argument("--top", type=int, default=15)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    with GraphStore(args.db, Registry.load(args.schema)) as store:
        bills = {n.id: n for n in store.iter_nodes(["Bill"])}
        people = {n.id: n for n in store.iter_nodes(["Person"])}
        initiated = list(store.iter_edges(types=["INITIATED"]))
        votes = list(store.iter_edges(types=["VOTED"]))
        if not bills:
            print("No bills in the database. Run: conngraph fetch cdep")
            return 1

        print(f"# Who decides taxation: {len(bills)} tax bills in the Chamber of Deputies\n")

        print("## Who proposes, and who gets laws passed\n")
        print("| initiator | bills | became law | success rate |")
        print("|---|---|---|---|")
        by_type: dict[str, list] = defaultdict(list)
        for bill in bills.values():
            by_type[bill.properties.get("initiative_type", "other")].append(bill)
        for kind, items in sorted(by_type.items(), key=lambda kv: -len(kv[1])):
            laws = sum(1 for b in items if b.properties.get("law"))
            print(f"| {kind} | {len(items)} | {laws} | {laws / len(items):.0%} |")

        ordinances = [b for b in by_type.get("government", [])
                      if re.search(r"Ordonan", b.properties.get("title", ""))]
        lags = [_days(b.properties["registered"], b.properties["law_date"]) for b in ordinances
                if b.properties.get("registered") and b.properties.get("law_date")]
        print(f"\n{len(ordinances)} of the Government's bills approve an ordinance it had already adopted "
              f"(the measure applies immediately; Parliament only confirms it later).")
        if lags:
            print(f"For those that became law, Parliament took a median of {statistics.median(lags):.0f} days "
                  f"from registration to the law (longest: {max(lags)} days).")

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
            label = people[pid].label if pid in people else pid
            grp = ", ".join(g for g, _ in groups[pid].most_common())
            print(f"| {label} | {grp} | {n} | {passed[pid]} |")

        group_bills: Counter = Counter()
        for bill_id in {e.target for e in initiated if e.source.startswith("person:")}:
            for g in {e.properties.get("group") for e in initiated
                      if e.target == bill_id and e.properties.get("group")}:
                group_bills[g] += 1
        print("\nBills co-signed by at least one MP of each group: "
              + ", ".join(f"{g} {n}" for g, n in group_bills.most_common()))

        print("\n## How the groups vote on tax bills (final votes in the Chamber)\n")
        finals = [v for v in votes if (v.properties.get("subject") or "").lower().startswith("vot final")]
        print(f"{len({v.properties['vote_id'] for v in finals})} final votes, {len(finals)} individual votes.\n")
        tally: dict[str, Counter] = defaultdict(Counter)
        for v in finals:
            tally[v.properties.get("group") or "?"][v.properties["option"]] += 1
        print("| group | for | against | abstain | not voting | share 'for' |")
        print("|---|---|---|---|---|---|")
        for g, c in sorted(tally.items(), key=lambda kv: -sum(kv[1].values())):
            total = sum(c.values())
            print(f"| {g} | {c['for']} | {c['against']} | {c['abstain']} | {c['not_voting']} | {c['for'] / total:.0%} |")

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
            print(f"| {people[pid].label if pid in people else pid} | {n} |")

        contested = []
        for vote_id in {v.properties["vote_id"] for v in finals}:
            members = [v for v in finals if v.properties["vote_id"] == vote_id]
            c = Counter(m.properties["option"] for m in members)
            if c["for"] and c["against"]:
                contested.append((c["against"] / (c["for"] + c["against"]), vote_id, members[0], c))
        print("\n## Most contested final votes\n")
        print("| date | bill | for | against | abstain |")
        print("|---|---|---|---|---|")
        for _, vote_id, v, c in sorted(contested, key=lambda x: -x[0])[:10]:
            print(f"| {v.valid_from} | {bills[v.target].label} | {c['for']} | {c['against']} | {c['abstain']} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
