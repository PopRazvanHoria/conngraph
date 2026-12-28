"""Which sectors does a tax bill touch? Energy, fuel, pensions, food, ...

Like the tax direction, a transparent guess from the bill's title and cdep.ro summary: each
sector has Romanian phrases, a bill gets every sector whose phrases it contains (often more than
one), and the matched words are kept so the guess can be checked. Corrections go in
data/manual/tax_direction.yaml under the bill, as `sectors: [energy, fuel]`.
"""

from __future__ import annotations

import re
from typing import Any

from .tax_direction import _base

# Sector -> (label, phrases). Phrases are matched on lower-case text without diacritics.
SECTORS: dict[str, tuple[str, list[str]]] = {
    "energy": ("Energy (electricity, gas)", [
        r"energi\w* electric\w*", r"\benergetic\w*", r"gaz\w* natural\w*", r"\bpetrol\w* si gaze",
        r"sectoar\w* petrol", r"\benergi\w*\b", r"\bhidrocarbur\w*", r"\bredeventa petrolier\w*"]),
    "fuel": ("Fuel", [
        r"\bcarburant\w*", r"\bcombustibil\w*", r"\bmotorin\w*", r"\bbenzin\w*", r"\bgpl\b", r"\bkerosen\w*",
        r"marcaj fiscal"]),
    "pensions": ("Pensions", [
        r"\bpensi\w*", r"\bpensionar\w*", r"pilonul (ii|iii|2|3)", r"\bcotizar\w*"]),
    "food": ("Food", [
        r"\baliment\w*", r"\bpaine\b", r"\blapte\w*", r"\bcarne\b", r"\blegume\b", r"\bfructe\b", r"\bmiere\b",
        r"\bzahar\w*", r"\bzaharuri\b", r"\bbauturi\w* (racoritoare|nealcoolice)", r"\bproduse de panificatie",
        r"\bpanificat\w*", r"\bhrana\b", r"\btichet\w* (de masa|sociale)"]),
    "alcohol_tobacco": ("Alcohol and tobacco", [
        r"\bbere\b", r"\bvin\w*\b(?! de la)", r"\balcool\w*", r"\bspirtoase\b", r"\btutun\w*", r"\btigar\w*",
        r"\bproduse din tutun", r"inhalarii fara ardere"]),
    "health": ("Health", [
        r"\bsanatat\w*", r"\bmedical\w*", r"\bmedicament\w*", r"\bspital\w*", r"\bcass\b", r"\bfarmac\w*",
        r"\bpersonal\w* (medico-)?sanitar", r"\bhandicap\w*"]),
    "housing": ("Housing and buildings", [
        r"\blocuint\w*", r"\bcladir\w*", r"\bimobil(e|ul|ului|elor)?\b", r"\bconstructi\w*", r"\bchiri\w*", r"\bterenuri? intravilan"]),
    "agriculture": ("Agriculture", [
        r"\bagricol\w*", r"\bagricultur\w*", r"\bfermier\w*", r"\bzootehn\w*", r"\bapicol\w*", r"\bstup\w*",
        r"\banimale\b", r"\bsilvic\w*", r"\bmasa lemnoasa", r"\blemn\w* de foc", r"\bpadur\w*"]),
    "transport": ("Transport and vehicles", [
        r"\bautovehicul\w*", r"\bmijloac\w* de transport", r"\btransport\w* (rutier|public|de persoane|de marfa|aerian|feroviar|naval|international)\w*", r"\bvehicul\w*", r"\bconducator\w* auto"]),
    "labour": ("Wages and jobs", [
        r"\bsalari\w*", r"\bsalariat\w*", r"\bangajat\w*", r"\bcontract\w* individual\w* de munca",
        r"\bcontributi\w* (de )?asigurari sociale\b(?! de sanatate)", r"\bimpozit\w* pe venit\w* din salari"]),
    "business": ("Companies and self-employed", [
        r"\bmicrointreprinder\w*", r"\bimpozit\w* pe profit", r"\bimm\w*\b", r"\bcifr\w* de afaceri",
        r"\bdividend\w*", r"\bpersoan\w* juridic\w*", r"\bactivitati independente", r"\bpfa\b", r"\bsediu permanent"]),
    "banking": ("Banks, insurance and investment", [
        r"\bbanc\w*", r"\binstituti\w* de credit", r"\basigur\w* (de raspundere|obligatori|de viata|voluntar)",
        r"\bbursier\w*", r"\bcriptoactiv\w*", r"\binvestitor\w*", r"\bimprumut\w*", r"\bcredit(e|ul|ului|elor)?\b(?! fiscal)"]),
    "gambling": ("Gambling", [r"\bjocuri\w* de noroc", r"\bpariuri\w*", r"\bcazinou\w*"]),
    "environment": ("Environment", [
        r"\bmediu\w*\b(?!lui de afaceri| fiscal)", r"\becologic\w*", r"\bambalaj\w*", r"garantie-returnare",
        r"\bvehicul\w* electric\w*", r"\beficient\w* energetic\w*", r"\bemisi\w*"]),
    "families": ("Families and children", [
        r"\bcopi(i|ii|ilor|l|lul|lului)\b", r"\bpar(i|e)nt\w*", r"\bfamili\w*", r"\bnatalitat\w*", r"\bmam\w*-nou-nascut", r"\bnou-nascut\w*"]),
    "local_taxes": ("Local taxes", [
        r"\bimpozit\w* pe cladir\w*", r"\bimpozit\w* pe teren\w*", r"\bimpozit\w* pe mijloac\w*",
        r"\btax\w* local\w*", r"\bimpozit\w* si tax\w* local\w*", r"\bautoritat\w* (ale )?administrati\w* public\w* local\w*",
        r"\bfinant\w* public\w* local\w*", r"\bconsili\w* local\w*"]),
    "tax_administration": ("Tax administration (ANAF, procedure)", [
        r"\banaf\b", r"\bprocedur\w* fiscal\w*", r"\bexecutar\w* silit\w*", r"\bcazier\w* fiscal",
        r"\bcontrol\w* fiscal\w*", r"\binspecti\w* fiscal\w*", r"\bdeclarati\w* (unic|fiscal|informativ)\w*",
        r"\bcase de marcat|aparat\w* de marcat", r"\bsaf-t\b", r"\be-factura\b", r"\be-transport\b", r"\bpoprire\w*",
        r"\besalonar\w*", r"\bcontestati\w*"]),
    "sport_culture": ("Sport and culture", [
        r"\bsport\w*", r"\bcultur\w*", r"\bbiblioteci\w*", r"\bartist\w*", r"\bcluburi\w*"]),
    "it_digital": ("IT and digital", [
        r"\bprogramator\w*", r"\bsoftware\b", r"\binformatic\w*", r"\bdigital\w*", r"\btehnologi\w* informati\w*"]),
}
# The broad tax kinds are not sectors; a VAT bill gets its sector from what the VAT is on.

