import pytest

from twicc import rst_content
from twicc.rst_content import get_rst_preview


def render(source):
    return get_rst_preview(source)["html"]


def assert_no_error_block(html):
    assert "system-message" not in html
    assert "System Message" not in html
    assert "problematic" not in html


def test_converts_to_html():
    html = render("Title\n=====\n\nSome **bold** text.\n\n.. code-block:: python\n\n   print('hi')\n")
    assert "<h1" in html and "Title" in html
    assert "<strong>bold</strong>" in html
    assert 'class="code python literal-block"' in html
    assert "print('hi')" in html or "print(&#x27;hi&#x27;)" in html
    assert_no_error_block(html)


def test_a_toctree_is_a_list():
    html = render(".. toctree::\n   :maxdepth: 2\n\n   install\n   guide/usage\n")
    assert "<li><p>install</p></li>" in html
    assert "<li><p>guide/usage</p></li>" in html
    assert "maxdepth" not in html
    assert_no_error_block(html)


def test_an_unknown_directive_shows_its_name_and_its_content():
    html = render(".. versionadded:: 2.0\n\n   The **new** option.\n\n.. py:function:: run(path)\n\n   Runs it.\n")
    assert "versionadded" in html and "2.0" in html
    assert "<strong>new</strong>" in html
    assert "run(path)" in html and "Runs it." in html
    assert_no_error_block(html)


def test_the_text_after_a_version_number_is_rst():
    html = render(".. deprecated:: 3.0 Use ``--fast``.\n")
    assert ">deprecated 3.0<" in html
    assert "``" not in html and "--fast" in html
    assert_no_error_block(html)


def test_the_content_of_a_directive_is_not_a_quote():
    assert "<blockquote" not in render(".. versionadded:: 2.0\n\n   The new option.\n")


def test_a_diagram_directive_keeps_its_source():
    html = render(".. mermaid::\n\n   graph TD\n     A --> B\n")
    assert 'class="code mermaid literal-block"' in html
    assert "A --&gt; B" in html
    assert_no_error_block(html)


def test_unknown_roles_show_their_text():
    html = render("See :ref:`install`, :doc:`The guide <guide/usage>` and :py:func:`~twicc.cli.main`.\n")
    assert "install" in html and "The guide" in html
    assert "guide/usage" not in html
    assert ">main<" in html and "twicc.cli" not in html
    assert ":ref:" not in html
    assert_no_error_block(html)


@pytest.mark.parametrize("source, kept", [
    ("An |undefined| substitution.\n", "undefined"),
    ("A missing_ target.\n", "missing"),
    ("+-----+\n| bad |\n+---\n", "bad"),
    (".. note::\n\nAfter an empty note.\n", "After an empty note."),
])
def test_errors_never_show_an_error_block(source, kept):
    html = render(source)
    assert kept in html
    assert_no_error_block(html)


def test_no_file_is_read_and_no_html_is_injected(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("TOPSECRET")
    html = render(
        f".. include:: {secret}\n\n"
        f".. csv-table::\n   :file: {secret}\n\n"
        ".. raw:: html\n\n   <script>alert(1)</script>\n"
    )
    assert "TOPSECRET" not in html
    assert "<script>" not in html
    assert_no_error_block(html)


def test_a_source_too_large_is_refused(monkeypatch):
    monkeypatch.setattr(rst_content, "MAX_SOURCE_SIZE", 10)
    assert get_rst_preview("x" * 11)["error"]


def test_the_endpoint_converts_the_posted_source(client):
    response = client.post("/api/rst-preview/", {"source": "Title\n=====\n"}, content_type="application/json")
    assert response.status_code == 200
    assert "Title" in response.json()["html"]


@pytest.mark.parametrize("body", ["not json", "{}", '{"source": 3}', "[]"])
def test_the_endpoint_refuses_a_bad_body(client, body):
    response = client.post("/api/rst-preview/", body, content_type="application/json")
    assert response.status_code == 400


def test_the_endpoint_only_accepts_post(client):
    assert client.get("/api/rst-preview/").status_code == 405
