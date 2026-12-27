# Connection Graph: Specification

A time-aware graph of documented relationships between public figures, companies, parties and
institutions. The first domain is Romanian politics. The core is domain-neutral: everything
specific to a domain lives in `schema/`.

The goal is not to collect data. The goal is to **answer questions** such as:

- Which politicians from rival parties share companies, partners or family business?
- Does a company linked to an official win contracts from the institution that official controls?
- Who switches parties together, i.e. which factions are real regardless of party labels?
- Who are the brokers, the single link between groups that otherwise do not touch?

---

## 1. Principles

1. **Every edge has a source.** No edge is stored without at least one piece of evidence (URL, document type).
2. **Facts and allegations are kept apart.** Each edge has a `confidence`: `documented`, `reported` or `inferred`.
3. **Time is first-class.** Ties start and end, and the graph can be viewed at any date.
4. **Types are data, not code.** New node and edge types are added in YAML, without code changes.
5. **Raw documents are kept.** New extractors can be rerun on old documents, so new edge types also cover the past.
6. **A cluster is a lead, not proof.** The analysis points at things worth checking. A human verifies them.

---

## 2. Nodes

Nodes are things with an identity. Relationships are never node attributes; they are edges.

| Type          | Meaning                                     | Key properties                        |
|---------------|---------------------------------------------|---------------------------------------|
| `Person`      | politician, relative, business partner      | birth_year, county, is_public_figure  |
| `Company`     | registered company (SRL, SA, …)             | cui, founded, dissolved, caen, county |
| `Party`       | political party                             | abbreviation, founded, dissolved      |
| `Institution` | ministry, city hall, county council, …      | level, county                         |
| `Contract`    | public procurement award                    | value_lei, signed, cpv, seap_id       |
| `Bill`        | a legislative file in Parliament            | number, registered, initiative_type, law, law_date |

Contracts are nodes because a contract connects several parties (authority, winner, subcontractors).

Node ids are stable, readable strings with a type prefix, e.g. `person:ana-exemplu`, `company:ro12345678`.

---

## 3. Edges

| Type            | From → To                   | Layer     | Meaning                        |
|-----------------|-----------------------------|-----------|--------------------------------|
| `MEMBER_OF`     | Person → Party              | political | party membership               |
| `HOLDS_ROLE`    | Person → Institution        | political | mayor, minister, director, …   |
| `SHAREHOLDER`   | Person/Company → Company    | business  | owns a stake (percent)         |
| `ADMINISTRATOR` | Person → Company            | business  | runs the company               |
| `FAMILY`        | Person ↔ Person             | family    | spouse, child, sibling, naș, … |
| `AWARDED_BY`    | Contract → Institution      | money     | who paid                       |
| `AWARDED_TO`    | Contract → Company          | money     | who won                        |
| `INITIATED`     | Person/Institution → Bill   | legislative | proposed the bill (MPs, or the Government) |
| `VOTED`         | Person → Bill               | legislative | one recorded vote: for, against, abstain, not voting |

The full, authoritative definitions are in `schema/edge_types.yaml`.

### 3.1 Edge fields

| Field            | Meaning                                                                   |
|------------------|---------------------------------------------------------------------------|
| `id`             | stable hash of (type, source, target, subtype, valid_from) unless given   |
| `type`, `subtype`| edge type from the registry; subtype if the type defines subtypes         |
| `source`, `target` | node ids (undirected types are stored in sorted order)                  |
| `valid_from`     | start date (`YYYY`, `YYYY-MM` or `YYYY-MM-DD`), may be unknown            |
| `valid_to`       | end date, empty if open                                                   |
| `from_precision`, `to_precision` | `year`, `month` or `day`: how precise the date really is  |
| `end_reason`     | `explicit`, `inferred` or `unknown` (see 3.2)                             |
| `last_seen`, `seen_precision` | last date a source confirmed the tie, and how precise it is  |
| `confidence`     | `documented`, `reported` or `inferred`                                    |
| `weight`         | strength; by default taken from the property named in the registry       |
| `properties`     | type-specific fields, validated against the registry                      |
| `evidence`       | list of `{url, doc_type, retrieved_at, document_id, note}`                |

