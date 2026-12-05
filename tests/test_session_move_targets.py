import asyncio
import subprocess

import pytest

from twicc.core.enums import Provider
from twicc.core.models import Project, Session, SessionType
from twicc.core.services.session_move_targets import MoveTargetError, move_targets, require_move_target
from twicc.paths import cwd_encodes_to_project, path_to_project_id, project_id_for_move

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def provider_settings(monkeypatch):
    settings = {"disabledProviders": []}
    monkeypatch.setattr("twicc.providers.state.read_synced_settings", lambda: settings)
    return settings


def project(directory, *, id=None, exists=True, **fields):
    if exists:
        directory.mkdir()
    return Project.objects.create(id=id or path_to_project_id(str(directory)), directory=str(directory), **fields)


def saved_session(source, **fields):
    return Session.objects.create(
        pk="saved", project=source, file_path="rollout.jsonl", provider=Provider.CODEX, **fields,
    )


def init_repo(directory):
    subprocess.run(["git", "init", "-q", directory], check=True)


def test_source_repo_without_destinations_can_host_worktrees(tmp_path, provider_settings):
    source = project(tmp_path / "source")
    init_repo(source.directory)
    session = saved_session(source)

    result = asyncio.run(move_targets(session.pk))

    assert result.target_ids == ()
    assert result.worktree_parent_ids == (source.pk,)
    with pytest.raises(MoveTargetError, match="invalid_target"):
        asyncio.run(require_move_target(session.pk, source.pk, source.pk))


@pytest.mark.parametrize(("kind", "is_target", "is_parent"), [
    ("non-git", True, False),
    ("linked", True, False),
    ("archived", False, False),
    ("stale", False, False),
    ("missing-with-child", False, False),
    ("matching-root", True, True),
    ("outdated-root", True, False),
    ("other-provider-id", False, True),
])
def test_worktree_parents_use_live_git_metadata(tmp_path, provider_settings, kind, is_target, is_parent):
    source = project(tmp_path / "source")
    session = saved_session(source)
    path = tmp_path / ("🌱" if kind == "other-provider-id" else "candidate")
    fields = {}
    extra_targets = set()
    if kind == "missing-with-child":
        fields["exists"] = False
    elif kind == "linked":
        init_repo(source.directory)
        subprocess.run(
            ["git", "-C", source.directory, "-c", "user.name=Test", "-c", "user.email=test@example.com",
             "commit", "-q", "--allow-empty", "-m", "Initial commit"],
            check=True,
        )
        subprocess.run(["git", "-C", source.directory, "worktree", "add", "-q", path, "-b", "child"], check=True)
        fields.update(exists=False, worktree_of=source)
    else:
        if kind != "non-git":
            init_repo(path)
            fields["exists"] = False
        if kind in {"archived", "stale"}:
            fields[kind] = True
        if kind == "other-provider-id":
            fields["id"] = project_id_for_move(Provider.CLAUDE_CODE, str(path))
        if kind in {"matching-root", "outdated-root"}:
            init_repo(source.directory)
            fields["git_root"] = str(path) if kind == "matching-root" else source.directory
    candidate = project(path, **fields)
    if kind == "missing-with-child":
        child = project(tmp_path / "child", worktree_of=candidate)
        extra_targets.add(child.pk)
    expected_parents = {source.pk} if kind in {"linked", "matching-root", "outdated-root"} else set()
    if is_parent:
        expected_parents.add(candidate.pk)

    result = asyncio.run(move_targets(session.pk))

    assert set(result.target_ids) == extra_targets | ({candidate.pk} if is_target else set())
    assert set(result.worktree_parent_ids) == expected_parents


def test_source_parent_with_valid_child(tmp_path, provider_settings):
    source = project(tmp_path / "source")
    worktree = project(tmp_path / "worktree", worktree_of=source)
    other = project(tmp_path / "other")
    session = saved_session(source)

    targets = asyncio.run(move_targets(session.pk))

    assert (targets.source_id, targets.provider) == (source.pk, Provider.CODEX)
    assert set(targets.target_ids) == {worktree.pk, other.pk}


def test_sibling_and_main_from_worktree(tmp_path, provider_settings):
    main = project(tmp_path / "main")
    source = project(tmp_path / "source", worktree_of=main)
    sibling = project(tmp_path / "sibling", worktree_of=main)
    session = saved_session(source)

    assert set(asyncio.run(move_targets(session.pk)).target_ids) == {main.pk, sibling.pk}


@pytest.mark.parametrize("stale", [False, True])
def test_invalid_parent_valid_child(tmp_path, provider_settings, stale):
    source = project(tmp_path / "source")
    parent = project(tmp_path / "missing-parent", exists=stale, stale=stale)
    worktree = project(tmp_path / "worktree", worktree_of=parent)
    session = saved_session(source)

    assert set(asyncio.run(move_targets(session.pk)).target_ids) == {worktree.pk}
    assert asyncio.run(require_move_target(session.pk, source.pk, worktree.pk)).destination_id == worktree.pk


