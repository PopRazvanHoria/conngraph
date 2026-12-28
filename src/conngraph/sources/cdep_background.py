"""Who sits with whom, where they studied, and what they belong to: from cdep.ro profiles.

Three kinds of pages, all reached from a member's profile:
  - the profile itself: committees, friendship groups and delegations (with roles);
  - the CV (``&pag=0``): education with years, and the place of birth as written;
  - the declaration of interests (``&pag=6`` and its PDF): company shares, board seats,
    associations, foundations, unions and professional bodies.

Only these facts are kept. CVs and declarations also hold e-mails, home addresses and
personal codes; none of that is read into the graph.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from bs4 import BeautifulSoup, NavigableString, Tag

from .common import clean, day_month_year, dotted_date, month_year, slug

BASE = "https://www.cdep.ro"

# --- committees, friendship groups, delegations (profile page) -----------------------------

_BODY_LINK = re.compile(r"structura2015\.(co|pr|dp)\?(?:.*?)(?:idc|idg)=(\d+)")
BODY_KINDS = {"co": "committee", "pr": "friendship_group", "dp": "delegation"}


def parse_bodies(html: str) -> list[dict[str, Any]]:
    """Committees, friendship groups and delegations listed on a profile, with the role if any."""
    soup = BeautifulSoup(html, "html.parser")
    found, seen = [], set()
    for a in soup.find_all("a", href=True):
        match = _BODY_LINK.search(a["href"])
        if not match or not clean(a.get_text()):
            continue
        kind, body_id = BODY_KINDS[match.group(1)], match.group(2)
        if (kind, body_id) in seen:
            continue
        seen.add((kind, body_id))
        role, start, end = _role_and_dates(_role_after(a))
        found.append({"kind": kind, "id": body_id, "name": clean(a.get_text()),
                      "url": BASE + a["href"] if a["href"].startswith("/") else a["href"],
                      "role": role, "from": start, "to": end})
    return found


def _role_and_dates(text: str | None) -> tuple[str | None, str | None, str | None]:
    """'Vicepreședinte (din mar. 2022)' -> ('Vicepreședinte', '2022-03', None)."""
    if not text:
        return None, None, None
    start = end = None
    for match in re.finditer(r"\(([^)]*)\)", text):
        inside = match.group(1).lower()
        for part in re.split(r"[;,]", inside):
            when = month_year(part)
            if not when:
                continue
            if re.search(r"p[âa]n[ăa]", part):
                end = when
            elif "din" in part:
                start = when
    role = clean(re.sub(r"\([^)]*\)", "", text)).strip(" -") or None
    return role, start, end


def _role_after(a: Tag) -> str | None:
    """The ' - Secretar' written after a link, in the same table row or before the next line break."""
    row = a.find_parent("tr")
    if row is not None and len(row.find_all("a")) == 1:
        text = clean(row.get_text(" ")).replace(clean(a.get_text(" ")), "", 1)
    else:
        parts = []
        for sibling in a.next_siblings:
            if isinstance(sibling, Tag) and sibling.name in ("a", "br"):
                break
            parts.append(sibling if isinstance(sibling, NavigableString) else sibling.get_text(" "))
        text = clean(" ".join(parts))
    text = re.sub(r"^[\s\-–]+", "", text).strip()
    return text or None


# --- CV ------------------------------------------------------------------------------------

_SCHOOL = re.compile(
    r"(Liceul|Liceului|Colegiul|Grupul [ȘS]colar|Grup [ȘS]colar|[ȘS]coala Normal[ăa]|Seminarul|"
    r"Universit(?:atea|[ăa][țţt]ii|y|[ée])\b|Academi(?:a|ei)\b|Institutul|A\.?S\.?E\.?\b|S\.?N\.?S\.?P\.?A\.?\b|Politehnica|Facultatea)",
    re.I)
_HIGH_SCHOOL = re.compile(r"\b(Liceul|Liceului|Colegiul|Grupul [ȘS]colar|Grup [ȘS]colar|[ȘS]coala Normal[ăa]|Seminarul)\b",
                          re.I)
# A school in its own right (a faculty line belongs with its university).
_STRONG_SCHOOL = re.compile(r"Universit(?:atea|[ăa][țţt]ii|y)|Academi(?:a|ei)\b|A\.?S\.?E\.?\b|Politehnica|Liceul|Colegiul|"
                            r"Grup(?:ul)? [ȘS]colar|Seminarul|[ȘS]coala Normal", re.I)
_YEAR = r"(?:19|20)\d\d"
_DATE_PREFIX = r"(?:[A-Za-zăâîșțĂÂÎȘȚ]{3,10}\.?\s+|\d{1,2}[./-](?:\d{1,2}[./-])?)?"
_PERIOD = re.compile(rf"^(?:Perioada\s*:?\s*)?{_DATE_PREFIX}({_YEAR})"
                     rf"(?:\s*(?:[-–]|până în|pana in)\s*{_DATE_PREFIX}({_YEAR}|prezent|present|în prezent))?(?!\d)",
                     re.I)
_SECTION_START = re.compile(r"^(educa[țt]ie|studii)\b", re.I)
_SECTION_END = re.compile(
    r"^(aptitudini|competen[țt]e (personale|lingvistice|digitale|[șs]i)|limb(a|i|ile)\b|alte informa|"
    r"experien[țt]a|activitate(a)? profesional|func[țt]ii|apartenen|premii|distinc|publica[țt]ii|permis|"
    r"cursuri|calific[ăa]ri\s*$|informa[țt]ii (personale|suplimentare))", re.I)


def parse_cv(html: str) -> dict[str, Any]:
    """Education entries (period, school, level, detail) and the place of birth as written."""
    soup = BeautifulSoup(html, "html.parser")
    lines = [clean(x) for x in soup.get_text("\n").split("\n")]
    lines = [x for x in lines if x]
    return {"birthplace": _birthplace(lines), "education": _education(lines)}


def _birthplace(lines: list[str]) -> str | None:
    for i, line in enumerate(lines):
        low = line.lower()
        if "locul na" in low:
            after = line.split(":", 1)[1] if ":" in line else ""
            value = after if len(after.strip()) > 2 else (lines[i + 1] if i + 1 < len(lines) else "")
            # "20 octombrie 1979, Slobozia, județul Ialomița" -> "Slobozia, județul Ialomița"
            value = re.sub(rf"^\s*(\d{{1,2}}[\s./-]+[\wăâîșț.]+[\s./-]+{_YEAR}|{_YEAR})\s*[,;]?\s*", "", value)
            value = clean(value).strip(" ,;.")
            if value and len(value) < 120 and not re.match(r"^(na[țt]ionalitate|data|cet[ăa][țt]enie)", value, re.I):
                return value
    return None


def _education(lines: list[str]) -> list[dict[str, Any]]:
    start = next((i for i, x in enumerate(lines) if _SECTION_START.match(x) and len(x) < 60), None)
    if start is None:
        return []
    entries: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in lines[start + 1:]:
        if len(line) < 60 and _SECTION_END.match(line) and not _SCHOOL.search(line):
            break
        period = _PERIOD.match(line)
        if period:
            to = period.group(2)
            current = {"from": period.group(1),
                       "to": _to_year(to) or ("present" if to else None),
                       "lines": [line[period.end():].strip(" -–,;")]}
            entries.append(current)
        elif current is None or (_STRONG_SCHOOL.search(line) and any(_STRONG_SCHOOL.search(x) for x in current["lines"])):
            # Formats without years: each school line is its own entry.
            current = {"from": None, "to": None, "lines": [line]}
            entries.append(current)
        else:
            current["lines"].append(line)
    result = []
    for entry in entries:
        lines_ = [x for x in entry["lines"] if x]
        school = _pick_school(lines_)
        if not school:
            continue
        text = " / ".join(lines_)
        result.append({"from": entry["from"], "to": entry["to"], "school": school,
                       "level": _level(text), "detail": text[:200]})
    return result


def _to_year(value: str | None) -> str | None:
    return value if value and value[:2] in ("19", "20") else None


def _pick_school(lines: list[str]) -> str | None:
    """The line naming the school; a university beats a bare faculty."""
    candidates = [x for x in lines if _SCHOOL.search(x) and not x.lower().startswith(("calificare", "nivelul"))]
    if not candidates:
        return None
    for line in candidates:
        if re.search(r"Universitat|Academia|A\.?S\.?E\.?\b|Politehnica|Liceul|Colegiul|Grup|Seminarul|Normal",
                     line, re.I):
            return line
    return candidates[0]


def _level(text: str) -> str:
    low = text.lower()
    if re.search(r"doctor", low):
        return "doctorate"
    if re.search(r"master|masterat|aprofundate", low):
        return "master"
    if _HIGH_SCHOOL.search(text) or "bacalaureat" in low:
        return "high_school"
    if re.search(r"licen[țt]|universit|facultat|inginer|economist|jurist|academi", low):
        return "bachelor"
    return "other"


# School names: one key per school, so that "Universitatea din București", "Univ. București"
# and the Wikidata label "Universitatea din București" meet in one node.
UNIVERSITY_ALIASES = [
    (r"studii economice|\bA\.?S\.?E\.?\b|\base\b", "Academia de Studii Economice din București"),
    (r"politehnica.*timi|timi.*politehnica", "Universitatea Politehnica Timișoara"),
    (r"politehnica", "Universitatea Politehnica din București"),
    (r"studii politice|s\.?n\.?s\.?p\.?a", "Școala Națională de Studii Politice și Administrative"),
    (r"cuza", "Universitatea „Alexandru Ioan Cuza” din Iași"),
    (r"babe[șs][\s-]*bolyai", "Universitatea Babeș-Bolyai"),
    (r"lucian blaga", "Universitatea „Lucian Blaga” din Sibiu"),
    (r"ovidius", "Universitatea „Ovidius” din Constanța"),
    (r"dun[ăa]rea de jos", "Universitatea „Dunărea de Jos” din Galați"),
    (r"[șs]tefan cel mare", "Universitatea „Ștefan cel Mare” din Suceava"),
    (r"transilvania", "Universitatea Transilvania din Brașov"),
    (r"spiru haret", "Universitatea Spiru Haret"),
    (r"dimitrie cantemir", "Universitatea Creștină „Dimitrie Cantemir”"),
    (r"titu maiorescu", "Universitatea „Titu Maiorescu”"),
    (r"nicolae titulescu", "Universitatea „Nicolae Titulescu”"),
    (r"andrei [șs]aguna", "Universitatea „Andrei Șaguna”"),
    (r"vasile goldi[șs]", "Universitatea de Vest „Vasile Goldiș” din Arad"),
    (r"aurel vlaicu", "Universitatea „Aurel Vlaicu” din Arad"),
    (r"petru maior", "Universitatea „Petru Maior” din Târgu Mureș"),
    (r"constantin br[âa]ncu[șs]i", "Universitatea „Constantin Brâncuși” din Târgu Jiu"),
    (r"valahia", "Universitatea Valahia din Târgoviște"),
    (r"petrol[\s-]*gaze", "Universitatea Petrol-Gaze din Ploiești"),
    (r"bogdan vod[ăa]", "Universitatea „Bogdan Vodă” din Cluj-Napoca"),
    (r"eftimie murgu", "Universitatea „Eftimie Murgu” din Reșița"),
    (r"1 decembrie 1918", "Universitatea „1 Decembrie 1918” din Alba Iulia"),
    (r"vasile alecsandri", "Universitatea „Vasile Alecsandri” din Bacău"),
    (r"gheorghe asachi", "Universitatea Tehnică „Gheorghe Asachi” din Iași"),
    (r"carol davila", "Universitatea de Medicină și Farmacie „Carol Davila”"),
    (r"grigore t\.? popa", "Universitatea de Medicină și Farmacie „Grigore T. Popa” Iași"),
    (r"iuliu ha[țt]ieganu", "Universitatea de Medicină și Farmacie „Iuliu Hațieganu”"),
    (r"victor babe[șs]", "Universitatea de Medicină și Farmacie „Victor Babeș”"),
    (r"de vest.*timi|vest din timi", "Universitatea de Vest din Timișoara"),
    (r"tehnic[ăa].*cluj", "Universitatea Tehnică din Cluj-Napoca"),
    (r"de construc[țt]ii", "Universitatea Tehnică de Construcții București"),
    (r"agronomic|[șs]tiin[țt]e agricole|usamv", "Universitatea de Științe Agricole și Medicină Veterinară"),
    (r"academia de poli[țt]ie|cuza.*poli[țt]ie", "Academia de Poliție „Alexandru Ioan Cuza”"),
    (r"na[țt]ional[ăa] de informa[țt]ii", "Academia Națională de Informații „Mihai Viteazul”"),
    (r"tehnic[ăa] militar[ăa]", "Academia Tehnică Militară"),
    (r"na[țt]ional[ăa] de ap[ăa]rare", "Universitatea Națională de Apărare „Carol I”"),
    (r"ecologic[ăa]", "Universitatea Ecologică din București"),
    (r"rom[âa]no[\s-]*american[ăa]", "Universitatea Româno-Americană"),
    (r"hyperion", "Universitatea Hyperion"),
    (r"athenaeum", "Universitatea Athenaeum"),
    (r"br[âa]ncoveanu", "Universitatea „Constantin Brâncoveanu” din Pitești"),
    (r"petre andrei", "Universitatea „Petre Andrei” din Iași"),
    (r"george bacovia", "Universitatea „George Bacovia” din Bacău"),
    (r"mihail kog[ăa]lniceanu", "Universitatea „Mihail Kogălniceanu” din Iași"),
    (r"danubius", "Universitatea Danubius din Galați"),
    (r"tibiscus", "Universitatea Tibiscus din Timișoara"),
    (r"avram iancu", "Universitatea „Avram Iancu” din Cluj-Napoca"),
    (r"din craiova|craiova", "Universitatea din Craiova"),
    (r"din oradea|oradea", "Universitatea din Oradea"),
    (r"din pite[șs]ti|pite[șs]ti", "Universitatea din Pitești"),
    (r"din bucure[șs]ti|universit\w* bucure[șs]ti", "Universitatea din București"),
]
_ALIASES = [(re.compile(p, re.I), name) for p, name in UNIVERSITY_ALIASES]
_UNIVERSITY_PART = re.compile(
    r"((?:Universit(?:atea|[ăa][țţt]ii|y|[ée])\b|Academi(?:a|ei)\b|Institutul|Politehnica|A\.?S\.?E\.?\b|S\.?N\.?S\.?P\.?A\.?\b)"
    r"[^,;/()]*)", re.I)
_HIGH_SCHOOL_PART = re.compile(  # the keywords in any case, the town capitalized
    r"((?i:Liceul|Liceului|Colegiul|Grupul [ȘS]colar|Grup [ȘS]colar|[ȘS]coala Normal[ăa]|Seminarul)"
    r"(?:(?!\s+(?i:din)\s)[^,;/()])*)"
    r"(?:\s*\([^)]*\))?(?:[,;]\s*|\s+(?i:din)\s+|\s+-\s+)(?:(?i:municipiul|ora[șs]ul|comuna|mun\.|or\.)\s+)?"
    r"([A-ZĂÂÎȘȚ][\wăâîșțĂÂÎȘȚ-]+(?:\s+(?:de|lui|pe)?\s*[A-ZĂÂÎȘȚ][\wăâîșțĂÂÎȘȚ-]+){0,2})")
_FACULTY_PART = re.compile(r"(Facultatea[^,;/()]*)[,;]\s*([A-ZĂÂÎȘȚ][\wăâîșțĂÂÎȘȚ-]+)")
_LABEL = re.compile(r"^.*?(numele|denumirea)[^:]*:\s*", re.I)


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()


def school_key(text: str) -> tuple[str, str, str] | None:
    """(node key, display name, kind) for a school written in a CV or a Wikidata label.

    High schools need a town: "Colegiul Național Mihai Eminescu" exists in a dozen towns.
    """
    text = clean(_LABEL.sub("", clean(text)))
    text = re.sub(r"(?i)univer[șş]it", lambda m: m.group(0)[:5] + "sit", text)
    # 'Colegiul Național “Spiru Haret” București': the town follows the closing quote.
    text = re.sub(r"[”\"“]\s*(?=[A-ZĂÂÎȘȚ][\wăâîșț-]+\s*[;.]?\s*$)", ", ", text)
    text = text.replace("„", "").replace("”", "").replace('"', "").replace("“", "")
    folded = _fold(text)
    if re.search(r"colegiul na[tț]ional de ap[aă]rare", folded):
        return "colegiul-national-de-aparare", "Colegiul Național de Apărare", "other"
    if _HIGH_SCHOOL.search(text):
        high = _HIGH_SCHOOL_PART.search(text)
        if not high:
            return None  # a high school without its town cannot be told apart from its namesakes
        name = clean(re.sub(r"\s+(nr\.?)\s*$", "", high.group(1))).strip(" -")
        town = high.group(2)
        if _fold(town) in ("romania", "judetul", "jud"):
            return None
        return f"{slug(name)}@{slug(town)}", f"{name}, {town}", "high_school"
    for pattern, canonical in _ALIASES:
        if pattern.search(folded):
            return slug(canonical), canonical, "university"
    part = _UNIVERSITY_PART.search(text)
    if part:
        name = re.sub(r"(?i)^universit[ăa][țţt]ii", "Universitatea", clean(part.group(1)).strip(" -."))
        if len(name.split()) >= 2:
            key = slug(re.sub(r"\b(din|de|a|al)\b", " ", name, flags=re.I))
            kind = "other" if re.match(r"institutul", _fold(name)) and not re.search(
                r"politehnic|medicin|agronom|teologic|arte|tehnic", _fold(name)) else "university"
            return key, name, kind
    faculty = _FACULTY_PART.search(text)
    if faculty:
        name, town = clean(faculty.group(1)), faculty.group(2)
        return f"{slug(name)}@{slug(town)}", f"{name}, {town}", "university"
    return None


# --- declaration of interests ---------------------------------------------------------------

_PDF_LINK = re.compile(r"/declaratii/[^\"']+\.pdf$", re.I)


def interests_pdf(html: str) -> tuple[str | None, str | None]:
    """(url of the newest declaration of interests, its date) from the profile's declarations page."""
    soup = BeautifulSoup(html, "html.parser")
    link = next((a["href"] for a in soup.find_all("a", href=True) if _PDF_LINK.search(a["href"])), None)
    heading = re.search(r"Declara\w+ de interese\s*-\s*(\d{2}\.\d{2}\.\d{4})", soup.get_text(" "))
    url = (BASE + link if link and link.startswith("/") else link)
    return url, dotted_date(heading.group(1)) if heading else None


