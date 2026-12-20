import pytest

from conngraph import Edge, normalize_date
from conngraph.models import format_date


@pytest.mark.parametrize("value, end, expected", [
    ("2019", False, ("2019-01-01", "year")),
    ("2019", True, ("2019-12-31", "year")),
    (2019, True, ("2019-12-31", "year")),
    ("2020-02", True, ("2020-02-29", "month")),
    ("2021-02", True, ("2021-02-28", "month")),
    ("2021-02", False, ("2021-02-01", "month")),
    ("2021-04-15", True, ("2021-04-15", "day")),
])
def test_normalize_date(value, end, expected):
    assert normalize_date(value, end=end) == expected


@pytest.mark.parametrize("bad", ["19", "2019-13", "2019-02-30", "15.04.2021", ""])
def test_normalize_date_rejects_bad_input(bad):
    with pytest.raises(ValueError):
        normalize_date(bad)


def test_format_date_keeps_original_precision():
    assert format_date("2019-01-01", "year") == "2019"
    assert format_date("2019-05-01", "month") == "2019-05"
    assert format_date("2019-05-07", "day") == "2019-05-07"


def _edge(**kw):
    base = {"type": "SHAREHOLDER", "source": "a", "target": "b",
            "evidence": [{"url": "https://example.org", "doc_type": "fictional"}]}
    return Edge.from_dict({**base, **kw})


def test_valid_to_defaults_to_explicit_end():
    assert _edge(valid_from="2015", valid_to="2018").end_reason == "explicit"


def test_unknown_end_stops_at_last_seen():
    edge = _edge(valid_from="2015", end_reason="unknown", last_seen="2019")
    assert edge.effective_to == "2019-12-31"
    assert edge.active_at("2019-06-01")
    assert not edge.active_at("2020-01-01")


def test_open_tie_is_active_from_start_on():
    edge = _edge(valid_from="2016-03")
    assert not edge.active_at("2016-02-28")
    assert edge.active_at("2016-03-01")
    assert edge.active_at("2099")


def test_overlaps_window():
    edge = _edge(valid_from="2014-02-10", valid_to="2016-05-30")
    assert edge.overlaps("2016", "2017")
    assert not edge.overlaps("2017", "2018")


def test_id_is_stable():
    assert _edge(valid_from="2015").make_id() == _edge(valid_from="2015").make_id()
    assert _edge(valid_from="2015").make_id() != _edge(valid_from="2016").make_id()


def test_unknown_edge_field_is_rejected():
    with pytest.raises(ValueError, match="unknown fields"):
        _edge(valid_until="2019")
