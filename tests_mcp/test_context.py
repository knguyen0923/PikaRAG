import json

from mcp_server.context import load_context


def test_load_context_reads_the_real_repo_data():
    context = load_context()

    assert len(context.records) > 100
    assert any(record["name"] == "Garchomp" for record in context.records)
    assert context.moves and context.items


def test_load_context_does_not_depend_on_the_current_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    assert load_context().records


def test_usage_defaults_to_empty_when_the_file_is_missing(tmp_path):
    (tmp_path / "data/processed").mkdir(parents=True)
    (tmp_path / "data/source").mkdir(parents=True)
    (tmp_path / "data/processed/pokemon_records.json").write_text(json.dumps([{"name": "X"}]))
    (tmp_path / "data/source/vgc_moves.json").write_text(json.dumps({"moves": [{"name": "M"}]}))
    (tmp_path / "data/source/vgc_items.json").write_text(json.dumps([{"name": "I"}]))

    context = load_context(tmp_path)

    assert context.usage == {}
    assert context.moves == [{"name": "M"}]
