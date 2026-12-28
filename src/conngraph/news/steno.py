"""Parliament debates: the Chamber of Deputies' stenograms (cdep.ro), one document per speech.

cdep.ro publishes the full transcript of every plenary sitting. Each speaker's name links to their
profile (structura2015.mp?idm=…&cam=…&leg=…), the same profile the graph's people come from, so a
speech is tied to its person by that link, not by name.

Calendar: steno2015.calendar?cam=2&an=<year> lists sitting days; steno2015.data?cam=2&dat=<yyyymmdd>
lists the sittings of a day; steno2015.stenograma?ids=<n>&idl=1 is a whole sitting.
"""

from __future__ import annotations

import re
import urllib.parse
from pathlib import Path
from typing import Callable

from bs4 import BeautifulSoup

from ..sources.fetch import Fetcher
from .index import NewsIndex

BASE = "https://www.cdep.ro"
CALENDAR = BASE + "/ords/pls/steno/steno2015.calendar?cam={cam}&an={year}&TIP=0&idl=1"
_DAY = re.compile(r"steno2015\.data\?cam=(\d)&dat=(\d{8})")
_SITTING = re.compile(r"steno2015\.stenograma\?ids=(\d+)&idl=1$")
_PROFILE = re.compile(r"structura2015\.mp\?(?=.*idm=(\d+))(?=.*cam=(\d))(?=.*leg=(\d{4}))")
_MARK = "\u0000SPEAKER:"


def profile_index(store) -> dict[tuple[str, str, str], str]:
    """(idm, cam, leg) of a cdep.ro profile -> person node id, from the sources on the graph's edges."""
    found: dict[tuple[str, str, str], str] = {}
    for edge in store.iter_edges():
        for ev in edge.evidence or []:
            url = ev.get("url", "") if isinstance(ev, dict) else getattr(ev, "url", "")
            m = _PROFILE.search(url or "")
            if m and edge.source.startswith("person:"):
                found.setdefault(m.groups(), edge.source)
    return found


def parse_sitting(body: bytes) -> tuple[str, list[dict[str, str]]]:
    """The sitting's title and its speeches: [{speaker, idm, cam, leg, text}]."""
    soup = BeautifulSoup(body, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    main = soup.find(id="olddiv") or soup.body or soup
    for a in main.find_all("a", href=True):
        m = _PROFILE.search(a["href"])
        if m:
            idm, cam, leg = m.groups()
            a.replace_with(f"\n{_MARK}{idm}|{cam}|{leg}|{a.get_text(' ', strip=True)}\n")
    text = main.get_text("\n")
    speeches = []
    for chunk in text.split(_MARK)[1:]:
        head, _, rest = chunk.partition("\n")
        idm, cam, leg, name = (head.split("|", 3) + ["", "", "", ""])[:4]
        body_text = re.sub(r"^\s*:\s*", "", rest)
        body_text = re.sub(r"\.{5,}", "", body_text)
        body_text = re.sub(r"[ \t]+", " ", body_text)
        body_text = re.sub(r"\n\s*\n+", "\n\n", body_text).strip()
        name = re.sub(r"^(Domnul|Doamna|Domnului|Doamnei)\s+", "", name.strip())
        if len(body_text) >= 80:
            speeches.append({"speaker": name, "idm": idm, "cam": cam, "leg": leg, "text": body_text})
    return title, speeches


def crawl_stenograms(index: NewsIndex, profiles: dict[tuple[str, str, str], str], years: list[int],
                     raw_dir: str | Path = "raw", delay: float = 2.0, cam: str = "2",
                     max_sittings: int | None = None, log: Callable[[str], None] = print) -> dict[str, int]:
    fetcher = Fetcher(Path(raw_dir) / "steno", delay=delay, retries=2)
    run_id = index.start_run("steno", "cdep.ro")
    totals = {"days": 0, "sittings": 0, "speeches": 0, "linked": 0, "failed": 0}
    try:
        for year in years:
            fetcher.refresh = year >= max(years)  # this year's calendar still grows
            cal = BeautifulSoup(fetcher.get(CALENDAR.format(cam=cam, year=year)).path.read_bytes(), "html.parser")
            fetcher.refresh = False
            days = sorted({m.group(2) for a in cal.find_all("a", href=True) if (m := _DAY.search(a["href"]))},
                          reverse=True)
            for day in days:
                if max_sittings is not None and totals["sittings"] >= max_sittings:
                    break
                totals["days"] += 1
                try:
                    page = fetcher.get(f"{BASE}/ords/pls/steno/steno2015.data?cam={cam}&dat={day}&idl=1")
                except OSError:
                    totals["failed"] += 1
                    continue
                soup = BeautifulSoup(page.path.read_bytes(), "html.parser")
                sittings = sorted({m.group(1) for a in soup.find_all("a", href=True)
                                   if (m := _SITTING.search(a["href"]))})
                for ids in sittings:
                    url = f"{BASE}/ords/pls/steno/steno2015.stenograma?ids={ids}&idl=1"
                    if index.has(url + "#1"):
                        continue
                    try:
                        title, speeches = parse_sitting(fetcher.get(url).path.read_bytes())
                    except OSError:
                        totals["failed"] += 1  # the server's error on one sitting: try it next run
                        continue
                    totals["sittings"] += 1
                    published = f"{day[:4]}-{day[4:6]}-{day[6:]}"
                    for n, speech in enumerate(speeches, 1):
                        person = profiles.get((speech["idm"], speech["cam"], speech["leg"]))
                        doc = index.add(url=f"{url}#{n}", source="cdep-steno", crawler="steno", kind="official",
                                        tier=1, title=f"{speech['speaker']}: {title}", published=published,
                                        text=speech["text"],
                                        extra={"speaker": speech["speaker"], "person": person,
                                               "profile": f"idm={speech['idm']}&cam={speech['cam']}&leg={speech['leg']}"})
                        totals["speeches"] += 1
                        if doc and person:
                            index.set_speaker(doc, person)
                            totals["linked"] += 1
            log(f"steno {year}: {totals['sittings']} sittings, {totals['speeches']} speeches so far")
        index.finish_run(run_id, "ok", totals["sittings"], totals["speeches"],
                         f"{totals['days']} days; {totals['linked']} speeches tied to a person in the graph; "
                         f"{totals['failed']} pages the server could not give (retried next run)")
    except Exception as exc:  # noqa: BLE001
        index.finish_run(run_id, "failed", totals["sittings"], totals["speeches"], f"{type(exc).__name__}: {exc}")
        raise
    return totals
