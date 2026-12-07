"""The bootstrap carries the user's home directory (shown as "~" in project paths)."""

import os

import orjson
import pytest
from asgiref.sync import async_to_sync
from django.test import RequestFactory

from twicc import views


@pytest.mark.django_db(transaction=True)
def test_bootstrap_gives_the_home_directory(fresh_data_dir, monkeypatch):
    monkeypatch.setattr("twicc.tts.config.get_env_secret", lambda key: None)

    response = async_to_sync(views.bootstrap)(RequestFactory().get("/api/bootstrap/"))

    assert response.status_code == 200
    assert orjson.loads(response.content)["home_directory"] == os.path.expanduser("~")
