from scripts.check_pinned_deps import main


def test_main_checks_extra_files_passed_as_arguments(tmp_path):
    bad = tmp_path / "extra.txt"
    bad.write_text("somepkg==1.0\n")

    assert main([str(bad)]) == 1


def test_main_accepts_an_extra_file_whose_pins_are_commented(tmp_path):
    good = tmp_path / "extra.txt"
    good.write_text("# why we pin it\nsomepkg==1.0\n")

    assert main([str(good)]) == 0


def test_main_with_no_arguments_still_checks_requirements_txt_only():
    assert main([]) == 0
