"""Percentages read from invented bill summaries."""

from conngraph.sources.tax_rates import annotate, find


def test_changes_need_both_numbers():
    assert find("Reducerea impozitului pe dividende de la 8% la 5%.")[0] == ["8% → 5%"]
    assert find("reducerea cotei de TVA de la cota standard de 19%, la 5%")[0] == ["VAT 19% → 5%"]
    assert find("contribuția să fie 20% (în loc de 25%).")[0] == ["25% → 20%"]
    assert find("o cotă de TVA de 5%, față de cota standard de 19%, pentru cluburi")[0] == ["VAT 19% → 5%"]


def test_single_rates_repeats_and_quote():
    rates, basis = find("cota redusă de TVA de 9% la pâine; TVA de 9% la lapte; o deducere de 0,5% din profit")
    assert rates == ["VAT 9%", "0,5%"]
    assert "cota redusă de TVA de 9%" in basis


def test_no_percentage_adds_nothing():
    props = {"summary": "Se modifică termenul din anul 2024."}
    annotate(props)
    assert "tax_rates" not in props
