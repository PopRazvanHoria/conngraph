# conngraph

A time-aware graph of **documented** connections between public figures, companies, parties and
institutions. The first domain is Romanian politics.

Every edge has a source, a confidence level and dates, so you can ask what the network looked like
on any day, and see which ties formed and which ones broke. See [SPEC.md](SPEC.md) for the full design.

> **Status: iteration 1 (the foundation).** Schema registry, storage, time model, import, Gephi and
> Obsidian exports. No real data yet: `data/sample/fictional.json` is invented, for development only.

## Setup

```bash
python -m venv .venv
.venv/Scripts/activate        # Windows (on macOS/Linux: source .venv/bin/activate)
pip install -e ".[dev]"
pytest
```

## Usage

```bash
conngraph validate data/sample/fictional.json     # check a file without importing it
conngraph import   data/sample/fictional.json     # all or nothing: every problem is listed
conngraph stats

conngraph export gexf     exports/graph.gexf                  # all of time; Gephi timeline = time slider
conngraph export gexf     exports/2020.gexf --at 2020-06-01   # snapshot on one day
conngraph export obsidian exports/vault --from 2016 --to 2020 # ties active at any point in a window
conngraph export obsidian exports/vault --layers business,family
```

- **Gephi:** open the `.gexf` file and enable the timeline (Window → Timeline). Edges carry `layer`,
  `relation`, `confidence` and `source_url` attributes for filtering and coloring.
- **Obsidian:** open the output folder as a vault. The graph view shows the network, and each note
  lists its connections by layer, with dates and source links.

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