### 3.2 When ties end

Ties often end silently: they just disappear from the next declaration. Four cases:

| valid_to | end_reason | Meaning                                                    | Effective end |
|----------|------------|------------------------------------------------------------|---------------|
| empty    | empty      | ongoing (as of `last_seen`, if given)                      | none          |
| set      | `explicit` | a document states the end date                             | `valid_to`    |
| set      | `inferred` | present in one document, absent in the next                | `valid_to`    |
| empty    | `unknown`  | it ended, but nobody knows when                            | `last_seen`   |

All time queries use the effective end. The UI should draw the cases differently, so the
graph never claims more certainty than the data has.

Partial dates are widened to their whole period: `valid_from: 2019` means 2019-01-01,
`valid_to: 2019` means 2019-12-31. The precision fields remember how vague the original was.

### 3.3 Primary vs derived edges

Only primary (documented) edges are stored. Derived relationships, such as "co-owners of the same
company" or "voted together 90% of the time", are computed on demand from primary edges and
never stored as facts.

---

## 4. Schema registry and extensibility

```
schema/
  schema.yaml       version + layers
  node_types.yaml   node types and their properties
  edge_types.yaml   edge types: layer, from/to, direction, subtypes, properties, style
```

- **Adding an edge type** = adding one YAML entry. Validation, filters, exports and the legend pick it up.
- **Layers** (`political`, `business`, `family`, `money`, …) group edge types. Analysis and views work
  on layers, so a new type joins an existing layer automatically.
- **Property types:** `string`, `number`, `integer`, `boolean`, `date`, `enum` (with `values`), each with optional `required`.
- **Never delete a type.** Mark it `deprecated: true` and set `replaced_by`. Every record stores the
  `schema_version` it was written under.
- `clustering: false` keeps hub-like types (e.g. `MEMBER_OF`, which links thousands of people) out of
  community detection. Party is used for coloring instead.

Candidate future edge types: `DONATED_TO` (AEP campaign reports), `CO_SPONSORED_BILL` (cdep.ro),
`EMPLOYED_BY`, `OWNS_PROPERTY`, `INVESTIGATED_IN`, `APPEARED_TOGETHER`, `FOLLOWS` (public official
accounts only), `ALUMNI_OF`.

---

## 5. Pipeline

```
sources ──► raw documents ──► extractors ──► entity resolution ──► edges (store)
(scrapers)   (kept forever)    (per source)    (same person?)         │
                                                                     ├─► analysis
                                                                     └─► exports / viewer
```

- **Sources are plugins.** Each produces raw documents and normalized nodes and edges. A new source never touches the core.
- **Entity resolution:** deciding that "Ion Popescu" in two sources is the same person. Today: node ids
  from stable external ids (Wikidata via OpenSanctions), and OpenSanctions' links from each person to
  their cdep.ro profile in every legislature. When two sources describe the same node, they are
  **merged**: the first label is kept, other spellings become aliases, properties are combined.
  Planned: matching by name, birth date and county for sources without shared ids (senators, ANI, ONRC).

### 5.1 Sources so far

