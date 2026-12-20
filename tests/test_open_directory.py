"""The header's folder icon: open the session's directory in the system file explorer."""

from __future__ import annotations

import stat
from unittest.mock import patch

import orjson
import pytest
from asgiref.sync import async_to_sync
from django.test import RequestFactory

import twicc.open_directory
from twicc import views
from twicc.core.enums import Provider
from twicc.core.models import Project, Session, SessionType
from twicc.open_directory import OpenDirectoryResult, open_directory


def post(view, key, method="post", **meta):
    meta.setdefault("HTTP_HOST", "localhost:3500")
    meta.setdefault("HTTP_X_REQUESTED_WITH", "XMLHttpRequest")
    request = getattr(RequestFactory(), method)("/x/", data={"directory": "/etc"} if method == "post" else None, **meta)
    response = async_to_sync(view)(request, key)
    return response.status_code, orjson.loads(response.content)


@pytest.fixture(autouse=True)
def use_linux_opener(monkeypatch):
    # Run the xdg-open checks on either of the application's supported hosts.
    monkeypatch.setattr(twicc.open_directory, "platform", "linux")


@pytest.fixture
def fake_xdg_open(tmp_path, monkeypatch):
    """A stand-in xdg-open on PATH that records its arguments, one line per call."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.txt"
    script = bin_dir / "xdg-open"
    script.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{log}"\nexit "${{FAKE_XDG_EXIT:-0}}"\n')
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(bin_dir))
    return log


def make_session(tmp_path, **fields):
    project = Project.objects.create(id="-open-dir", directory=str(tmp_path / "project"), git_root=str(tmp_path / "root"))
    return Session.objects.create(
        id="open-dir-session", project=project, provider=Provider.CLAUDE_CODE.value, type=SessionType.SESSION, **fields
    )


def test_opens_an_existing_directory_with_a_list_argv(tmp_path, fake_xdg_open):
    target = tmp_path / "with space; touch pwned"
    target.mkdir()
    assert open_directory(str(target)) == OpenDirectoryResult.OPENED
    assert fake_xdg_open.read_text().strip() == str(target)
    assert not (tmp_path / "pwned").exists()


def test_a_missing_directory_is_reported_and_nothing_is_launched(tmp_path, fake_xdg_open):
    assert open_directory(str(tmp_path / "gone")) == OpenDirectoryResult.MISSING
    assert not fake_xdg_open.exists()


@pytest.mark.parametrize("value", [None, "", "relative/path", "-rf"])
def test_no_or_relative_directory_is_refused(value, fake_xdg_open):
    assert open_directory(value) == OpenDirectoryResult.NO_DIRECTORY
    assert not fake_xdg_open.exists()


def test_a_missing_xdg_open_is_reported(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    assert open_directory(str(tmp_path)) == OpenDirectoryResult.NO_OPENER


def test_a_failing_xdg_open_is_reported(tmp_path, fake_xdg_open, monkeypatch):
    monkeypatch.setenv("FAKE_XDG_EXIT", "3")
    assert open_directory(str(tmp_path)) == OpenDirectoryResult.FAILED


@pytest.mark.parametrize("exit_code,result", [
    (0, OpenDirectoryResult.OPENED),
    (1, OpenDirectoryResult.FAILED),
])
def test_macos_opens_the_directory_in_finder(tmp_path, monkeypatch, exit_code, result):
    monkeypatch.setattr(twicc.open_directory, "platform", "darwin")
    directory = tmp_path / "work tree.app"
    directory.mkdir()

    with (
        patch("twicc.open_directory.shutil.which", return_value="/usr/bin/open") as which,
        patch("twicc.open_directory.subprocess.Popen") as launch,
    ):
        launch.return_value.wait.return_value = exit_code
        assert open_directory(str(directory)) is result

    which.assert_called_once_with("/usr/bin/open")
    launch.assert_called_once()
    assert launch.call_args.args == (["/usr/bin/open", "-b", "com.apple.finder", str(directory)],)
    assert launch.call_args.kwargs.get("shell", False) is False


def test_macos_reports_a_missing_system_opener(tmp_path, monkeypatch):
    monkeypatch.setattr(twicc.open_directory, "platform", "darwin")
    with (
        patch("twicc.open_directory.shutil.which", return_value=None) as which,
        patch("twicc.open_directory.subprocess.Popen") as launch,
    ):
        assert open_directory(str(tmp_path)) is OpenDirectoryResult.NO_OPENER

    which.assert_called_once_with("/usr/bin/open")
    launch.assert_not_called()


@pytest.mark.django_db(transaction=True)
def test_the_session_endpoint_opens_the_git_directory_and_ignores_the_request(tmp_path, fake_xdg_open):
    git_dir = tmp_path / "git"
    git_dir.mkdir()
    make_session(tmp_path, git_directory=str(git_dir), cwd=str(tmp_path))

    status, body = post(views.session_open_directory, "open-dir-session")

    assert (status, body) == (200, {"opened": True})
    assert fake_xdg_open.read_text().strip() == str(git_dir)  # the request asked for /etc


@pytest.mark.django_db(transaction=True)
def test_the_session_endpoint_falls_back_to_the_cwd_then_the_project(tmp_path, fake_xdg_open):
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    session = make_session(tmp_path, cwd=str(cwd))
    assert post(views.session_open_directory, session.id)[0] == 200
    assert fake_xdg_open.read_text().strip() == str(cwd)

    Session.objects.filter(id=session.id).update(cwd=None)
    (tmp_path / "root").mkdir()
    assert post(views.session_open_directory, session.id)[0] == 200
    assert fake_xdg_open.read_text().splitlines()[-1] == str(tmp_path / "root")


@pytest.mark.django_db(transaction=True)
def test_the_session_endpoint_reports_a_missing_directory(tmp_path, fake_xdg_open):
    make_session(tmp_path, git_directory=str(tmp_path / "gone"))
    status, body = post(views.session_open_directory, "open-dir-session")
    assert status == 404
    assert body["ui_message"]["key"] == "backend.directory.open_missing"
    assert not fake_xdg_open.exists()


@pytest.mark.django_db(transaction=True)
def test_the_session_endpoint_reports_a_missing_opener(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    make_session(tmp_path, git_directory=str(tmp_path))
    status, body = post(views.session_open_directory, "open-dir-session")
    assert status == 501
    assert body["ui_message"]["key"] == "backend.directory.open_no_opener"


@pytest.mark.django_db(transaction=True)
def test_the_session_endpoint_reports_an_unknown_session():
    assert post(views.session_open_directory, "nope")[0] == 404


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("method", ["get", "put"])
def test_only_post_is_accepted(tmp_path, fake_xdg_open, method):
    make_session(tmp_path, git_directory=str(tmp_path))
    assert post(views.session_open_directory, "open-dir-session", method)[0] == 405
    assert not fake_xdg_open.exists()


@pytest.mark.django_db(transaction=True)
def test_the_project_endpoint_opens_the_git_root_for_a_draft(tmp_path, fake_xdg_open):
    root = tmp_path / "root"
    root.mkdir()
    make_session(tmp_path)
    status, _body = post(views.project_open_directory, "-open-dir")
    assert status == 200
    assert fake_xdg_open.read_text().strip() == str(root)
    assert post(views.project_open_directory, "-absent")[0] == 404


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("host", ["localhost", "localhost:3500", "127.0.0.1:3501", "[::1]:3500"])
def test_direct_loopback_requests_are_accepted(tmp_path, fake_xdg_open, host):
    make_session(tmp_path, git_directory=str(tmp_path))
    assert post(views.session_open_directory, "open-dir-session", HTTP_HOST=host)[0] == 200


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "meta",
    [
        # tailscale serve / any reverse proxy: the peer is 127.0.0.1 but the browser is elsewhere
        {"HTTP_X_FORWARDED_FOR": "100.64.0.7"},
        {"HTTP_X_FORWARDED_HOST": "tailnet.example"},
        {"HTTP_X_REQUESTED_WITH": ""},
        {"HTTP_X_REAL_IP": "100.64.0.7"},
        {"HTTP_FORWARDED": "for=100.64.0.7"},
        {"HTTP_TAILSCALE_USER_LOGIN": "someone@example.com"},
        {"HTTP_TAILSCALE_USER_NAME": "Someone"},
        # the peer is on the network
        {"REMOTE_ADDR": "192.168.1.20"},
        {"REMOTE_ADDR": "100.64.0.7"},
        # reached through a name that is not loopback (even from 127.0.0.1)
        {"HTTP_HOST": "bazzite.tail3dcca7.ts.net"},
        {"HTTP_HOST": "192.168.1.5:3500"},
        {"HTTP_HOST": "localhost.evil.example"},
        {"HTTP_HOST": ""},
    ],
)
def test_a_request_that_is_not_from_this_machine_is_refused_without_a_subprocess(tmp_path, fake_xdg_open, meta):
    make_session(tmp_path, git_directory=str(tmp_path))
    for view, key in ((views.session_open_directory, "open-dir-session"), (views.project_open_directory, "-open-dir")):
        status, body = post(view, key, **meta)
        assert status == 403
        assert body["ui_message"]["key"] == "backend.directory.open_not_local"
    assert not fake_xdg_open.exists()
