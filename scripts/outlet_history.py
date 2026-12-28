"""The history of each crawled outlet, from Wikidata: founded, founders, owners, parent company.

    python scripts/outlet_history.py --out data/imports/outlet_history.json

Outlets are found by their official website (P856) containing the domain. Facts are Wikidata's, with
the item linked; nothing is checked further here.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import yaml  # noqa: E402

from conngraph.sources.fetch import Fetcher  # noqa: E402
from conngraph.sources.wikidata import _query  # noqa: E402

QUERY = """
SELECT ?item ?itemLabel ?site ?inception ?dissolved ?founderLabel ?ownerLabel ?parentLabel ?typeLabel ?article WHERE {
  VALUES ?site { %s }
  ?item wdt:P856 ?site .
  OPTIONAL { ?item wdt:P571 ?inception . }
  OPTIONAL { ?item wdt:P576 ?dissolved . }
  OPTIONAL { ?item wdt:P112 ?founder . }
  OPTIONAL { ?item wdt:P127 ?owner . }
  OPTIONAL { ?item wdt:P749 ?parent . }
  OPTIONAL { ?item wdt:P31 ?type . }
  OPTIONAL { ?article schema:about ?item ; schema:isPartOf <https://ro.wikipedia.org/> . }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "ro,en". }
}
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sites-file", default="data/news_sites.yaml")
    parser.add_argument("--out", default="data/imports/outlet_history.json")
    args = parser.parse_args()
    sites = yaml.safe_load(Path(args.sites_file).read_text(encoding="utf-8"))["sites"]
    domains = {}
    for s in sites:
        bare = s["domain"].removeprefix("romania.")
        domains[bare] = s
        for alias in s.get("also", []):
            domains[alias.removeprefix("romania.")] = s
    fetcher = Fetcher("raw/wikidata", delay=5.0)
    urls = []
    for d in domains:
        for host in (d, "www." + d, "romania." + d):
            for scheme in ("https", "http"):
                urls += [f"<{scheme}://{host}/>", f"<{scheme}://{host}>"]
    rows = []
    for i in range(0, len(urls), 120):  # a few small queries rather than one slow one
        rows += _query(fetcher, QUERY % " ".join(urls[i:i + 120]))
    found: dict[str, dict] = {}
    for r in ({k: v["value"] for k, v in row.items()} for row in rows):
        site = r["site"].lower()
        domain = next((d for d in sorted(domains, key=len, reverse=True)
                       if f"//{d}" in site or f".{d}" in site or f"//www.{d}" in site), None)
        if domain is None:
            continue
        key = domains[domain]["domain"]
        qid = r["item"].rsplit("/", 1)[-1]
        entry = found.setdefault(key, {"domain": key, "name": domains[domain]["name"], "items": {}})
        item = entry["items"].setdefault(qid, {"qid": qid, "label": r.get("itemLabel"), "inception": None,
                                               "dissolved": None, "founders": set(), "owners": set(),
                                               "parents": set(), "types": set(), "wikipedia": None})
        if r.get("inception"):
            item["inception"] = min(filter(None, [item["inception"], r["inception"][:10]]))
        if r.get("dissolved"):
            item["dissolved"] = r["dissolved"][:10]
        for field, col in (("founders", "founderLabel"), ("owners", "ownerLabel"), ("parents", "parentLabel"),
                           ("types", "typeLabel")):
            if r.get(col) and not r[col].startswith("Q"):
                item[field].add(r[col])
        item["wikipedia"] = item["wikipedia"] or r.get("article")
    for entry in found.values():
        for item in entry["items"].values():
            for field in ("founders", "owners", "parents", "types"):
                item[field] = sorted(item[field])
        entry["items"] = sorted(entry["items"].values(), key=lambda i: (i["inception"] or "9999"))
    # The opening of each outlet's Romanian Wikipedia article (CC BY-SA, credited in the report).
    wiki = Fetcher("raw/wikipedia", delay=1.0)
    for entry in found.values():
        for item in entry["items"]:
            if not item["wikipedia"] or "Q5" in item["types"] or "om" in item["types"]:
                continue
            title = item["wikipedia"].rsplit("/wiki/", 1)[-1]
            try:
                doc = wiki.get(f"https://ro.wikipedia.org/api/rest_v1/page/summary/{title}", suffix=".json")
                item["extract"] = json.loads(doc.text()).get("extract")
            except (OSError, ValueError):
                item["extract"] = None
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(sorted(found.values(), key=lambda e: e["domain"]), ensure_ascii=False,
                                         indent=1), encoding="utf-8")
    missing = sorted(set(s["domain"] for s in sites) - set(found))
    print(f"{len(found)} outlets found in Wikidata; not found: {', '.join(missing)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
