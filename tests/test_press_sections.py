"""People's notes get 'In the press' and 'In Parliament' from the search index."""

from conngraph.export.press import PressSections
from conngraph.news.index import NewsIndex


def test_press_and_parliament_sections(tmp_path):
    path = tmp_path / "news.db"
    with NewsIndex(path) as index:
        a = index.add(url="https://x.ro/1", source="x.ro", crawler="press", kind="press", tier=1,
                      title="Simion și [Georgescu]", published="2026-12-20", text="t")
        b = index.add(url="https://x.ro/2", source="x.ro", crawler="press", kind="satire", tier=3,
                      title="Glumă", published="2026-12-21", text="t")
        s = index.add(url="https://cdep.ro/s#1", source="cdep-steno", crawler="steno", kind="official", tier=1,
                      title="George Simion: Şedinţa din 21 decembrie 2026", published="2026-12-21", text="t")
        index.set_mentions(a, [("p:simion", "name", 1), ("p:georgescu", "name", 1)])
        index.set_mentions(b, [("p:simion", "name", 1)])
        index.set_speaker(s, "p:simion")
    press = PressSections(path, {"x.ro": "X News"})
    lines = "\n".join(press.lines("p:simion", lambda n: "[[Călin Georgescu]]" if n == "p:georgescu" else n))
    press.close()
    assert "Named in **2** articles" in lines
    assert "[Glumă](https://x.ro/2) · X News · satire" in lines
    assert "[Simion și (Georgescu)](https://x.ro/1)" in lines  # brackets cannot break the link
    assert "- [[Călin Georgescu]] · 1 articles" in lines
    assert "**1** speeches" in lines and "Şedinţa din 21 decembrie 2026" in lines
    from conngraph.news.index import iso_date
    assert iso_date("Wed, 16 Dec 2026 10:00:00 +0200").startswith("2026-12-16")
