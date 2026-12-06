import asyncio
import os
import subprocess
from unittest.mock import AsyncMock

import orjson
import pytest

from twicc.core.enums import Provider
from twicc.core.models import Project, ProjectlessFolder, Session, SessionType
from twicc.core.services import trust
from twicc.core.services.session_move_targets import (
    MoveTargetError, move_targets, recorded_move_target, require_move_target,
)
from twicc.core.services.session_rehome import rehome_session_sync, take_pending_rehomes
from twicc.paths import claude_transcript_folder, cwd_encodes_to_project, path_to_project_id, project_id_for_move
from twicc.projectless import PROJECTLESS_PROJECT_ID, projectless_root
from twicc.projects import ensure_projectless_project_sync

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
        # Never signed: a developer's ``commit.gpgsign`` would start gpg for the commit.
        subprocess.run(
            ["git", "-C", source.directory, "-c", "user.name=Test", "-c", "user.email=test@example.com",
             "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", "Initial commit"],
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


# --- projectless sessions (docs/plans/2026-12-05-projectless-sessions-design.md §4.5) ---


def projectless_session(folder_name="k3x9q2", *, provider=Provider.CLAUDE_CODE, pk="saved", folder=True, **fields):
    """A projectless session row whose session folder exists, under the test's own data dir."""
    path = os.path.join(projectless_root(), folder_name)
    os.makedirs(path, exist_ok=True)
    ProjectlessFolder.objects.get_or_create(path=path, defaults={"trusted": False})
    slot = project_id_for_move(Provider.CLAUDE_CODE, path)
    file_path = f"{slot}/{pk}.jsonl" if provider == Provider.CLAUDE_CODE else f"2026/12/06/rollout-{pk}.jsonl"
    return Session.objects.create(
        pk=pk, project=ensure_projectless_project_sync(), provider=provider, file_path=file_path,
        projectless_folder=path if folder else None, cwd=path, **fields,
    )


@pytest.mark.usefixtures("fresh_data_dir")
def test_projectless_never_a_target(tmp_path, provider_settings):
    source = project(tmp_path / "source")
    session = saved_session(source)
    projectless_session(pk="other")

    assert PROJECTLESS_PROJECT_ID not in asyncio.run(move_targets(session.pk)).target_ids
    with pytest.raises(MoveTargetError) as error:
        asyncio.run(require_move_target(session.pk, source.pk, PROJECTLESS_PROJECT_ID))
    assert error.value.code == "invalid_target"


@pytest.mark.usefixtures("fresh_data_dir")
@pytest.mark.parametrize("provider", [Provider.CLAUDE_CODE, Provider.CODEX])
def test_projectless_source_target(tmp_path, provider_settings, provider):
    destination = tmp_path / "destination"
    target = project(destination, id=project_id_for_move(provider, str(destination)))
    session = projectless_session(provider=provider)

    assert set(asyncio.run(move_targets(session.pk)).target_ids) == {target.pk}
    move = asyncio.run(require_move_target(session.pk, PROJECTLESS_PROJECT_ID, target.pk))

    assert (move.source_id, move.source_directory) == (PROJECTLESS_PROJECT_ID, session.projectless_folder)
    expected_slot = claude_transcript_folder(session.file_path) if provider == Provider.CLAUDE_CODE else None
    assert move.source_slot == expected_slot
    assert (move.destination_id, move.destination_directory) == (target.pk, str(destination))


@pytest.mark.usefixtures("fresh_data_dir")
def test_projectless_source_without_folder_is_unavailable(tmp_path, provider_settings):
    target = project(tmp_path / "destination", id=project_id_for_move(Provider.CLAUDE_CODE, str(tmp_path / "destination")))
    session = projectless_session(folder=False)

    with pytest.raises(MoveTargetError) as error:
        asyncio.run(require_move_target(session.pk, PROJECTLESS_PROJECT_ID, target.pk))
    assert error.value.code == "session_unavailable"


@pytest.mark.usefixtures("fresh_data_dir")
def test_recorded_target_after_rehome(tmp_path, provider_settings, provider_home, monkeypatch):
    from twicc.providers.claude_code.session_move import locate_session

    monkeypatch.setattr(trust, "_codex_write", AsyncMock(return_value=True))
    monkeypatch.setattr(trust, "_codex_clear", AsyncMock(return_value=True))
    monkeypatch.setattr("twicc.core.services.projectless_folders.get_channel_layer", lambda: None)
    destination = tmp_path / "destination"
    target = project(destination, id=project_id_for_move(Provider.CLAUDE_CODE, str(destination)))
    session = projectless_session()

    before = asyncio.run(recorded_move_target(session.pk, Provider.CLAUDE_CODE, PROJECTLESS_PROJECT_ID, target.pk))
    assert before.source_directory == session.projectless_folder
    assert before.source_slot == session.file_path.split("/")[0]
    assert (before.destination_id, before.destination_directory) == (target.pk, str(destination))

    rehome_session_sync(session.pk, target.pk, new_file_path=f"{target.pk}/{session.pk}.jsonl")
    take_pending_rehomes()
    after = asyncio.run(recorded_move_target(session.pk, Provider.CLAUDE_CODE, PROJECTLESS_PROJECT_ID, target.pk))

    assert (after.source_directory, after.source_slot) == (None, None)
    assert (after.destination_id, after.destination_directory) == (target.pk, str(destination))
    transcript = provider_home.claude / "projects" / target.pk / f"{session.pk}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_bytes(orjson.dumps({"type": "user", "sessionId": session.pk}) + b"\n")
    assert asyncio.run(locate_session(after, None)) == "destination"