| Source | What it gives | Notes |
|--------|---------------|-------|
| OpenSanctions `ro_cdep_deputies` (FtM) | deputies 2004–today, birth dates, Wikidata ids, dated terms, cdep.ro ids | party list is undated, so not used; free for non-commercial use (CC BY-NC 4.0) |
| cdep.ro bill search + bill pages | bills on the Fiscal Code and fiscal-budget measures: initiators (with parliamentary group), Government vs MPs, stage, resulting law | `--since`, `--terms` choose the scope |
| cdep.ro nominal votes | every deputy's vote and group at the time | Chamber votes only; Senate votes are on senat.ro (not yet) |
| cdep.ro profiles | **dated** party membership (month precision), mandate start; committees, friendship groups and delegations with roles (dated when the page says "din"/"până în") | memberships still open when a legislature ended get `end_reason: unknown`, `last_seen` = end of legislature |
| cdep.ro CVs (`&pag=0`) | education with years; birthplace as written | free text in several formats; a high school counts only with its town; e-mails and addresses are never read |
| cdep.ro declarations of interests (PDF) | company shares (SHAREHOLDER), board seats (ADMINISTRATOR), associations, foundations, unions, professional bodies (INVOLVED_IN) | newest declaration per legislature; `last_seen` = declaration date, start unknown; party posts and contracts not read |
| Wikidata (CC0) | birthplace with village → commune → county (SIRUTA), schools with years, family ties | relatives only if they have their own item; never minors; CV birthplaces are matched to a locality only when name and county give one place |
| Hand-typed YAML (`data/manual/family.yaml`, not in git) | family and godparent (nași) ties from declarations and the press | every tie needs its evidence; see `data/manual/family.example.yaml` |

Known gaps: which minister drafted a Government bill (needs the signatures on the ordinance text);
laws adopted when the Government "assumes responsibility" have no vote on the text; Senate votes.

**Raise or lower taxes?** cdep.ro does not say. Each Bill gets `tax_direction`
(raises / lowers / mixed / neutral / unknown), guessed from Romanian phrases in its summary
(`sources/tax_direction.py`), with `tax_direction_basis` quoting the phrases and
`tax_direction_method: keywords`. Removed reliefs are read first ("eliminarea scutirilor" is a raise),
then cuts, then other raises, so "introducerea unei cote reduse" is a cut. Fighting evasion is not a
raise. Hand corrections live in `data/manual/tax_direction.yaml` (`tax_direction_method: manual`).
Limits: it counts bills, not money; bills that only approve an emergency ordinance rarely say what
the ordinance did, so they come out "neutral"; and the big packages adopted by assuming
responsibility are missing altogether.

**Which sectors?** Each Bill also gets `tax_sectors`, a list (energy, fuel, pensions, food,
alcohol_tobacco, health, housing, agriculture, transport, labour, business, banking, gambling,
environment, families, local_taxes, tax_administration, sport_culture, it_digital, or `general` when
none is named), guessed from sector words in its title and summary (`sources/tax_sector.py`), with
`tax_sectors_basis` quoting the words. A hand correction is `sectors: [...]` under the bill in the same
`data/manual/tax_direction.yaml`. The schema's `list` property type exists for this.

**Offices and parties from Wikidata.** `fetch wikidata` also reads the offices people held (P39):
ministers, prime ministers, presidents of a chamber, secretaries of state, MEPs, mayors, county
councillors, prefects (`OFFICE_KINDS` in `sources/wikidata.py`), as HOLDS_ROLE edges with a `kind`.
Generic items with no place ("council member", "director") are left out, since one node for them would
join unrelated people. Seats in Parliament before 2004, which OpenSanctions lacks, come from the same
query, and `wikidata_party` keeps each person's most recent party (P102). `scripts/leaders_report.py`
compares the MPs who reached a top office with the others (`analysis/leaders.py`).

**Cases layer.** Elections and court cases are typed by hand in `data/manual/cases.yaml`, from court and
electoral decisions and the press: node types Election and Case, edges CANDIDATE_IN, DEFENDANT_IN (a charge,
never a conviction until the Case status says so) and NOMINATED (a party proposing someone for an office,
not membership). Co-defendants who are private persons are not named. The layer is kept out of the other
vaults: each vault is exported with its own `--layers` and `--only-connected`.

**Which percentages?** `tax_rates` lists the percentages a bill's text states (`sources/tax_rates.py`),
with the quoted words in `tax_rates_basis`. "19% → 5%" only when the text gives both numbers; a single
number may be a rate, a deduction or a ceiling.

---

## 6. Analysis

### 6.1 Groups from shared ties (done: `conngraph groups`)

