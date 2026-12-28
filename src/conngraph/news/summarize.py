"""A press summary of a person, written by a local model (Ollama on this machine; nothing leaves it).

The model gets numbered passages (one per article, newest first, tier 1-2 outlets, no satire) and must
return short facts, each with the passages that support it. Facts without a valid passage are dropped.
The rules in CLAUDE.md go into the prompt: accusations stay accusations, denials are said, private
persons are not named. Summaries are stored in data/news.db (table summaries) and shown in the vault as
machine-made, with a link to the source of each fact.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import urllib.request
from typing import Callable

from .people import picture

OLLAMA = "http://localhost:11434/api/generate"
DEFAULT_MODEL = "qwen3.5:9b"

SCHEMA = """
CREATE TABLE IF NOT EXISTS summaries (
    node_id TEXT PRIMARY KEY,
    model TEXT NOT NULL,
    made_at TEXT NOT NULL,
    input_hash TEXT NOT NULL,
    facts TEXT NOT NULL            -- JSON: [{fact, date, kind, sources: [{url, source, published}]}]
);
"""

KINDS = ["role", "action", "statement", "accusation", "relationship", "event"]
OUTPUT = {
    "type": "object",
    "properties": {"facts": {"type": "array", "items": {
        "type": "object",
        "properties": {"fact": {"type": "string"}, "date": {"type": "string"},
                       "kind": {"type": "string", "enum": KINDS},
                       "passages": {"type": "array", "items": {"type": "integer"}}},
        "required": ["fact", "kind", "passages"]}}},
    "required": ["facts"],
}

PROMPT = """Ești un asistent de documentare. Mai jos sunt pasaje numerotate din presă care îl/o numesc pe {name}.
Scrie între 5 și 12 fapte despre {name}, fiecare o propoziție scurtă în română, cu data (AAAA-LL-ZZ, din pasaj)
și numerele pasajelor care o susțin.

Reguli:
- Folosește DOAR ce scrie în pasaje. Nu adăuga nimic din altă parte.
- O acuzație, o anchetă sau un dosar rămâne acuzație până la o hotărâre definitivă: scrie „este acuzat că”,
  „procurorii susțin că”, „este cercetat pentru”. Dacă pasajul spune că persoana neagă, spune și asta.
- Nu numi persoane private (oameni de afaceri, inculpați sau martori fără funcție publică, rude): descrie-le prin rol.
- Lasă deoparte opiniile jurnaliștilor și ale comentatorilor; păstrează faptele și declarațiile lui {name}.
- Nu repeta același fapt. Pune întâi faptele cele mai importante.
- kind: role (funcție), action (ce a făcut), statement (ce a declarat), accusation (acuzație/anchetă),
  relationship (legătură cu altă persoană sau organizație), event (eveniment).

Pasaje:
{passages}
"""


CHECK = {
    "type": "object",
    "properties": {"checks": {"type": "array", "items": {
        "type": "object",
        "properties": {"n": {"type": "integer"}, "about_person": {"type": "boolean"},
                       "supported": {"type": "boolean"}},
        "required": ["n", "about_person", "supported"]}}},
    "required": ["checks"],
}

CHECK_PROMPT = """Verifică fiecare afirmație despre {name} față de pasajele indicate.
Pentru fiecare afirmație răspunde:
- about_person: true doar dacă afirmația este despre {name} însuși/însăși (nu despre altă persoană numită în pasaj);
- supported: true doar dacă pasajele indicate spun exact asta.

Pasaje:
{passages}

Afirmații:
{facts}
"""


def ensure_table(db: sqlite3.Connection) -> None:
    db.executescript(SCHEMA)


def ask(prompt: str, model: str = DEFAULT_MODEL, timeout: int = 600, output: dict = OUTPUT) -> dict:
    body = json.dumps({"model": model, "prompt": prompt, "stream": False, "format": output, "think": False,
                       "options": {"temperature": 0, "num_ctx": 8192}}).encode("utf-8")
    request = urllib.request.Request(OLLAMA, body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(json.loads(response.read())["response"])


def summarize(db: sqlite3.Connection, node_id: str, label: str, model: str = DEFAULT_MODEL,
              max_passages: int = 30, force: bool = False) -> list[dict] | None:
    ensure_table(db)
    pic = picture(db, node_id, label, passages=max_passages, quotes=8)
    passages = sorted(pic.passages + pic.quotes, key=lambda p: p.published or "", reverse=True)[:max_passages]
    if len(passages) < 3:
        return None
    numbered = "\n".join(f"[{i}] ({(p.published or '')[:10]}, {p.source}) {p.text}" for i, p in enumerate(passages, 1))
    digest = hashlib.sha256((model + numbered).encode("utf-8")).hexdigest()
    row = db.execute("SELECT input_hash, facts FROM summaries WHERE node_id = ?", (node_id,)).fetchone()
    if row and row[0] == digest and not force:
        return json.loads(row[1])
    reply = ask(PROMPT.format(name=label, passages=numbered), model)
    items = [i for i in reply.get("facts", []) if (i.get("fact") or "").strip()]
    # Second reading: is each fact about this person, and do its passages say it? Drop the rest.
    listed = "\n".join(f"{n}. {i['fact']} (pasaje: {', '.join(map(str, i.get('passages', [])))})"
                        for n, i in enumerate(items, 1))
    checks = ask(CHECK_PROMPT.format(name=label, passages=numbered, facts=listed), model, output=CHECK)
    keep = {c.get("n") for c in checks.get("checks", []) if c.get("about_person") and c.get("supported")}
    facts = []
    for n, item in enumerate(items, 1):
        if n not in keep:
            continue
        refs = [passages[i - 1] for i in item.get("passages", []) if isinstance(i, int) and 1 <= i <= len(passages)]
        text = (item.get("fact") or "").strip()
        if not refs or not text:
            continue  # a fact without a passage behind it is not kept
        facts.append({"fact": text, "date": (item.get("date") or refs[0].published or "")[:10],
                      "kind": item.get("kind"),
                      "sources": [{"url": p.url, "source": p.source, "published": (p.published or "")[:10]}
                                  for p in refs[:3]]})
    with db:
        db.execute("INSERT OR REPLACE INTO summaries (node_id, model, made_at, input_hash, facts) VALUES (?,?,?,?,?)",
                   (node_id, model, time.strftime("%Y-%m-%d %H:%M"), digest, json.dumps(facts, ensure_ascii=False)))
    return facts


def summarize_many(db: sqlite3.Connection, people: list[tuple[str, str]], model: str = DEFAULT_MODEL,
                   log: Callable[[str], None] = print) -> dict[str, int]:
    totals = {"people": 0, "facts": 0, "skipped": 0, "failed": 0}
    started = time.monotonic()
    for n, (node_id, label) in enumerate(people, 1):
        try:
            facts = summarize(db, node_id, label, model)
        except Exception as exc:  # noqa: BLE001 - one failure must not stop the rest
            totals["failed"] += 1
            log(f"summarize {label}: failed ({type(exc).__name__}: {exc})")
            continue
        if facts is None:
            totals["skipped"] += 1
            continue
        totals["people"] += 1
        totals["facts"] += len(facts)
        if n % 10 == 0:
            log(f"summarize: {n}/{len(people)} people, {totals['facts']} facts, "
                f"{(time.monotonic() - started) / 60:.0f} min")
    return totals
