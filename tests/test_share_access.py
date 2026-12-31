"""Who can read what through a share link: every public route, in every state that closes the link."""

import asyncio
import re
from datetime import timedelta

import orjson
import pytest
from asgiref.sync import sync_to_async
from django.conf import settings as django_settings
from django.test import AsyncClient
from django.utils import timezone

from twicc import paths, urls
from twicc.auth.hashers import hash_password
from twicc.core.models import ArtifactBookmark, PinMode, Project, Session, SessionItem, SessionType, Share
from twicc.core.services.share_tokens import mint_token

# Read from the URL table: a new share route is covered without a change here.
ROUTES = sorted(
    str(entry.pattern) for entry in urls.urlpatterns
    if str(entry.pattern).startswith("share/<str:token>/") and str(entry.pattern) != "share/<str:token>/auth"
)
ARGUMENTS = {"line_num": "1", "index": "0", "tool_id": "toolu_1", "subagent_id": "agent-1", "filename": "shot.png",
             "asset": "index.html", "asset_path": "index.html", "source_session_id": "shared", "artifact_id": "art"}
MEDIA = "/media/shot.png?line=1"
CONTENT = ("/", "/api/items/?range=1:1", MEDIA)


def _run(coro):
    return asyncio.run(coro)


def _session(session_id, project, secret):
    now = timezone.now()
    session = Session.objects.create(
        id=session_id, project=project, provider="claude_code", file_path=f"{session_id}.jsonl", type=SessionType.SESSION,
        created_at=now, last_new_content_at=now, user_message_count=1, last_line=1,
        compute_version=django_settings.CLAUDE_CODE_COMPUTE_VERSION,
    )
    folder = paths.get_session_artifacts_dir(session_id)
    folder.mkdir(parents=True)
    (folder / "shot.png").write_bytes(secret.encode())
    SessionItem.objects.create(
        session=session, line_num=1, display_level=1, kind="user_message",
        content=orjson.dumps({
            "type": "user", "message": {"role": "user", "content": f"See /artifacts/{session.pk}/shot.png"},
        }).decode(),
    )
    return session


@pytest.fixture
def client(settings):
    settings.TWICC_PASSWORD_HASH = ""
    return AsyncClient()


@pytest.fixture
def sessions(transactional_db, monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "get_data_dir", lambda: tmp_path)
    project = Project.objects.create(id="-tmp-access", directory="/tmp/access")
    return _session("shared", project, "OPEN"), _session("private", project, "SECRET")


def _share(session, **fields):
    return Share.objects.create(
        kind="session", token=mint_token(), session=session, options={"mode": "live", "max_display_mode": "normal"}, **fields,
    )


async def _body(response):
    if not response.streaming:
        return response.content
    if response.is_async:
        return b"".join([chunk async for chunk in response])
    return await sync_to_async(b"".join)(response)


def _get(client, share, path):
    async def fetch():
        response = await client.get(f"/share/{share.token}{path}")
        return response.status_code, await _body(response)

    return _run(fetch())


def _assert_closed(client, share, expected):
    """Check both methods on every route. Content GETs also require the exact status and password error."""
    async def check():
        prefix = f"/share/{share.token}"
        checked = set()
        for path in CONTENT:
            response = await client.get(prefix + path)
            body = await _body(response)
            assert response.status_code == expected, path
            if expected == 401:
                assert orjson.loads(body) == {"error": "share_password_required"}, path
            checked.add(prefix + path.partition("?")[0])

        arguments = {**ARGUMENTS, "token": share.token}
        for route in ROUTES:
            url = "/" + re.sub(r"<\w+:(\w+)>", lambda match: arguments[match[1]], route)
            if url not in checked:
                response = await client.get(url + "?range=1:1&line=1")
                assert response.status_code in (expected, 405), ("GET", route)
            response = await client.post(url, data=b"{}", content_type="application/json")
            assert response.status_code in (expected, 405), ("POST", route)

    _run(check())


def _login(client, share, password):
    response = _run(client.post(f"/share/{share.token}/auth", data=f"password={password}",
                                content_type="application/x-www-form-urlencoded"))
    return response.status_code == 302


def test_an_open_link_gives_the_content_of_its_session(client, sessions):
    share = _share(sessions[0])
    for path in CONTENT:
        status, body = _get(client, share, path)
        assert (status, b"SECRET" in body) == (200, False), path


@pytest.mark.parametrize("state", ["revoked", "expired", "deleted", "unavailable"])
def test_a_closed_link_gives_nothing(client, sessions, state):
    share = _share(sessions[0])
    assert _get(client, share, MEDIA)[0] == 200
    if state == "revoked":
        Share.objects.filter(pk=share.pk).update(revoked_at=timezone.now())
    elif state == "expired":
        Share.objects.filter(pk=share.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
    elif state == "deleted":
        Share.objects.filter(pk=share.pk).delete()
    else:
        Session.objects.filter(pk=share.session_id).update(stale=True)
    _assert_closed(client, share, 404)


def test_a_password_protects_every_route(client, sessions):
    share = _share(sessions[1], password_hash=hash_password("right"))
    other = _share(sessions[0], password_hash=hash_password("other"))

    _assert_closed(client, share, 401)
    assert not _login(client, share, "wrong")
    _assert_closed(client, share, 401)
    # The password of another link opens that link only.
    assert _login(client, other, "other")
    assert _get(client, other, MEDIA)[0] == 200
    _assert_closed(client, share, 401)
    assert _login(client, share, "right")
    assert b"SECRET" in _get(client, share, MEDIA)[1]
    # A new password closes the link for those who had the old one.
    Share.objects.filter(pk=share.pk).update(password_hash=hash_password("new"))
    _assert_closed(client, share, 401)


def test_a_password_added_then_removed_closes_then_opens_every_file(client, sessions):
    share = _share(sessions[0])
    for password, expected in (("", 200), ("added", 401), ("", 200)):
        Share.objects.filter(pk=share.pk).update(password_hash=hash_password(password) if password else "")
        assert {path: _get(client, share, path)[0] for path in CONTENT} == dict.fromkeys(CONTENT, expected)


def test_a_link_never_reaches_the_files_of_another_session(client, sessions):
    """The session "private" is behind a password. Its paths are known, but not the password."""
    _share(sessions[1], password_hash=hash_password("right"))
    share = _share(sessions[0])
    folder = paths.get_session_artifacts_dir("private")
    for path in (
        "/media/..%2Fprivate%2Fshot.png?line=1", f"/media/{'%2F'.join(folder.parts[1:])}%2Fshot.png?line=1",
        f"/{folder}/shot.png", "/../../artifacts/private/shot.png", "/api/subagent/private/items/?range=1:1",
        "/api/subagent/private/items/metadata/", "/inline-artifacts/private/art/index.html",
    ):
        status, body = _get(client, share, path)
        assert (status, b"SECRET" in body) == (404, False), path
    assert _get(client, share, "/media/shot.png")[0] == 404
    assert _get(client, share, "/media/shot.png?line=2")[0] == 404
    assert _get(client, share, MEDIA) == (200, b"OPEN")


def test_a_session_link_and_an_artifact_link_do_not_mix(client, sessions):
    bookmark = ArtifactBookmark.objects.create(
        session=sessions[1], project=sessions[1].project, relative_path="shot.png", name="Shot", scope=PinMode.ALL)
    share = Share.objects.create(kind="artifact", token=mint_token(), artifact_bookmark=bookmark, options={})
    for path in CONTENT[1:]:
        assert _get(client, share, path)[0] == 404, path
