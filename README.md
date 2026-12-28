# conngraph

A time-aware graph of **documented** connections between public figures, companies, parties and
institutions. The first domain is Romanian politics.

Every edge has a source, a confidence level and dates, so you can ask what the network looked like
on any day, and see which ties formed and which ones broke. See [SPEC.md](SPEC.md) for the full design.

> **Status: iteration 2: who decides taxation.** Real data from the Romanian Chamber of Deputies:
> Fiscal Code and fiscal-budget bills since 2021, who initiated them (Government or which MPs),
> how every deputy voted, and their dated party membership. Plus OpenSanctions for identities.
> `data/sample/fictional.json` stays as invented data for development and tests.

## Setup

```bash
python -m venv .venv
.venv/Scripts/activate        # Windows (on macOS/Linux: source .venv/bin/activate)
pip install -e ".[dev]"
pytest
```

## Get the taxation data

```bash
conngraph fetch cdep                 # tax bills since 2021 + votes + profiles (~25 min the first time)
conngraph fetch cdep --limit 5       # quick try: the 5 most recent bills
conngraph fetch cdep --since 2016 --terms "Codul fiscal" "TVA"
conngraph fetch opensanctions        # only the deputies' identities and terms
conngraph stats
```

- Pages are downloaded politely (1 per second) and **cached in `raw/`**, so the next run is fast and
  the source is not hit again. `--refresh` downloads again.
- Each run writes import files to `data/imports/` and imports them into `data/graph.db`.
- Real data stays out of git: `raw/`, `data/imports/` and `data/*.db` are ignored.

Then look at it. One database, one Obsidian vault per topic (open each folder as a vault);
`--only-connected` keeps a vault to the nodes its layers connect:

```bash
# Taxation: bills, votes, MPs, parties
conngraph export obsidian exports/taxation-vault --layers political,legislative --only-connected --no-dossiers
python scripts/taxation_report.py --out "exports/taxation-vault/Who decides taxation.md"

# Power: offices, careers, schools, birthplaces, family, companies, committees, groups
conngraph export obsidian exports/power-vault --layers political,background,parliament,civic,business,family --only-connected --no-dossiers
python scripts/leaders_report.py --out "exports/power-vault/Who reaches the top.md"   # ministers vs other MPs
conngraph groups exports/power-vault
conngraph groups exports/power-vault --lens work

# Călin Georgescu: a dossier typed by hand in data/manual/cases.yaml (career, education, family,
# organisations, elections, court cases, the people around him). People with a `dossier` get a vault
# built around them and are left out of the others (--no-dossiers).
conngraph import data/manual/cases.yaml
conngraph export obsidian exports/calin-georgescu-vault --around person:Q5021363 --only-connected
```

Other options: `--exclude-types VOTED` (cleaner graph), `--photos download` (MP photos saved into the
vault), `--no-charts`, and `conngraph export gexf exports/taxation.gexf --layers legislative,political`
for Gephi.

### Groups: who is tied to whom outside the party

```bash
conngraph fetch cdep --since 2021      # also reads committees, CVs and declarations of interests (~50 min the first time)
conngraph fetch wikidata               # birthplaces, schools and family ties for the people now in the graph
conngraph export obsidian exports/power-vault --layers political,background,parliament,civic,business,family --only-connected --no-dossiers
conngraph groups exports/power-vault                 # personal ties: family, village, schoolmates, companies, associations
conngraph groups exports/power-vault --lens work     # committees, delegations, bills signed together
```

`Groups (personal ties).md` in the vault lists the groups with their party mix and what binds them,
and the strongest ties across party lines; each group has its own note in `Group/`. Family and
godparent ties from the press can be added by hand: copy `data/manual/family.example.yaml` to
`data/manual/family.yaml` (kept out of git), fill it in, and `conngraph import data/manual/family.yaml`.

Each bill also gets a guess of whether it **raises or lowers taxes**, read from its summary, with
the words the guess rests on shown in the bill note. To correct a guess, add a line to
`data/manual/tax_direction.yaml` (for example `PL-x 639/2024: raises`) and run `conngraph fetch cdep`
again; it rebuilds from the cache in a few seconds. Bills are also tagged with the **sectors** they
touch (energy, fuel, pensions, food, wages, health, ...), the same way; correct them with
`PL-x 639/2024: { sectors: [energy, fuel] }` in the same file (a `direction:` can go next to it).

## Usage

```bash
conngraph validate data/sample/fictional.json     # check a file without importing it
conngraph import   data/sample/fictional.json     # all or nothing: every problem is listed
conngraph stats

conngraph export gexf     exports/graph.gexf                  # all of time; Gephi timeline = time slider
conngraph export gexf     exports/2020.gexf --at 2020-06-01   # snapshot on one day
conngraph export obsidian exports/taxation-vault --from 2016 --to 2020 # ties active at any point in a window
conngraph export obsidian exports/taxation-vault --layers business,family
```

