"""Senate debates: the plenary stenograms of senat.ro (PDF), one document per speech.

The stenograms page lists the year's sittings as PDFs (PAGINI/Stenograme/Stenograme_<year>/Plen/…);
other years come from the same page's year form (an ASP.NET postback). In the PDFs a speech starts
with a line "Domnul Mircea Abrudean:" or "Doamna …:". Senators are tied to the graph by exact name,
only where the name belongs to one person (the Senate shares no id with the graph's sources).
"""

from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Callable

from bs4 import BeautifulSoup

from ..sources.common import SENATE_ID
from ..sources.fetch import Fetcher
from .index import NewsIndex
from .mentions import fold

BASE = "https://www.senat.ro"
PAGE = BASE + "/stenogramecalendar.aspx?Plen=1"  # the page's year form posts back here
# Stenograme_2026/Plen/26.12.16_1.pdf from 2021 on; Stenograme2018/18.01.29 comuna.pdf before.
_PDF = re.compile(r"Stenograme_?(\d{4})/(?:Plen/)?(\d{2})\.(\d{2})\.(\d{2})[^/]*\.pdf$", re.I)
_SPEAKER = re.compile(r"^(?:Domnul|Doamna)\s+([A-ZĂÂÎȘŞȚŢ][^\n:]{2,60}?)\s*:\s*", re.M)


def sittings(body: bytes) -> list[tuple[str, str]]:
    """(pdf url, yyyy-mm-dd) for every plenary stenogram linked on the page."""
    soup = BeautifulSoup(body, "html.parser")
    out = []
    for a in soup.find_all("a", href=True):
        m = _PDF.search(a["href"])
        if m:
            year, yy, mm, dd = m.groups()
            url = BASE + "/" + a["href"].lstrip("/").replace(" ", "%20")
            out.append((url, f"{year}-{mm}-{dd}"))
    return sorted(set(out), key=lambda x: x[1], reverse=True)


def year_form(body: bytes, year: int) -> dict[str, str]:
    """The postback that shows another year's stenograms."""
    soup = BeautifulSoup(body, "html.parser")
    data = {i["name"]: i.get("value", "") for i in soup.find_all("input", attrs={"type": "hidden"})
            if i.get("name", "").startswith("__")}  # ASP.NET state only; menu fields change the page
    for i in soup.find_all("input"):
        name = i.get("name") or ""
        if name.endswith("StenogrameCalendar$txtAn"):
            data[name] = str(year)
        elif name.endswith("StenogrameCalendar$Button2"):
            data[name] = i.get("value", "OK")
    return data


def pdf_text(body: bytes) -> str:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(body))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def split_speeches(text: str) -> list[dict[str, str]]:
    marks = list(_SPEAKER.finditer(text))
    speeches = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        body = re.sub(r"[ \t]+", " ", text[m.end():end])
        body = re.sub(r"\n\s*\n+", "\n\n", body).strip()
        name = re.sub(r"\s+", " ", m.group(1)).strip()
        if len(body) >= 80:
            speeches.append({"speaker": name, "text": body})
    return speeches


def senators_by_name(store) -> dict[str, str]:
    """Folded name -> person id, for people who sat in the Senate, where the name is unique."""
    seats = {e.source for e in store.iter_edges(types=["HOLDS_ROLE", "MEMBER_OF"]) if e.target == SENATE_ID}
    owners: dict[str, set[str]] = {}
    for node in store.iter_nodes(["Person"]):
        if node.id in seats:
            for name in {node.label, *node.aliases}:
                owners.setdefault(" ".join(fold(name).split()), set()).add(node.id)
    return {name: next(iter(ids)) for name, ids in owners.items() if len(ids) == 1}


def crawl_senate(index: NewsIndex, senators: dict[str, str], years: list[int], raw_dir: str | Path = "raw",
                 delay: float = 2.0, max_sittings: int | None = None,
                 log: Callable[[str], None] = print) -> dict[str, int]:
    fetcher = Fetcher(Path(raw_dir) / "senat", delay=delay, retries=2, timeout=90)
    run_id = index.start_run("senate", "senat.ro")
    totals = {"sittings": 0, "speeches": 0, "linked": 0}
    try:
        fetcher.refresh = True
        page = fetcher.get(PAGE).path.read_bytes()
        fetcher.refresh = False
        for year in sorted(years, reverse=True):
            body = page
            if not any(day.startswith(str(year)) for _, day in sittings(page)[:1]):
                fetcher.refresh = year >= max(years)
                body = fetcher.get(PAGE, data=year_form(page, year)).path.read_bytes()
                fetcher.refresh = False
            for url, day in [s for s in sittings(body) if s[1].startswith(str(year))]:
                if max_sittings is not None and totals["sittings"] >= max_sittings:
                    break
                if index.has(url + "#1"):
                    continue
                try:
                    text = pdf_text(fetcher.get(url, suffix=".pdf").path.read_bytes())
                except Exception:  # noqa: BLE001 - a broken PDF must not stop the year
                    continue
                totals["sittings"] += 1
                for n, speech in enumerate(split_speeches(text), 1):
                    person = senators.get(" ".join(fold(speech["speaker"]).split()))
                    doc = index.add(url=f"{url}#{n}", source="senat-steno", crawler="senate", kind="official",
                                    tier=1, title=f"{speech['speaker']}: Senat, ședința din {day}", published=day,
                                    text=speech["text"], extra={"speaker": speech["speaker"], "person": person})
                    totals["speeches"] += 1
                    if doc and person:
                        index.set_speaker(doc, person)
                        totals["linked"] += 1
            log(f"senate {year}: {totals['sittings']} sittings, {totals['speeches']} speeches so far")
        index.finish_run(run_id, "ok", totals["sittings"], totals["speeches"],
                         f"{totals['linked']} speeches tied to a senator in the graph")
    except Exception as exc:  # noqa: BLE001
        index.finish_run(run_id, "failed", totals["sittings"], totals["speeches"], f"{type(exc).__name__}: {exc}")
        raise
    return totals