Everything two people share becomes a tie between them: born in the same village (or in villages of one
commune), the same high school or university **in the same years** (overlapping periods, or graduation
years at most 3 apart), a company, an association, a committee, a delegation, a friendship group, a
bill signed together, a family tie. Kinds weigh differently (`analysis/groups.py`, `TIES`), and the
weight of a shared thing is split among its members, so big committees and universities do not glue
everyone together. Three lenses: **personal** (family, birthplace, schools, companies, associations),
**work** (parliamentary bodies, co-signed bills), **all**.

Groups are Louvain communities over these ties, run with several seeds. Each group reports its
**stability** (share of member pairs together in every run), its **party mix**, how far it goes
**across parties** (1 − share of the largest party) and what binds it. The overview also lists the
strongest ties between people of different parties. A group is a pattern in the data, not a claim
that its members act together.

### 6.2 Planned

- **Node clusters:** Leiden/Louvain per layer and per time snapshot, with stability checks across runs and resolutions.
- **Cluster tracking:** match clusters between snapshots by membership overlap to get births, growth,
  splits, merges and deaths. Shown as an alluvial diagram.
- **Edge clusters (link communities):** cluster edges instead of nodes, so one person can belong to
  several circles (family, business, party).
- **Patterns (motifs):** chains of edge types defined in YAML, with time-overlap rules. Example, a
  conflict-of-interest loop:

  ```
  Person --HOLDS_ROLE--> Institution <--AWARDED_BY-- Contract --AWARDED_TO--> Company
     └──FAMILY──> Relative --SHAREHOLDER------------------------------------------┘
  ```
  The loop counts only if the edges overlapped in time.
- **What counts as a finding:** a mismatch between official labels and the data (cross-party business
  clusters, money flowing inside a cluster, brokers with high betweenness, clusters forming before
  elections or tenders).
- **Cluster cards:** members, party mix, counties, shared companies, contract value inside the cluster,
  brokers, timeline, and the evidence for every edge.

---

## 7. Visualization (planned)

1. **Overview:** clusters collapsed into bubbles.
2. **Cluster view:** members colored by party, cluster drawn as an outline.
3. **Ego view:** one person, two steps out.
4. **Path finder:** "how is X connected to Y", with evidence on every step.
5. **Time slider:** snapshot (active on a date) or window (active between two dates). The layout is
   computed once on the full graph so nodes do not jump. Ended ties can be shown as faint ghost edges.
   Elections and big tenders are marked on the slider.

Until the web viewer exists, the GEXF export (Gephi's timeline gives a time slider) and the
Obsidian export (one note per node) are the views.

---

## 8. Ethics and legal

- Scope is **public figures in their public role** and the documented entities around them.
  Relatives and business partners appear only through documented ties to a public figure.
- No scraping of private individuals' social media.
- Every published claim must be traceable to its documents. A pattern match is not an accusation.
- Processing relies on the journalistic and public-interest provisions of GDPR and Romanian Law
  190/2018. Get legal advice before publishing.
- Respect each source's terms and rate limits.

---

## 9. Roadmap

| Iteration | Scope                                                                                      |
|-----------|--------------------------------------------------------------------------------------------|
| 1 ✓       | Schema registry, SQLite store, time model, JSON import, GEXF and Obsidian export, fictional sample data |
| **2** ✓   | Taxation: OpenSanctions deputies, cdep.ro tax bills, initiators, nominal votes, dated party membership; cached raw documents; node merging; colored Obsidian vault with vote tallies |
| 3         | Entity resolution; company data (ONRC open data on data.gov.ro)                            |
| **3a** ✓  | Personal and work ties: committees, CVs (schools), declarations of interests (companies, associations), Wikidata (birthplace, schools, family); groups with stability and party mix |
| 4         | ANI declarations of assets; SEAP contracts                                                 |
| 5         | Cluster tracking over time, edge clusters, cluster cards                                   |
| 6         | Pattern engine (YAML motifs)                                                               |
| 7         | Web viewer with time slider, path finder and cluster views                                 |
