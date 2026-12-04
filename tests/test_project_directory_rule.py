import pytest

from twicc.core.models import Project
from twicc.projects import ensure_project_directory


pytestmark = pytest.mark.django_db(transaction=True)


def test_a_foreign_cwd_never_replaces_the_directory():
    Project.objects.create(id="-srv-b", directory="/srv/b")
    ensure_project_directory("-srv-b", "/srv/a")
    assert Project.objects.get(id="-srv-b").directory == "/srv/b"


def test_a_foreign_cwd_never_sets_a_missing_directory():
    Project.objects.create(id="-srv-b", directory=None)
    ensure_project_directory("-srv-b", "/srv/a")
    assert Project.objects.get(id="-srv-b").directory is None


def test_an_encoding_cwd_sets_the_directory():
    Project.objects.create(id="-srv-b", directory=None)
    ensure_project_directory("-srv-b", "/srv/b")
    assert Project.objects.get(id="-srv-b").directory == "/srv/b"


def test_a_cwd_with_a_character_outside_the_bmp_sets_the_directory():
    Project.objects.create(id="-srv---x", directory=None)  # Claude Code folder name
    ensure_project_directory("-srv---x", "/srv/\U0001F600x")
    assert Project.objects.get(id="-srv---x").directory == "/srv/\U0001F600x"