- **Gephi:** open the `.gexf` file and enable the timeline (Window → Timeline). Edges carry `layer`,
  `relation`, `confidence` and `source_url` attributes for filtering and coloring.
- **Obsidian:** choose *Open folder as vault* and pick the export folder itself (not a new vault
  inside it). Nodes are colored by type. Each note lists its connections by layer, with dates and
  source links; a bill note shows a table per vote (party group × for/against/abstain).

## Search the press and Parliament (local search engine)

Crawlers fill one local index, `data/news.db` (never committed), searchable with no limits:

```bash
conngraph news crawl                       # the outlets in data/news_sites.yaml (sitemaps + RSS), newest first
conngraph news crawl --sites hotnews.ro --max 2000
conngraph news steno --years 2021-2026     # Chamber of Deputies debates, one document per speech
conngraph news senate --years 2021-2026    # Senate debates (PDF stenograms)
conngraph news gdelt '"Călin Georgescu"' --from 2024-01-01 --read   # GDELT links, then their text
conngraph news reddit guvern taxe          # needs data/local/reddit.json: {"client_id": "…", "client_secret": "…"}
conngraph news mentions                    # which of the graph's people each document names (--all: relink every document)
conngraph news summarize                   # facts about each person from the press (local model, Ollama)
conngraph news articles                    # a summary of each article that names someone (local model, Ollama)
conngraph news names --out exports/power-vault/"New names in the press.md"   # public roles not in the graph yet
conngraph news who "Dragoș Stanca"         # what the indexed press says about any name
conngraph news search "Potra Dubai"        # words, "a phrase", OR; diacritics ignored
conngraph news stats
python scripts/news_report.py --out exports/crawlers-report.html
```

Every crawler obeys robots.txt and its Crawl-delay, skips sites that reserve text-and-data-mining
rights (tdmrep.json, `tdm-reservation` or `noai` meta tags), sends one request at a time per site, and
waits on HTTP 429. Speeches are tied to people by their cdep.ro profile link (Chamber) or exact unique
name (Senate). Reddit authors are never stored. Sites have a kind and tier (`data/news_sites.yaml`): a
tabloid is never a source on its own, satire never.

With the index present, `export obsidian` adds an `Article/` folder: one note per press article that names
someone in the vault, with its summary (or its first sentences), the people it names and the sentences
that name them. People's "Latest articles" link to these notes.

## Adding a new kind of relationship

Add one entry to [schema/edge_types.yaml](schema/edge_types.yaml). No code changes are needed:
validation, filters and exports pick it up.

```yaml
DONATED_TO:
  layer: money
  from: [Person, Company]
  to: [Party]
  weight: amount_lei
  properties:
    amount_lei: { type: number, required: true }
```

## Data format

```json
{
  "nodes": [{"id": "person:x", "type": "Person", "label": "X", "properties": {"county": "Cluj"}}],
  "edges": [{
    "type": "SHAREHOLDER", "source": "person:x", "target": "company:y",
    "valid_from": "2015", "valid_to": "2019-06", "properties": {"percent": 40},
    "confidence": "documented",
    "evidence": [{"url": "https://…", "doc_type": "ani_declaration"}]
  }]
}
```

Dates can be `YYYY`, `YYYY-MM` or `YYYY-MM-DD`, and their precision is remembered. When a tie ended
silently, use `end_reason: inferred` (with `valid_to`) or `end_reason: unknown` (with `last_seen`).
See SPEC.md, section 3.2.

## Principles

Only public figures in their public role, plus documented ties around them. Every edge has evidence.
Facts (`documented`) are kept apart from press reports (`reported`) and inferences (`inferred`).
A pattern in the graph is a lead to check, not an accusation.

## License

- **Code:** MIT (see `LICENSE`).
- **Data we write** (`schema/`, `data/manual/`, `data/news_sites.yaml`): CC BY 4.0
  (https://creativecommons.org/licenses/by/4.0/). Reuse it with credit to conngraph.
- **Other people's content is not ours to license.** Articles, videos and photos keep their owners'
  copyright. The crawler stores their text only locally (`raw/`, never committed), for search and
  text-and-data mining (EU Directive 2019/790 art. 3-4, Romanian Law 8/1996 as amended by Law 69/2022),
  and skips any site that reserves those rights. What gets published are facts, links to the
  original and short quotes with credit. Photos are linked from their sites, except Wikimedia
  Commons files, which carry their own free license.
