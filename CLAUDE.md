# conngraph: working rules

A time-aware connection graph of Romanian political actors. Every edge has evidence; types are
defined in `schema/`. See README.md and SPEC.md.

## Researching a person (dossiers)

Hand research on a person goes in `data/manual/cases.yaml` and is imported with
`conngraph import data/manual/cases.yaml`. The focus person gets `dossier: <slug>` and a vault of
their own: `conngraph export obsidian exports/<slug>-vault --around <id> --only-connected`. The other
vaults are exported with `--no-dossiers`.

1. **Picture.** Claude picks a photo for every public person it researches (the user does not):
   `photo_url` and `photo_credit`. In this order: Wikidata's image (P18, a Wikimedia Commons file:
   `https://commons.wikimedia.org/wiki/Special:FilePath/<file>?width=300`, credit
   "Wikimedia Commons, File:<file>"); an official portrait (cdep.ro, senat.ro, gov.ro), credited to the
   site; else the lead photo (`og:image`) of a press article about that person, credited to the outlet
   ("Spotmedia.ro (photo from its article on him)"). Download it to the scratchpad and look at it
   before using it: it must show that person, alone or clearly. Press photos stay links shown from the
   outlet's site (never committed as files). Never a photo from a private account. Claude cannot run
   image searches such as Google Images. If a site answers 429 (too many requests), move on to another.
2. **First connections.** When research finds a person directly connected to the focus person,
   research them too, one level deep: who they are, their public roles with dates, a photo, and how
   they connect. Give them a `summary` and edges with sources. Do not go on to *their* connections
   unless asked.
   Research on first connections goes in their `dossier_summary` (shown only in a vault built around
   a person), so the focus person is not named in the topic vaults; `summary` is for the focus person.
3. **Links in text.** Whenever a summary or note mentions a person, institution, organisation, place,
   party, election or case that has a page, write it as an Obsidian link to that page:
   `[[Marcian Bleahu]]`, or `[[George-Nicolae Simion|George Simion]]` when the page name differs from
   the name in the text. Create the page (node) if it does not exist yet. The page name is the node
   label; the export points `[[label]]` at the right page (even when the file name gets a suffix, such
   as "Brașov (place-Q82174)") and turns links to pages a vault does not hold into plain text.
4. **Sources.** Every fact needs a source on its edge (`evidence`), or in the summary as a fact the
   sources give. Mark facts that could not be checked ("not checked against UN records"). Prefer
   court, electoral and official records, then established press, then Wikipedia.
5. **Who is named.** Only people with a public role, plus relatives named by credible press. A
   relative who is not a public figure gets `is_public_figure: false`, no photo and no further
   research. Never minors. Co-defendants and other private persons are not named.
6. **Accusations.** A charge is an accusation until a final verdict: record it on DEFENDANT_IN and the
   Case status, never as a fact about the person, and say when the person denies it.
7. **Separation.** Dossier facts (cases layer and the person's own edges) stay in the dossier vault:
   the focus person is not the center of the tax or power vaults (no page, no dossier ties there). Being
   named in them is fine, e.g. in "In the press" or "Named together with" on someone else's note.

## Data and privacy

- Real data stays out of git: `raw/`, `data/imports/`, `data/*.db`, `exports/`, `data/manual/family.yaml`.
- `data/manual/cases.yaml` is in git and the repository is public: everything in it is published.
- Never put the user's personal details in requests to outside services. Generic User-Agent only.
- No scraping of private individuals' social media; contact details in CVs and declarations are never read.

<!-- Add more rules below. -->