_SECTION = re.compile(r"^\s*([1-5])\.\s+(Asociat|Calitatea)", re.M)
_ENTRY = re.compile(r"(?m)^\s*\d+\.\d+\s+")
_COMPANY = re.compile(r"\b(S\.?\s?R\.?\s?L\.?|S\.?\s?A\.?|S\.?C\.?|SNC|PFA|P\.F\.A\.?|I\.?I\.?|"
                      r"societate[a]? (?:comercial|civil)\w*|cabinet\w*|GIE)\b", re.I)
_ORG_KIND = [
    (re.compile(r"sindicat", re.I), "union"),
    (re.compile(r"funda[țţt]i", re.I), "foundation"),
    (re.compile(r"barou|colegiul (medicilor|farmacist|psiholog|consilier)|camera (notari|mediator|auditor|"
                r"consultan|expert)|ordinul|uniunea (na[țţt]ional[ăa] a )?(notari|colegiilor|avoca|arhitec|"
                r"executori)|corpul|profesional", re.I), "professional"),
    (re.compile(r"asocia[țţt]i|uniunea|liga|club|federa[țţt]i|societatea|organiza[țţt]ia|cerc|forum", re.I),
     "association"),
]
_ROLE_WORDS = re.compile(r"\b(Asociat|Ac[țţt]ionar|Membru|Fondator|Altele)\b", re.I)


