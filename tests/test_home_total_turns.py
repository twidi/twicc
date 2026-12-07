"""The home data carries each project's message turns over its whole history."""

from datetime import date, timedelta

import orjson
import pytest
from asgiref.sync import async_to_sync
from django.test import RequestFactory

from twicc import views
from twicc.core.models import Project, WeeklyActivity


@pytest.mark.django_db(transaction=True)
def test_home_data_gives_the_whole_history_turns(fresh_data_dir):
    busy = Project.objects.create(id="-busy", directory="/busy")
    Project.objects.create(id="-idle", directory="/idle")
    this_monday = date.today() - timedelta(days=date.today().weekday())
    old_monday = this_monday - timedelta(weeks=80)  # outside the 52-week window
    for monday, turns in ((this_monday, 5), (old_monday, 7)):
        WeeklyActivity.objects.create(project=busy, provider="claude_code", date=monday, user_message_count=turns)
        WeeklyActivity.objects.create(project=None, provider="claude_code", date=monday, user_message_count=turns)

    response = async_to_sync(views.home_data)(RequestFactory().get("/api/home/"))

    assert orjson.loads(response.content)["project_total_turns"] == {"-busy": 12}
