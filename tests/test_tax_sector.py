"""Sector guesses on invented bill summaries."""

from conngraph.sources.tax_sector import annotate, classify


def test_names_each_sector_it_finds():
    found = classify("Se reduce acciza la motorină și benzină și cota de TVA la energia electrică "
                     "și gazele naturale furnizate populației.", "Propunere legislativă privind Codul fiscal")
    assert set(found) == {"fuel", "energy"}
    assert "motorină" in found["fuel"]


def test_pensions_and_food():
    found = classify("Pensiile de până la 3.000 lei sunt scutite de impozit. Se aplică TVA redusă la pâine "
                     "și alimente de bază.")
    assert {"pensions", "food"} <= set(found)


def test_common_words_are_not_sectors():
    # "informații", "copie", "imobilizări", "creditori" and "e-Transport" are procedure, not sectors.
    found = classify("Contribuabilul transmite informații și o copie a deciziei; imobilizările corporale "
                     "și creditorii se raportează prin e-Transport.")
    assert not {"it_digital", "families", "housing", "banking", "transport"} & set(found)


def test_no_sector_means_general():
    props = {"number": "PL-x 1/2099", "summary": "Se modifică termenul de depunere a raportării."}
    annotate(props)
    assert props["tax_sectors"] == ["general"]


def test_manual_sectors_win():
    props = {"number": "PL-x 1/2099", "summary": "Se reduce acciza la motorină."}
    annotate(props, {"PL-x 1/2099": {"sectors": ["energy"]}})
    assert props["tax_sectors"] == ["energy"] and props["tax_sectors_basis"] == "set by hand"


def test_sector_only_override_keeps_guessed_direction(tmp_path):
    from conngraph.sources.tax_direction import annotate as annotate_direction, load_overrides

    path = tmp_path / "o.yaml"
    path.write_text("PL-x 1/2099: { sectors: [fuel] }\n", encoding="utf-8")
    overrides = load_overrides(path)
    props = {"number": "PL-x 1/2099", "summary": "Se aplică o scutire de impozit pentru fermieri."}
    annotate_direction(props, overrides)
    assert props["tax_direction_method"] == "keywords"