def parse_interests(text: str) -> list[dict[str, Any]]:
    """Entries of sections 1 (shares, memberships), 2 (boards) and 3 (professional bodies, unions).

    Each entry: {"section", "name", "kind": company|organization, "org_kind", "role"}.
    Section 4 (party posts) and 5 (contracts) are left out: parties are already in the graph,
    and contracts need their own source.
    """
    text = text.replace("\xa0", " ")
    marks = [(m.start(), int(m.group(1))) for m in _SECTION.finditer(text)]
    entries = []
    for i, (start, section) in enumerate(marks):
        if section not in (1, 2, 3):
            continue
        end = marks[i + 1][0] if i + 1 < len(marks) else len(text)
        body = text[start:end]
        pieces = _ENTRY.split(body)[1:]
        for piece in pieces:
            entry = _interest_entry(clean(piece), section)
            if entry:
                entries.append(entry)
    return entries


def _interest_entry(piece: str, section: int) -> dict[str, Any] | None:
    if section == 3:
        name, _, role = piece.partition(" - ")
        role = role or None
    else:
        name, sep, rest = piece.partition(" - ")
        if not sep:  # no address: the name runs up to the role word
            match = _ROLE_WORDS.search(piece)
            name, rest = (piece[:match.start()], piece[match.start():]) if match else (piece, "")
        role = _board_role(rest) if section == 2 else _share_role(rest)
    name = re.sub(r"^\s*(S\.?C\.?)\s+", "", clean(name)).strip(" -,;")
    if len(name) < 3 or re.match(r"^partidul\b", name, re.I):
        return None
    org_kind = next((k for pattern, k in _ORG_KIND if pattern.search(name)), "other")
    shares = section == 1 and (role or "").lower() in ("asociat", "acționar", "acţionar", "actionar")
    if _COMPANY.search(name) or (shares and org_kind == "other"):
        kind, org_kind = "company", None  # a firm declared with shares, even without "SRL"
    else:
        kind = "organization"
    return {"section": section, "name": name, "kind": kind, "org_kind": org_kind,
            "role": clean(role)[:60] if role else None}