def test_destination_filters_match_listing_and_submission(tmp_path, provider_settings):
    source = project(tmp_path / "source")
    valid = project(tmp_path / "valid")
    archived_parent = project(tmp_path / "archive", archived=True)
    invalid = [
        archived_parent,
        project(tmp_path / "child-of-archive", worktree_of=archived_parent),
        project(tmp_path / "stale", stale=True),
        project(tmp_path / "missing", exists=False),
        project(tmp_path / "regular-file", exists=False),
        project(tmp_path / "different-id", id="mismatched-id"),
        source,
    ]
    (tmp_path / "regular-file").touch()
    session = saved_session(source)

    assert set(asyncio.run(move_targets(session.pk)).target_ids) == {valid.pk}
    for row in invalid:
        with pytest.raises(MoveTargetError) as error:
            asyncio.run(require_move_target(session.pk, source.pk, row.pk))
        assert error.value.code == "invalid_target"


def test_directory_disappears_before_submit(tmp_path, provider_settings):
    source = project(tmp_path / "source")
    target = project(tmp_path / "target")
    session = saved_session(source)
    assert set(asyncio.run(move_targets(session.pk)).target_ids) == {target.pk}
    (tmp_path / "target").rmdir()

    with pytest.raises(MoveTargetError) as error:
        asyncio.run(require_move_target(session.pk, source.pk, target.pk))
    assert error.value.code == "invalid_target"


@pytest.mark.parametrize("provider", [Provider.CLAUDE_CODE, Provider.CODEX])
def test_project_key_must_match_provider(tmp_path, provider_settings, provider):
    source = project(tmp_path / "source")
    directory = tmp_path / "🌱"
    codex = project(directory)
    claude = project(directory, id=codex.pk + "-", exists=False)
    session = saved_session(source)
    Session.objects.filter(pk=session.pk).update(provider=provider)
    expected = claude if provider is Provider.CLAUDE_CODE else codex

    assert set(asyncio.run(move_targets(session.pk)).target_ids) == {expected.pk}


def test_destination_uses_canonical_directory(tmp_path, provider_settings):
    source = project(tmp_path / "source", exists=False)
    directory = tmp_path / "canonical"
    directory.mkdir()
    link = tmp_path / "link"
    link.symlink_to(directory, target_is_directory=True)
    target = project(link, id=path_to_project_id(str(directory)), exists=False)
    session = saved_session(source)

    move = asyncio.run(require_move_target(session.pk, source.pk, target.pk))

    assert (move.session_id, move.provider) == (session.pk, Provider.CODEX)
    assert (move.source_id, move.source_directory) == (source.pk, source.directory)
    assert (move.destination_id, move.destination_directory) == (target.pk, str(directory))


@pytest.mark.parametrize(("fields", "code"), [
    ({"unavailable_reason": "invalid_session_metadata"}, "session_unavailable"),
    ({"stale": True}, "session_stale"),
    ({"hybrid": True}, "session_hybrid"),
    ({"type": SessionType.SUBAGENT}, "session_subagent"),
])
def test_rejects_ineligible_session(tmp_path, provider_settings, fields, code):
    source = project(tmp_path / "source")
    target = project(tmp_path / "target")
    session = saved_session(source, **fields)

    for lookup in (move_targets(session.pk), require_move_target(session.pk, source.pk, target.pk)):
        with pytest.raises(MoveTargetError) as error:
            asyncio.run(lookup)
        assert error.value.code == code


def test_rejects_disabled_provider(tmp_path, provider_settings):
    source = project(tmp_path / "source")
    session = saved_session(source)
    provider_settings["disabledProviders"] = [Provider.CODEX]

    with pytest.raises(MoveTargetError) as error:
        asyncio.run(move_targets(session.pk))
    assert error.value.code == "provider_disabled"


def test_rejects_unknown_session():
    with pytest.raises(MoveTargetError) as error:
        asyncio.run(move_targets("draft"))
    assert error.value.code == "session_not_found"


def test_rejects_outdated_source(tmp_path, provider_settings):
    source = project(tmp_path / "source")
    previous_source = project(tmp_path / "previous-source")
    target = project(tmp_path / "target")
    session = saved_session(source)

    with pytest.raises(MoveTargetError) as error:
        asyncio.run(require_move_target(session.pk, previous_source.pk, target.pk))
    assert error.value.code == "source_changed"


def test_spawned_session_moves_independently(tmp_path, provider_settings):
    source = project(tmp_path / "source")
    target = project(tmp_path / "target")
    spawner = Session.objects.create(pk="spawner", project=source, file_path="other.jsonl", provider=Provider.CODEX)
    session = saved_session(source, spawned_by=spawner, spawn_root=spawner)

    assert set(asyncio.run(move_targets(session.pk)).target_ids) == {target.pk}
    assert asyncio.run(require_move_target(session.pk, source.pk, target.pk)).session_id == session.pk


def test_claude_key_uses_utf16_stem():
    assert project_id_for_move(Provider.CLAUDE_CODE, "/repos/🌱") == "-repos---"
    assert project_id_for_move(Provider.CODEX, "/repos/🌱") == "-repos--"


def test_claude_long_key_uses_exact_hash():
    directory = "/" + "a" * 200
    prefix = "-" + "a" * 199 + "-"
    assert project_id_for_move(Provider.CLAUDE_CODE, directory) == prefix + "b6ymvl"
    assert project_id_for_move(Provider.CLAUDE_CODE, directory + "b") != prefix + "b6ymvl"
    assert cwd_encodes_to_project(directory, prefix + "opaque")
