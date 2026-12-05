import asyncio

import pytest

from twicc.core.enums import Provider
from twicc.core.models import Project, Session
from twicc.core.services.session_move_targets import require_move_target
from twicc.git import WorktreeInfo
from twicc.paths import path_to_project_id, project_id_for_move

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def disk(tmp_path, monkeypatch):
    monkeypatch.setattr("twicc.providers.db_writer._db_write_lock", asyncio.Lock())
    monkeypatch.setattr("twicc.providers.db_writer._db_writer_stop_event", asyncio.Event())
    parent = tmp_path / "main"
    parent.mkdir()
    (parent / ".git").mkdir()
    (parent / ".git/HEAD").write_text("ref: refs/heads/main\n")
    host = Project.objects.create(id="host", directory=str(parent), git_root=str(parent))
    paths = {}
    for name in ("source🌲", "known🌲", "new🌲", "foo-bar", "archived", "missing-id"):
        paths[name] = tmp_path / name
        paths[name].mkdir()
    paths["alias"] = tmp_path / "alias"
    paths["alias"].symlink_to(paths["source🌲"], target_is_directory=True)
    provider = Provider.CLAUDE_CODE

    def register(name, **kwargs):
        path = str(paths[name])
        return Project.objects.create(id=project_id_for_move(provider, path), directory=path, worktree_of=host, **kwargs)

    source = register("source🌲")
    known = register("known🌲")
    register("archived", archived=True)
    Project.objects.create(id=path_to_project_id(str(paths["foo-bar"])), directory=str(tmp_path / "foo_bar"))
    Project.objects.create(id=path_to_project_id(str(paths["missing-id"])))
    Session.objects.create(pk="saved", project=source, file_path="saved.jsonl", provider=provider)
    monkeypatch.setattr("twicc.providers.state.read_synced_settings", lambda: {"disabledProviders": []})
    monkeypatch.setattr("twicc.git.list_worktrees", lambda root: [
        WorktreeInfo(str(p), None, p.name, False, False, False, "", False, "") for p in paths.values()
    ])
    monkeypatch.setattr("twicc.git.resolve_worktree_main_repo", lambda root: str(parent))
    return paths, host, source, known


def test_move_list_and_new_provider_registration(client, disk):
    paths, host, source, known = disk
    url = f"/api/projects/{host.pk}/worktrees/"
    ordinary = client.get(url).json()["worktrees"]
    assert len(ordinary) == len(paths)
    assert "registration_id" not in ordinary[0]
    rows = client.get(url, {"move_session_id": "saved"}).json()["worktrees"]
    assert [row["path"] for row in rows] == [str(paths["known🌲"]), str(paths["new🌲"])]
    assert rows[0]["destination_id"] == known.pk
    row = rows[1]
    assert row["canonical_path"] == str(paths["new🌲"])
    assert row["ordinary_registration_id"] == path_to_project_id(row["canonical_path"])
    assert row["ordinary_registration_id"] != row["registration_id"]
    assert row["destination_id"] is None
    response = client.post(url + "adopt/", {"move_session_id": "saved", "path": row["path"]}, content_type="application/json")
    assert response.status_code == 201
    assert response.json()["id"] == row["registration_id"]
    assert asyncio.run(require_move_target("saved", source.pk, row["registration_id"])).destination_directory == row["path"]


@pytest.mark.parametrize("kind", ["archive", "collision", "eligible", "create"])
def test_registration_races(client, disk, monkeypatch, kind):
    paths, host, source, known = disk
    path = str(paths["new🌲"])
    url = f"/api/projects/{host.pk}/worktrees/"
    row = next(r for r in client.get(url, {"move_session_id": "saved"}).json()["worktrees"] if r["path"] == path)
    pid = row["registration_id"]
    directory = source.directory if kind in {"collision", "create"} else path

    def occupy(*args):
        Project.objects.create(pk=pid, directory=directory, archived=kind == "archive")
        return True, ""

    if kind == "create":
        monkeypatch.setattr("twicc.git.get_branches", lambda root: [])
        monkeypatch.setattr("twicc.git.create_worktree", occupy)
    else:
        occupy()
        url += "adopt/"
    response = client.post(url, {"move_session_id": "saved", "path": path, "branch": "topic"}, content_type="application/json")
    assert response.status_code == (201 if kind == "eligible" else 409)
    if kind == "eligible":
        assert response.json()["id"] == pid
    else:
        assert response.json()["ui_message"]
    project = Project.objects.get(pk=pid)
    assert (project.directory, project.worktree_of_id, project.archived) == (directory, None, kind == "archive")


def test_hidden_source_rejected_before_git(client, disk, monkeypatch):
    paths, host, source, known = disk
    Session.objects.update(hidden=True)
    monkeypatch.setattr("twicc.git.list_worktrees", lambda root: pytest.fail("hidden session reached git"))
    url = f"/api/projects/{host.pk}/worktrees/"
    assert client.get(url, {"move_session_id": "saved"}).status_code == 409
    assert client.post(url + "adopt/", {"move_session_id": "saved", "path": str(paths["new🌲"])}, content_type="application/json").status_code == 409


@pytest.mark.parametrize("operation", ["create", "adopt"])
def test_move_registration_rejects_repointed_host(client, disk, monkeypatch, tmp_path, operation):
    paths, host, source, known = disk
    target = str(paths["new🌲"])
    new_root = tmp_path / "other-repo"
    (new_root / ".git").mkdir(parents=True)
    (new_root / ".git/HEAD").write_text("ref: refs/heads/main\n")
    url = f"/api/projects/{host.pk}/worktrees/"
    calls = []

    def repoint(repo_root):
        calls.append(repo_root)
        Project.objects.filter(pk=host.pk).update(directory=str(new_root), git_root=str(new_root))

    if operation == "create":
        def create(repo_root, *_):
            repoint(repo_root)
            return True, ""

        monkeypatch.setattr("twicc.git.get_branches", lambda root: [])
        monkeypatch.setattr("twicc.git.create_worktree", create)
    else:
        def list_disk_worktrees(repo_root):
            repoint(repo_root)
            return [WorktreeInfo(target, None, "topic", False, False, False, "", False, "")]

        monkeypatch.setattr("twicc.git.list_worktrees", list_disk_worktrees)
        url += "adopt/"

    response = client.post(url, {
        "move_session_id": "saved", "path": target, "branch": "topic",
    }, content_type="application/json")
    assert calls == [host.git_root]
    assert response.status_code == 409
    assert not Project.objects.filter(directory=target).exists()


def test_move_create_rejects_provider_id_collision_before_git(client, disk, monkeypatch):
    paths, host, source, known = disk
    target = str(paths["new🌲"])
    provider_id = project_id_for_move(Provider.CLAUDE_CODE, target)
    Project.objects.create(pk=provider_id, directory=source.directory)
    monkeypatch.setattr("twicc.git.get_branches", lambda root: pytest.fail("collision reached Git"))
    response = client.post(f"/api/projects/{host.pk}/worktrees/", {
        "move_session_id": "saved", "path": target, "branch": "topic",
    }, content_type="application/json")
    assert response.status_code == 409
    assert not Project.objects.filter(directory=target).exists()