def _share_role(rest: str) -> str | None:
    match = _ROLE_WORDS.search(rest)
    return match.group(1).lower() if match else None


def _board_role(rest: str) -> str | None:
    """'Altele PRESEDINTE EXECUTIV - RON' -> 'PRESEDINTE EXECUTIV'; 'Membru Membru fondator - RON' -> 'Membru fondator'."""
    match = re.search(r"\b(?:Asociat|Ac[țţt]ionar|Membru|Fondator|Altele)\s+(.+?)\s+(?:[\d.,]+|-)\s*(?:RON|LEI|EUR)\b",
                      rest, re.I)
    return clean(match.group(1)) if match else None


def org_key(name: str) -> str:
    """One key per company or association, whatever the spelling: 'SC Alfa S.R.L.' = 'ALFA SRL'."""
    key = slug(name)
    key = re.sub(r"(^|-)(s-?c|s-?r-?l|s-?a|srl|sa)(?=-|$)", "", key)
    return re.sub(r"-+", "-", key).strip("-")


def place_text_key(text: str) -> tuple[str, str | None]:
    """('Slobozia', 'ialomita') from 'Slobozia, județul Ialomița' (locality, county slug)."""
    text = clean(text)
    county = None
    match = re.search(r"(?:jude[țt]ul|jud\.?)\s*([A-ZĂÂÎȘȚ][\wăâîșț-]+(?:[ -][A-ZĂÂÎȘȚ][\wăâîșț-]+)?)", text, re.I)
    if match:
        county = slug(match.group(1))
        text = text[:match.start()]
    text = re.sub(r"\b(com(una)?\.?|sat(ul)?|ora[șs](ul)?|mun(icipiul)?\.?|loc(alitatea)?\.?)\s+", "", text, flags=re.I)
    locality = clean(text.split(",")[0]).strip(" ,;.-")
    return locality, county


