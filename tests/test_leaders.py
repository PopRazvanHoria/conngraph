"""Office kinds and the leaders comparison, on invented people."""

from conngraph.analysis.leaders import Career, share, traits
from conngraph.sources.wikidata import office_kind


def test_office_kinds():
    assert office_kind("Minister of Finance") == ("minister", "national")
    assert office_kind("Deputy Prime-Minister of Romania") == ("prime_minister", "national")
    assert office_kind("mayor of Deva") == ("mayor", "local")
    assert office_kind("Chairperson of Buzău County Council") == ("county_council", "county")
    assert office_kind("member of the Senate of Romania") == ("parliament", None)
    assert office_kind("council member") is None   # generic: no place, not tracked
    assert office_kind("director") is None


def test_leader_and_traits():
    leader = Career("person:a", "A", birth_year=1970, seats=[1996, 2000, 2004])
    leader.offices["minister"].append(2005)
    leader.offices["mayor"].append(1992)
    other = Career("person:b", "B", birth_year=1980, seats=[2016])
    assert leader.leader and not other.leader
    by_name = {t.name: t for t in traits()}
    assert share([leader, other], by_name["… before first entering Parliament"]) == (1, 2)
    assert share([leader, other], by_name["served 3 or more terms in Parliament"]) == (1, 2)
    # Bucharest schooling is judged only for people with a school on record.
    assert share([leader, other], by_name["studied in Bucharest (of those with a school on record)"]) == (0, 0)
