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


def test_picture_described_quotes_passages(tmp_path):
    from conngraph.news.people import picture, sentences
    path = tmp_path / "news.db"
    with NewsIndex(path) as index:
        texts = [
            "Ilie Bolojan, premierul României, a anunțat bugetul. Altceva aici.",
            "Ilie Bolojan, premierul României, a vizitat spitalul din Oradea. Ilie Bolojan a declarat: „Nu majorăm TVA”.",
            "Despre vreme. Guvernul condus de Ilie Bolojan a adoptat ordonanța.",
        ]
        for i, text in enumerate(texts):
            doc = index.add(url=f"https://x.ro/{i}", source="x.ro", crawler="press", kind="press", tier=1,
                            title="t", published=f"2026-12-2{i}", text=text)
            index.set_mentions(doc, [("p:b", "name", 1)])
        joke = index.add(url="https://x.ro/s", source="x.ro", crawler="press", kind="satire", tier=3,
                         title="t", published="2026-12-25", text="Ilie Bolojan, împăratul lumii, a zburat.")
        index.set_mentions(joke, [("p:b", "name", 1)])
    import sqlite3
    pic = picture(sqlite3.connect(path), "p:b", "Ilie Bolojan")
    assert pic.described_as == [("premierul României", 2)]  # satire is left out
    assert pic.quotes and "Nu majorăm TVA" in pic.quotes[0].text
    assert [p.url for p in pic.passages] == ["https://x.ro/2", "https://x.ro/1", "https://x.ro/0"]
    assert len(sentences("Prima frază. A doua frază! „A treia.”")) == 3


def test_new_names_need_a_public_role(tmp_path):
    from conngraph.news.index import NewsIndex
    from conngraph.news.mentions import name_forms
    from conngraph.news.newnames import find_new_names, who
    with NewsIndex(tmp_path / "n.db") as index:
        for i in range(3):
            index.add(url=f"https://x.ro/{i}", source="x.ro", crawler="press", kind="press", tier=1,
                      title="t", published=f"2026-01-0{i + 1}",
                      text=f"Ion Vasilescu, primarul comunei Z, a vorbit {i}. Maria Ionescu, vecina lui, a plecat. "
                           f"Emmanuel Macron, premierul italian Giorgia Meloni, a venit. Ilie Bolojan, premierul, a tăcut.")
        names = find_new_names(index.db, name_forms("Ilie Bolojan"), min_articles=3)
        assert [n.name for n in names] == ["Ion Vasilescu"]  # no private neighbour, no list item, no known person
        count, pic, latest = who(index.db, "Ion Vasilescu")
        assert count == 3 and latest