# --- from one profile to nodes and edges -----------------------------------------------------

def _evidence(doc: Any, doc_type: str, note: str | None = None) -> list[dict]:
    ev = {"url": doc.url, "doc_type": doc_type, "retrieved_at": doc.retrieved_at, "document_id": doc.id}
    if note:
        ev["note"] = note
    return [ev]


def pdf_text(path: Any) -> str:
    from pypdf import PdfReader  # only needed for declarations

    try:
        return "".join((page.extract_text() or "") for page in PdfReader(str(path)).pages)
    except Exception:  # a damaged or scanned PDF gives no text; the declaration is then skipped
        return ""


def profile_extras(person: str, profile_url: str, cam: str, leg: str, doc: Any, profile: dict,
                   fetcher: Any, nodes: dict, edges: list, last_day: str | None, background: bool = True,
                   stats: dict | None = None) -> None:
    """Add committees (from the profile already fetched) and, with background=True, the CV and the
    newest declaration of interests of this member for this legislature."""
    stats = stats if stats is not None else {}
    seen_day = last_day or (doc.retrieved_at or "")[:10] or None
    chamber = "senate" if cam == "1" else "deputies"
    end_year = str(int(leg) + 4) if leg.isdigit() else ""
    for body in parse_bodies(doc.text()):
        code = {"committee": "co", "friendship_group": "pr", "delegation": "dp"}[body["kind"]]
        # Friendship groups, delegations and joint committees ("comisia comună") belong to both chambers.
        joint = body["kind"] != "committee" or bool(re.search(r"\bcomun[ăa]\b", body["name"], re.I))
        body_id = f"body:cdep-{code}-{body['id']}-{leg}" + ("" if joint else f"-{cam}")
        where = "Senat, " if cam == "1" and not joint else ""
        nodes.setdefault(body_id, {"id": body_id, "type": "Body", "label": f"{body['name']} ({where}{leg}–{end_year})",
                                   "properties": {"kind": body["kind"], "legislature": leg,
                                                  "chamber": "joint" if joint else chamber, "cdep_url": body["url"]}})
        edge = {"type": "SITS_ON", "source": person, "target": body_id,
                "evidence": _evidence(doc, "cdep_profile")}
        if body["role"]:
            edge["properties"] = {"role": body["role"]}
        start = body["from"] or profile.get("mandate_start")
        if start:
            edge["valid_from"] = start
        if body["to"]:
            edge["valid_to"] = body["to"]
            if edge.get("valid_from") and edge["valid_from"][:7] > body["to"][:7]:
                if body["from"]:
                    continue  # both dates written on the page, in the wrong order: leave it out
                del edge["valid_from"]  # the assumed start (mandate start) is later than the written end
        elif profile.get("mandate_end") or last_day:
            # The legislature (or the mandate) is over: the seat ended, we do not know exactly when.
            edge.update(end_reason="unknown", last_seen=profile.get("mandate_end") or last_day)
        elif seen_day:
            edge["last_seen"] = seen_day  # current legislature: still held when the page was read
        edges.append(edge)
        stats["bodies"] = stats.get("bodies", 0) + 1
    if not background:
        return

    cv_doc = fetcher.get(profile_url + "&pag=0")
    cv = parse_cv(cv_doc.text())
    if cv["birthplace"]:
        nodes_person = nodes.get(person)
        if nodes_person is not None:
            nodes_person["properties"].setdefault("birthplace_text", cv["birthplace"])
        stats["birthplaces"] = stats.get("birthplaces", 0) + 1
    for entry in cv["education"]:
        key = school_key(entry["school"])
        if not key:
            stats["schools_unread"] = stats.get("schools_unread", 0) + 1
            continue
        school_id = f"school:{key[0]}"
        node = nodes.setdefault(school_id, {"id": school_id, "type": "School", "label": key[1],
                                            "properties": {"kind": key[2]}})
        if key[2] == "high_school" and ", " in key[1]:
            node["properties"]["city"] = key[1].rsplit(", ", 1)[1]
        edge = {"type": "STUDIED_AT", "source": person, "target": school_id,
                "properties": {"level": entry["level"], "detail": entry["detail"]},
                "evidence": _evidence(cv_doc, "cdep_cv", "years as written in the CV")}
        if entry["from"] and entry["to"] not in (None, "present"):
            edge.update(valid_from=entry["from"], valid_to=entry["to"])
        elif entry["from"] and entry["to"] is None:
            edge.update(valid_to=entry["from"])  # a single year is the year of graduation
            edge["evidence"][0]["note"] = "a single year in the CV, read as the year of graduation"
        elif entry["from"]:
            edge["valid_from"] = entry["from"]
        edges.append(edge)
        stats["schools"] = stats.get("schools", 0) + 1

    page = fetcher.get(profile_url + "&pag=6")
    pdf_url, declared = interests_pdf(page.text())
    if not pdf_url:
        return
    pdf = fetcher.get(pdf_url, suffix=".pdf")
    text = pdf_text(pdf.path)
    if len(text) < 200:
        stats["declarations_unread"] = stats.get("declarations_unread", 0) + 1
        return
    stats["declarations"] = stats.get("declarations", 0) + 1
    when = declared or seen_day
    for entry in parse_interests(text):
        key = org_key(entry["name"])
        if not key:
            continue
        if entry["kind"] == "company":
            target, node_type = f"company:{key}", "Company"
            edge_type = "ADMINISTRATOR" if entry["section"] == 2 else "SHAREHOLDER"
            props = {"position": entry["role"]} if edge_type == "ADMINISTRATOR" and entry["role"] else {}
            node_props: dict[str, Any] = {}
        else:
            target, node_type, edge_type = f"org:{key}", "Organization", "INVOLVED_IN"
            role = entry["role"] or {1: "member", 2: "board", 3: "member"}[entry["section"]]
            props = {"role": role}
            node_props = {"kind": entry["org_kind"]}
        nodes.setdefault(target, {"id": target, "type": node_type, "label": entry["name"], "properties": node_props})
        edge = {"type": edge_type, "source": person, "target": target,
                "evidence": _evidence(pdf, "cdep_declaration_of_interests",
                                      f"declared on {when}" if when else None)}
        if props:
            edge["properties"] = props
        if when:
            edge["last_seen"] = when  # held on the day of the declaration; nothing says when it ended
        edges.append(edge)
        stats[edge_type] = stats.get(edge_type, 0) + 1


__all__ = ["profile_extras", "parse_bodies", "parse_cv", "interests_pdf", "parse_interests", "school_key", "org_key",
           "place_text_key", "day_month_year"]
