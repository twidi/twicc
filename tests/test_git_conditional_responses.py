"""Conditional responses of the Git panel polls (``git-index-files``, ``git-log``).

Design: ``docs/plans/2026-11-30-git-panel-cached-polling-design.md`` §4. Each
endpoint builds today's body with today's git work, then answers 304 when the
client's ``If-None-Match`` names the digest of that exact body.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import subprocess
import sys
import time
from pathlib import Path

import orjson
import pytest
from django.http import HttpResponse
from django.test import AsyncRequestFactory

from twicc import git, views
from twicc.gzip_middleware import TwiccGZipMiddleware

COMMIT = ["-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false", "commit", "-q"]

INDEX_RESULT = {"stats": {"modified": 1, "added": 0, "deleted": 0}, "tree": {"name": "Uncommitted files", "children": []}}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, timeout=10,
    ).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    # Files written by a test are fresh: move the clock past the racy margin
    # so they get a diff token.
    monkeypatch.setattr(git, "_now_ns", lambda: time.time_ns() + 3600 * 10**9)
    directory = tmp_path / "repo"
    directory.mkdir()
    _git(directory, "init", "-q", "-b", "main")
    (directory / "a.txt").write_text("one\ntwo\n")
    _git(directory, "add", ".")
    _git(directory, *COMMIT, "-m", "initial")
    return directory


class FakeGit:
    """Patched git functions with call counts and swappable results."""

    def __init__(self, monkeypatch, directory="/repo"):
        self.calls = {"index": 0, "log": 0, "branch": 0}
        self.index = dict(INDEX_RESULT)
        self.tokens = {"a.txt": "T1"}
        self.log = {"entries": [{"hash": "abc", "message": "initial"}], "has_more": False, "branches": ["main"],
                    "head_commit_hash": "abc", "index_files": dict(INDEX_RESULT)}
        self.branch = "main"
        self.log_branches = []

        async def resolve(*args, **kwargs):
            return directory

        def get_index_files(path, *, with_diff_tokens=False):
            self.calls["index"] += 1
            if self.index is None:
                return None
            return {**self.index, **({"diff_tokens": dict(self.tokens)} if with_diff_tokens else {})}

        def get_git_log(path, branch=None):
            self.calls["log"] += 1
            self.log_branches.append(branch)
            return orjson.loads(orjson.dumps(self.log))

        def get_current_branch(path):
            self.calls["branch"] += 1
            return self.branch

        monkeypatch.setattr(views, "_resolve_session_git_directory", resolve)
        monkeypatch.setattr(git, "get_index_files", get_index_files)
        monkeypatch.setattr(git, "get_git_log", get_git_log)
        monkeypatch.setattr(git, "get_current_branch", get_current_branch)


@pytest.fixture
def fake_git(monkeypatch):
    return FakeGit(monkeypatch)


def _get(view, query=None, etag=None, gzip=False, method="get", headers=None):
    headers = dict(headers or {})
    if etag is not None:
        headers["If-None-Match"] = etag
    if gzip:
        headers["Accept-Encoding"] = "gzip"
    factory = AsyncRequestFactory()
    if method == "get":
        request = factory.get("/", query or {}, headers=headers)
    else:
        path = "/?" + "&".join(f"{key}={value}" for key, value in (query or {}).items())
        request = getattr(factory, method)(path, headers=headers)
    return request, asyncio.run(view(request, "project"))


def _index(query=None, etag=None):
    return _get(views.git_index_files, query, etag)[1]


def _log(query=None, etag=None):
    return _get(views.git_log, query, etag)[1]


def _digest(content: bytes) -> str:
    return f'"g1-{hashlib.blake2b(content, digest_size=16).hexdigest()}"'


ENDPOINTS = {
    "pane index": (_index, {"diff_tokens": "1"}),
    "label index": (_index, {}),
    "git-log": (_log, {}),
    "git-log on a branch": (_log, {"branch": "main"}),
}


# 200 and 304 for each endpoint and kind


@pytest.mark.parametrize("name", list(ENDPOINTS))
def test_second_request_with_the_etag_gets_a_304(fake_git, name):
    call, query = ENDPOINTS[name]
    first = call(query)
    assert first.status_code == 200
    etag = first["ETag"]
    assert etag == _digest(first.content)
    assert first["Cache-Control"] == "no-store"

    second = call(query, etag)
    assert second.status_code == 304
    assert second.content == b""
    assert second["ETag"] == etag
    assert second["Cache-Control"] == "no-store"


@pytest.mark.parametrize("name", list(ENDPOINTS))
def test_the_304_path_does_the_same_git_work(fake_git, name):
    call, query = ENDPOINTS[name]
    first = call(query)
    after_200 = dict(fake_git.calls)
    call(query, first["ETag"])
    assert {key: value - after_200[key] for key, value in fake_git.calls.items()} == after_200


def test_git_log_on_a_branch_still_passes_the_branch(fake_git):
    first = _log({"branch": "dev"})
    _log({"branch": "dev"}, first["ETag"])
    assert fake_git.log_branches == ["dev", "dev"]


def test_the_200_body_is_today_body(fake_git):
    response = _index({"diff_tokens": "1"})
    assert orjson.loads(response.content) == {**INDEX_RESULT, "diff_tokens": {"a.txt": "T1"}}


# Body change → 200


@pytest.mark.parametrize("change,call,query", [
    ("index", _index, {}),
    ("tokens", _index, {"diff_tokens": "1"}),
    ("log entries", _log, {}),
    ("current branch", _log, {}),
    ("log index files", _log, {}),
])
def test_a_body_change_gives_a_200_with_a_new_etag(fake_git, change, call, query):
    first = call(query)
    if change == "index":
        fake_git.index = {**INDEX_RESULT, "stats": {"modified": 2, "added": 0, "deleted": 0}}
    elif change == "tokens":
        fake_git.tokens = {"a.txt": "T2"}
    elif change == "log entries":
        fake_git.log["entries"] = [{"hash": "def", "message": "second"}, *fake_git.log["entries"]]
    elif change == "current branch":
        fake_git.branch = "dev"
    elif change == "log index files":
        fake_git.log["index_files"] = None
    second = call(query, first["ETag"])
    assert second.status_code == 200
    assert second["ETag"] != first["ETag"]
    assert second["ETag"] == _digest(second.content)


def test_a_tokens_only_change_does_not_touch_the_label_body(fake_git):
    first = _index()
    fake_git.tokens = {"a.txt": "T2"}
    assert _index({}, first["ETag"]).status_code == 304


def test_real_repository_edit_stage_commit(repo, monkeypatch):
    async def resolve(*args, **kwargs):
        return str(repo)

    monkeypatch.setattr(views, "_resolve_session_git_directory", resolve)
    pane = {"diff_tokens": "1"}

    clean_index, clean_log = _index(pane), _log()
    assert orjson.loads(clean_index.content) is None
    assert _index(pane, clean_index["ETag"]).status_code == 304
    assert _log({}, clean_log["ETag"]).status_code == 304

    (repo / "a.txt").write_text("one\nTWO\n")
    edited = _index(pane, clean_index["ETag"])
    assert edited.status_code == 200
    assert _index(pane, edited["ETag"]).status_code == 304
    edited_log = _log({}, clean_log["ETag"])
    assert edited_log.status_code == 200

    _git(repo, "add", "a.txt")
    staged = _index(pane, edited["ETag"])
    assert staged.status_code == 200
    staged_log = _log({}, edited_log["ETag"])
    assert staged_log.status_code == 200

    _git(repo, *COMMIT, "-m", "second")
    committed = _index(pane, staged["ETag"])
    assert committed.status_code == 200
    assert orjson.loads(committed.content) is None
    assert _log({}, staged_log["ETag"]).status_code == 200


def test_clean_tree_null_body(fake_git):
    fake_git.index = None
    first = _index({"diff_tokens": "1"})
    assert first.content == b"null"
    assert first["ETag"] == _digest(b"null")
    assert _index({"diff_tokens": "1"}, first["ETag"]).status_code == 304


# Weak ETag through gzip


def _gzip(request, response):
    return TwiccGZipMiddleware(lambda request: response).process_response(request, response)


def test_gzip_weakens_the_etag_and_the_weak_form_gets_a_304(fake_git):
    fake_git.log["entries"] = [{"hash": f"{index:040x}", "message": "m" * 40} for index in range(40)]
    request, response = _get(views.git_log, gzip=True)
    assert len(response.content) >= 1024
    strong = response["ETag"]
    compressed = _gzip(request, response)
    assert compressed["Content-Encoding"] == "gzip"
    weak = compressed["ETag"]
    assert weak == f"W/{strong}"

    assert _log({}, weak).status_code == 304
    assert _log({}, strong).status_code == 304


@pytest.mark.parametrize("header", [
    '"g1-00000000000000000000000000000000"',
    'W/"g1-00000000000000000000000000000000", "other"',
])
def test_another_etag_gets_a_200(fake_git, header):
    _log()
    response = _log({}, header)
    assert response.status_code == 200
    assert response.content


def test_a_list_that_holds_the_etag_gets_a_304(fake_git):
    etag = _log()["ETag"]
    assert _log({}, f'"other", W/{etag}').status_code == 304


# Vary, methods, wildcard


@pytest.mark.parametrize("name", list(ENDPOINTS))
def test_the_200_and_the_304_carry_vary_accept_encoding(fake_git, name):
    call, query = ENDPOINTS[name]
    first = call(query)
    assert first["Vary"] == "Accept-Encoding"
    second = call(query, first["ETag"])
    assert second.status_code == 304
    assert second["Vary"] == "Accept-Encoding"


def test_gzip_keeps_a_single_vary(fake_git):
    fake_git.log["entries"] = [{"hash": f"{index:040x}", "message": "m" * 40} for index in range(40)]
    request, response = _get(views.git_log, gzip=True)
    assert _gzip(request, response)["Vary"] == "Accept-Encoding"


@pytest.mark.parametrize("view", [views.git_index_files, views.git_log])
@pytest.mark.parametrize("method", ["post", "put", "delete"])
@pytest.mark.parametrize("headers", [
    "etag", {"If-None-Match": "*"}, {"If-Match": '"other"'}, {"If-Unmodified-Since": "Mon, 01 Jan 1990 00:00:00 GMT"},
])
def test_other_methods_get_today_response(fake_git, view, method, headers):
    etag = _get(view)[1]["ETag"]
    _, response = _get(view, method=method, headers={"If-None-Match": etag} if headers == "etag" else headers)
    assert response.status_code == 200
    for header in ("ETag", "Cache-Control", "Vary"):
        assert header not in response
    assert response.content == _get(view)[1].content


@pytest.mark.parametrize("name", list(ENDPOINTS))
def test_if_none_match_star_gets_the_200(fake_git, name):
    call, query = ENDPOINTS[name]
    expected = call(query)
    response = call(query, "*")
    assert response.status_code == 200
    assert response.content == expected.content
    assert response["ETag"] == expected["ETag"]


def test_head_gets_a_304_too(fake_git):
    etag = _index()["ETag"]
    _, response = _get(views.git_index_files, method="head", etag=etag)
    assert response.status_code == 304


# Errors unchanged


def test_resolver_404_has_no_etag(monkeypatch):
    async def resolve(*args, **kwargs):
        raise views.Http404("No Git repository found")

    monkeypatch.setattr(views, "_resolve_session_git_directory", resolve)
    response = _log()
    assert response.status_code == 404
    assert "ETag" not in response
    assert "Cache-Control" not in response
    with pytest.raises(views.Http404):
        _index()


def test_git_error_500_has_no_etag(fake_git, monkeypatch):
    def fail(*args, **kwargs):
        raise git.GitError("fatal")

    monkeypatch.setattr(git, "get_git_log", fail)
    response = _log()
    assert response.status_code == 500
    assert "ETag" not in response
    assert "Cache-Control" not in response


# Kill switch


@pytest.mark.parametrize("name", list(ENDPOINTS))
def test_kill_switch_restores_today(fake_git, settings, name):
    call, query = ENDPOINTS[name]
    etag = call(query)["ETag"]
    settings.GIT_ETAG_ENABLED = False
    response = call(query, etag)
    assert response.status_code == 200
    assert "ETag" not in response
    assert "Cache-Control" not in response
    assert response.content == call(query).content


def test_kill_switch_reads_env(tmp_path):
    def start(name, **extra):
        data_dir = tmp_path / name
        data_dir.mkdir()
        environment = {key: value for key, value in os.environ.items() if not key.startswith("TWICC_")}
        environment.pop("DJANGO_SETTINGS_MODULE", None)
        environment.update(TWICC_DATA_DIR=str(data_dir), **extra)
        return subprocess.Popen(
            [sys.executable, "-c", "import twicc.settings as s; print(s.GIT_ETAG_ENABLED)"],
            env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )

    def read(process):
        stdout, stderr = process.communicate(timeout=60)
        assert process.returncode == 0, stderr
        return stdout.strip().splitlines()[-1]

    # The settings read the environment at import: one interpreter per value, started together.
    processes = [start("one", TWICC_NO_GIT_ETAG="1"), start("true", TWICC_NO_GIT_ETAG="true"), start("unset")]
    try:
        assert [read(process) for process in processes] == ["False", "False", "True"]
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.communicate()


# Exception path


def _capture_views_logger(monkeypatch, caplog):
    monkeypatch.setattr(views.logger, "handlers", [caplog.handler])
    monkeypatch.setattr(views.logger, "disabled", False)
    monkeypatch.setattr(views.logger, "propagate", False)
    monkeypatch.setattr(views.logger, "level", logging.WARNING)


def test_digest_failure_gives_today_response_and_logs_once(fake_git, monkeypatch, caplog):
    _capture_views_logger(monkeypatch, caplog)
    etag = _index()["ETag"]
    monkeypatch.setattr(views, "_git_failure_logged_at", None)

    def boom(content):
        raise RuntimeError("digest failed")

    monkeypatch.setattr(views, "_git_body_etag", boom)
    first = _index({}, etag)
    second = _log({}, etag)
    for response in (first, second):
        assert response.status_code == 200
        assert "ETag" not in response
        assert "Cache-Control" not in response
        assert response.content
    assert orjson.loads(first.content) == INDEX_RESULT
    assert len([record for record in caplog.records if "git conditional" in record.getMessage()]) == 1


def test_digest_failure_logs_again_after_ten_minutes(fake_git, monkeypatch, caplog):
    _capture_views_logger(monkeypatch, caplog)

    def boom(content):
        raise RuntimeError("digest failed")

    monkeypatch.setattr(views, "_git_body_etag", boom)

    def logged():
        return len([record for record in caplog.records if "git conditional" in record.getMessage()])

    monkeypatch.setattr(views, "_git_failure_logged_at", time.monotonic() - 590)
    _index()
    assert logged() == 0
    monkeypatch.setattr(views, "_git_failure_logged_at", time.monotonic() - 600)
    _index()
    assert logged() == 1
    _index()
    assert logged() == 1


def test_failure_after_headers_removes_them(monkeypatch):
    def fail(request, etag=None, response=None):
        raise RuntimeError("conditional failed")

    monkeypatch.setattr(views, "get_conditional_response", fail)
    monkeypatch.setattr(views, "_git_failure_logged_at", None)
    response = HttpResponse(b"{}", content_type="application/json")
    result = views.conditional_git_response(AsyncRequestFactory().get("/"), response)
    assert result is response
    assert "ETag" not in result
    assert "Cache-Control" not in result
    assert "Vary" not in result
    # A Vary the view set stays as it was.
    response = HttpResponse(b"{}", content_type="application/json")
    response["Vary"] = "Cookie"
    assert views.conditional_git_response(AsyncRequestFactory().get("/"), response)["Vary"] == "Cookie"


# Determinism


def test_the_same_result_gives_the_same_etag(fake_git):
    assert _index({"diff_tokens": "1"})["ETag"] == _index({"diff_tokens": "1"})["ETag"]
    assert _log()["ETag"] == _log()["ETag"]
