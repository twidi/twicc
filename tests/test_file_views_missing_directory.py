"""Project-scope file endpoints refuse a missing or unreadable directory.

``validate_path`` checks the scope only. Every endpoint that needs the
directory to exist checks it with ``check_directory``, off the shared thread:
404 ``directory_missing`` for an absent directory, 403 or 503
``directory_unreadable`` when the OS refuses to read it. No endpoint acts on
a path under a missing directory.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import orjson
import pytest
from django.test import AsyncClient

from twicc.core.models import Project

pytestmark = pytest.mark.django_db(transaction=True)

MISSING_KEY = "backend.file_tree.directory_missing"
UNREADABLE_KEY = "backend.file_tree.directory_unreadable"


@pytest.fixture
def client(settings):
    settings.TWICC_PASSWORD_HASH = ""
    return AsyncClient()


@pytest.fixture
def project(tmp_path, transactional_db):
    directory = tmp_path / "proj"
    directory.mkdir()
    (directory / "existing.txt").write_text("content")
    return Project.objects.create(id="-tmp-missing-dir-proj", directory=str(directory))


@pytest.fixture
def locked(project):
    """A directory whose parent cannot be traversed: ``stat`` on it fails with EACCES."""
    if os.geteuid() == 0:
        pytest.skip("root ignores directory permissions")
    parent = Path(project.directory) / "locked"
    target = parent / "inside"
    target.mkdir(parents=True)
    parent.chmod(0)
    yield target
    parent.chmod(0o755)


def _run(coro):
    return asyncio.run(coro)


def _post(client, url, payload):
    return _run(client.post(url, data=orjson.dumps(payload), content_type="application/json"))


def _assert_error(response, status, key):
    assert response.status_code == status
    assert orjson.loads(response.content)["ui_message"]["key"] == key


def _requests(project, directory):
    """One request per endpoint, each targeting ``directory`` as the directory it needs."""
    base = f"/api/projects/{project.id}"
    file_path = f"{directory}/file.txt"
    existing = f"{project.directory}/existing.txt"
    return {
        "directory-tree": lambda client: _run(client.get(f"{base}/directory-tree/", {"path": str(directory)})),
        "file-search": lambda client: _run(client.get(f"{base}/file-search/", {"path": str(directory), "q": "x"})),
        "file-content GET": lambda client: _run(client.get(f"{base}/file-content/", {"path": file_path})),
        "file-content meta_only": lambda client: _run(
            client.get(f"{base}/file-content/", {"path": file_path, "meta_only": "1"})
        ),
        "file-content PUT": lambda client: _run(client.put(
            f"{base}/file-content/", data=orjson.dumps({"path": file_path, "content": "x"}),
            content_type="application/json",
        )),
        "file-rename": lambda client: _post(client, f"{base}/file-rename/", {"path": file_path, "new_name": "b.txt"}),
        "file-delete": lambda client: _post(client, f"{base}/file-delete/", {"path": file_path}),
        "file-move source": lambda client: _post(
            client, f"{base}/file-move/", {"path": file_path, "destination_dir": project.directory}
        ),
        "file-move destination": lambda client: _post(
            client, f"{base}/file-move/", {"path": existing, "destination_dir": str(directory)}
        ),
        "file-create": lambda client: _post(
            client, f"{base}/file-create/", {"parent_dir": str(directory), "name": "new.txt", "kind": "file"}
        ),
        "file-raw": lambda client: _run(client.get(f"{base}/file-raw{file_path}")),
        "file-raw data write": lambda client: _run(client.put(
            f"{base}/file-raw{directory}/data/x.json", b"{}",
            headers={"x-twicc-artifact-doc": f"{base}/file-raw{directory}/index.html"},
        )),
    }


ENDPOINTS = list(_requests(Project(id="x", directory="/x"), "/x"))


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_missing_directory_is_404(client, project, endpoint):
    missing = Path(project.directory) / "missing"

    response = _requests(project, missing)[endpoint](client)

    _assert_error(response, 404, MISSING_KEY)
    assert not missing.exists()
    assert (Path(project.directory) / "existing.txt").read_text() == "content"


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_unreadable_directory_is_403(client, project, locked, endpoint):
    response = _requests(project, locked)[endpoint](client)

    _assert_error(response, 403, UNREADABLE_KEY)
    assert (Path(project.directory) / "existing.txt").read_text() == "content"


def test_file_instead_of_directory_is_404(client, project):
    not_a_directory = Path(project.directory) / "existing.txt"

    response = _requests(project, not_a_directory)["file-create"](client)

    _assert_error(response, 404, MISSING_KEY)
    assert not_a_directory.read_text() == "content"


def test_existing_directory_still_works(client, project):
    response = _requests(project, Path(project.directory))["file-create"](client)

    assert response.status_code == 200
    assert (Path(project.directory) / "new.txt").exists()
