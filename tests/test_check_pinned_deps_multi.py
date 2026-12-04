from scripts.check_pinned_deps import collect_undocumented_pins


def test_collects_undocumented_pins_from_every_existing_file_and_skips_missing_ones(tmp_path):
    documented = tmp_path / "a.txt"
    documented.write_text("# why this pin exists\nfoo==1.0\n")
    undocumented = tmp_path / "b.txt"
    undocumented.write_text("bar==2.0\n")

    result = collect_undocumented_pins([documented, undocumented, tmp_path / "missing.txt"])

    assert result == ["bar==2.0"]
