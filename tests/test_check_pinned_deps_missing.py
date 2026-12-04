import scripts.check_pinned_deps as module


def test_main_fails_when_a_requirements_file_is_missing(tmp_path, monkeypatch):
    present = tmp_path / "requirements.txt"
    present.write_text("# why\nfoo==1.0\n")
    monkeypatch.setattr(module, "REQUIREMENTS_PATH", present)
    monkeypatch.setattr(module, "MCP_REQUIREMENTS_PATH", tmp_path / "requirements-mcp.txt")

    assert module.main() == 1
