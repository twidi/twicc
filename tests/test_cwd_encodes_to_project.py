from twicc.paths import cwd_encodes_to_project, path_to_project_id


def test_plain_path_encodes_to_its_id():
    assert cwd_encodes_to_project("/home/u/dev/app", "-home-u-dev-app")


def test_another_path_does_not_encode():
    assert not cwd_encodes_to_project("/home/u/dev/app", "-home-u-dev-other")


def test_character_outside_the_bmp_accepts_both_schemes():
    cwd = "/home/u/\U0001F600x"
    assert cwd_encodes_to_project(cwd, "-home-u--x")
    assert cwd_encodes_to_project(cwd, "-home-u---x")


def test_long_claude_folder_name_matches_by_prefix():
    cwd = "/" + "a" * 250
    stem = path_to_project_id(cwd)
    assert cwd_encodes_to_project(cwd, stem)
    assert cwd_encodes_to_project(cwd, stem[:200] + "-1x2y3z")
    assert not cwd_encodes_to_project(cwd, stem[:200])
    assert not cwd_encodes_to_project(cwd, stem[:200] + "-")
    assert not cwd_encodes_to_project("/" + "b" * 250, stem[:200] + "-1x2y3z")


def test_exactly_200_units_accepts_only_the_full_stem():
    cwd = "/" + "a" * 199
    stem = path_to_project_id(cwd)
    assert cwd_encodes_to_project(cwd, stem)
    assert not cwd_encodes_to_project(cwd, stem + "-1x2y3z")