_COMPILED = {key: [re.compile(p) for p in phrases] for key, (_, phrases) in SECTORS.items()}


def _fold(text: str) -> str:
    return "".join(_base(c) for c in text or "")


def classify(summary: str | None, title: str | None = None) -> dict[str, list[str]]:
    """{sector: [matched words]} for every sector named in the title or summary."""
    text = re.sub(r"\s+", " ", " ".join(x for x in (title, summary) if x))
    folded = _fold(text)
    found: dict[str, list[str]] = {}
    for key, patterns in _COMPILED.items():
        words = []
        for pattern in patterns:
            for m in pattern.finditer(folded):
                word = text[m.start():m.end()]
                if _fold(word).lower() not in (_fold(w).lower() for w in words):
                    words.append(word)
        if words:
            found[key] = words[:3]
    # "energy" alone is also in "eficiență energetică" (environment) and "sistemul energetic"
    # mentions; keep it only with a second energy word or when environment did not take it.
    if "energy" in found and "environment" in found and all("energetic" in w.lower() for w in found["energy"]):
        del found["energy"]
    return found


def annotate(bill_props: dict[str, Any], overrides: dict[str, dict[str, Any]] | None = None) -> None:
    """Add tax_sectors (list) and tax_sectors_basis to a Bill's properties."""
    manual = (overrides or {}).get(str(bill_props.get("number", "")).strip(), {})
    if manual.get("sectors"):
        bill_props["tax_sectors"] = list(manual["sectors"])
        bill_props["tax_sectors_basis"] = "set by hand"
        return
    found = classify(bill_props.get("summary"), bill_props.get("title"))
    bill_props["tax_sectors"] = list(found) or ["general"]
    bill_props["tax_sectors_basis"] = "; ".join(f"{SECTORS[k][0]}: {', '.join(v)}" for k, v in found.items()) or \
        "no sector named (general tax rules)"


SECTOR_LABELS = {key: label for key, (label, _) in SECTORS.items()} | {"general": "General tax rules"}
