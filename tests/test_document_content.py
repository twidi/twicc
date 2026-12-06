import zipfile

import pytest

from twicc import document_content
from twicc.document_content import get_document_content
from twicc.document_worker import FOOTNOTE, HTML_ANCHOR, IMAGE_START, INTERNAL_LINK, plain_footnote


def write_docx(path, body):
    """A minimal Word document made of the given WordprocessingML paragraphs."""
    ns = "http://schemas.openxmlformats.org"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml", (
            f'<Types xmlns="{ns}/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Override PartName="/word/document.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'
        ))
        archive.writestr("_rels/.rels", (
            f'<Relationships xmlns="{ns}/package/2006/relationships">'
            f'<Relationship Id="r1" Type="{ns}/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            '</Relationships>'
        ))
        archive.writestr("word/document.xml", f'<w:document xmlns:w="{ns}/wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>')


def paragraph(text, bold=False):
    properties = "<w:rPr><w:b/></w:rPr>" if bold else ""
    return f"<w:p><w:r>{properties}<w:t>{text}</w:t></w:r></w:p>"


def test_converts_to_markdown(tmp_path):
    path = tmp_path / "letter.docx"
    write_docx(path, paragraph("Hello") + paragraph("important", bold=True))
    markdown = get_document_content(str(path))["markdown"]
    assert "Hello" in markdown
    assert "**important**" in markdown


def test_an_image_in_the_text_is_not_turned_into_a_link(tmp_path):
    path = tmp_path / "literal.docx"
    write_docx(path, paragraph("![not an image](https://example.com/a.png)"))
    assert "!\\[" in get_document_content(str(path))["markdown"] or "\\!" in get_document_content(str(path))["markdown"]
    assert IMAGE_START.sub("[", "![a](https://example.com/a.png)") == "[a](https://example.com/a.png)"


def test_html_anchors_are_removed():
    assert HTML_ANCHOR.sub("", 'a<a id="x-1"></a>[1](#x-2)') == "a[1](#x-2)"


def test_internal_links_become_text():
    assert INTERNAL_LINK.sub(r"\1", "[Part one](#p-1) [out](https://example.com/#a)") == "Part one [out](https://example.com/#a)"


def test_footnotes_become_plain_numbers():
    assert FOOTNOTE.sub(plain_footnote, "see.[^1]\n\n[^1]: Note") == "see.\\[1\\]\n\n\\[1\\] Note"


@pytest.mark.parametrize("filename", ["a.docx", "a.doc", "a.odt", "a.rtf", "a.pptx", "a.ppt", "a.odp", "a.epub"])
def test_broken_file(tmp_path, filename):
    path = tmp_path / filename
    path.write_bytes(b"not a document" * 50)
    assert "Cannot read" in str(get_document_content(str(path))["error"])


def test_other_extensions_are_refused(tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text("hello")
    assert "error" in get_document_content(str(path))


def test_size_limit(tmp_path, monkeypatch):
    path = tmp_path / "a.docx"
    write_docx(path, paragraph("x"))
    monkeypatch.setattr(document_content, "MAX_FILE_SIZE", 10)
    assert "too large" in str(get_document_content(str(path))["error"])


def test_a_dead_reader_is_an_error(tmp_path, monkeypatch):
    path = tmp_path / "a.docx"
    write_docx(path, paragraph("x"))
    worker = tmp_path / "dies.py"
    # The signal of the out-of-memory killer. An abort would also write a core dump.
    worker.write_text("import os, signal\nos.kill(os.getpid(), signal.SIGKILL)\n")
    monkeypatch.setattr(document_content, "WORKER", worker)
    assert "too large" in str(get_document_content(str(path))["error"])
