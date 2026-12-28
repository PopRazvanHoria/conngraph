"""The raise/lower guess for tax bills. Sentences are written for the tests, in the style of
cdep.ro summaries; no real bill is quoted."""

import pytest

from conngraph import GraphStore
from conngraph.export.obsidian import export_obsidian
from conngraph.sources.tax_direction import annotate, classify, load_overrides, normalize


@pytest.mark.parametrize("summary, expected", [
    ("în sensul majorării accizei la băuturile răcoritoare", "raises"),
    ("introducerea unui nou impozit pe veniturile din jocuri", "raises"),
    ("eliminarea scutirilor de impozit pentru o categorie de salariați", "raises"),
    ("includerea în categoria cheltuielilor nedeductibile a dobânzilor", "raises"),
    ("acordarea scutirii de la plata impozitului pe clădiri", "lowers"),
    ("diminuarea cotei de impozit pe dividende de la 8% la 5%", "lowers"),
    ("introducerea unei cote reduse de TVA pentru manuale", "lowers"),       # "introduce" + "reduced"
    ("exceptarea, până la 31 decembrie 2030, de la obligația plății contribuției", "lowers"),
    ("majorarea sumei lunare neimpozabile de la 200 la 300 de lei", "lowers"),
    ("scăderea cotei de impozit pe profit și introducerea unui impozit pe cifra de afaceri", "mixed"),
    ("modificarea termenului de depunere a declarației unice", "neutral"),
    ("calculul majorărilor de întârziere pentru obligațiile restante", "neutral"),  # late-payment interest
    ("combaterea evaziunii fiscale prin monitorizarea transporturilor", "neutral"),  # enforcement
])
def test_classify(summary, expected):
    assert classify(summary)[0] == expected


def test_no_summary_is_unknown():
    assert classify(None, "Propunere legislativă pentru modificarea Codului fiscal") == ("unknown", [])


def test_matches_are_quoted_with_diacritics():
    direction, phrases = classify("propune scăderea cotei de TVA")
    assert direction == "lowers" and phrases == ["- scăderea cotei"]
    assert normalize("Scăderea  ȘI") == "scaderea  si"  # one character per character


def test_annotate_and_manual_override(tmp_path):
    corrections = tmp_path / "tax_direction.yaml"
    corrections.write_text('PL-x 2/2025: { direction: raises, note: "read the full text" }\n'
                           "PL-x 3/2025: neutral\n", encoding="utf-8")
    overrides = load_overrides(corrections)
    guessed = {"number": "PL-x 1/2025", "summary": "acordarea unei scutiri"}
    corrected = {"number": "PL-x 2/2025", "summary": "acordarea unei scutiri"}
    annotate(guessed, overrides)
    annotate(corrected, overrides)
    assert guessed["tax_direction"] == "lowers" and guessed["tax_direction_method"] == "keywords"
    assert guessed["tax_direction_basis"] == "cut: scutiri"
    assert corrected == {**corrected, "tax_direction": "raises", "tax_direction_method": "manual",
                         "tax_direction_basis": "read the full text"}
    assert load_overrides(tmp_path / "missing.yaml") == {}


def test_bad_override_is_refused(tmp_path):
    corrections = tmp_path / "tax_direction.yaml"
    corrections.write_text("PL-x 2/2025: up\n", encoding="utf-8")
    with pytest.raises(ValueError, match="direction must be one of"):
        load_overrides(corrections)


def test_bill_note_says_which_way(registry, tmp_path):
    props = {"number": "PL-x 1/2025", "summary": "în sensul majorării accizei la tutun"}
    annotate(props)
    with GraphStore(":memory:", registry) as store:
        store.import_data({"nodes": [{"id": "bill:1", "type": "Bill", "label": "PL-x 1-2025 Accize",
                                      "properties": props}], "edges": []})
        export_obsidian(store, tmp_path)
    note = (tmp_path / "Bill" / "PL-x 1-2025 Accize.md").read_text(encoding="utf-8")
    assert "**Tax direction:** raises taxes *(guessed from the summary below)*" in note
    assert "*Based on:* raise: majorării accizei" in note
    assert "tax_direction: raises" in note  # also in the frontmatter, for Obsidian queries


def test_basis_groups_raise_and_cut_words():
    from conngraph.sources.tax_direction import basis_text

    assert basis_text(["+ majorarea accizei", "- scutire", "- cotă redusă"]) == \
        "raise: majorarea accizei; cut: scutire, cotă redusă"
