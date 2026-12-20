import networkx as nx

from conngraph.cli import main
from conngraph.export.gexf import export_gexf
from conngraph.export.obsidian import export_obsidian

from conftest import SAMPLE, SCHEMA_DIR


def test_gexf_is_dynamic_and_readable(store, tmp_path):
    out = tmp_path / "graph.gexf"
    export_gexf(store, out)
    text = out.read_text(encoding="utf-8")
    assert 'mode="dynamic"' in text and 'timeformat="date"' in text
    graph = nx.read_gexf(str(out))
    assert graph.number_of_nodes() == len(list(store.iter_nodes()))
    assert graph.number_of_edges() == len(list(store.iter_edges()))


def test_gexf_snapshot_filters_edges(store, tmp_path):
    graph = export_gexf(store, tmp_path / "g.gexf", at="2015")
    relations = {d["relation"] for _, _, d in graph.edges(data=True)}
    assert "AWARDED_TO" not in relations
    assert graph.number_of_nodes() == len(list(store.iter_nodes()))  # stable node set


def test_obsidian_notes_link_to_each_other(store, tmp_path):
    count = export_obsidian(store, tmp_path)
    assert count == len(list(store.iter_nodes()))
    ana = (tmp_path / "Person" / "Ana Exemplu.md").read_text(encoding="utf-8")
    assert "[[Firma Demo SRL]]" in ana
    assert "2014-02-10 – 2016-05-30" in ana
    assert "### political" in ana and "### business" in ana
    dana = (tmp_path / "Person" / "Dana Model.md").read_text(encoding="utf-8")
    assert "last seen 2019)" in dana
    company = (tmp_path / "Company" / "Firma Demo SRL.md").read_text(encoding="utf-8")
    assert "← [[Ana Exemplu]]" in company


def test_cli_end_to_end(tmp_path, capsys):
    db = str(tmp_path / "graph.db")
    common = ["--db", db, "--schema", str(SCHEMA_DIR)]
    assert main([*common, "validate", str(SAMPLE)]) == 0
    assert main([*common, "import", str(SAMPLE)]) == 0
    assert main([*common, "stats"]) == 0
    assert main([*common, "export", "gexf", str(tmp_path / "out.gexf"), "--layers", "business,family"]) == 0
    assert main([*common, "export", "obsidian", str(tmp_path / "vault"), "--from", "2016", "--to", "2018"]) == 0
    assert "imported" in capsys.readouterr().out


def test_cli_reports_problems(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text('{"nodes": [{"id": "x", "type": "Alien", "label": "X"}]}', encoding="utf-8")
    assert main(["--schema", str(SCHEMA_DIR), "validate", str(bad)]) == 1
    assert "unknown node type" in capsys.readouterr().err
