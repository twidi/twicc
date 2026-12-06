"""Convert an office document or an e-book to Markdown. Run as a child process.

A parser that aborts or eats the memory would take the server down with it, so
``document_content`` runs this file as a script (``python -I``, no ``twicc``
import) and survives whatever happens here.

Usage: document_worker.py PATH

Prints one JSON object: {"markdown": str} or {"failure": str}.
"""

import re
import sys

import anydoc
import orjson

# More than the browser can render comfortably.
MAX_MARKDOWN_SIZE = 2 * 1024 * 1024
MAX_MEMORY = 1024 * 1024 * 1024

# anydoc escapes the "!" and "[" of the text: what is left is a real image.
IMAGE_START = re.compile(r"(?<!\\)!\[")
# Link targets written as HTML, which the preview would show as text.
HTML_ANCHOR = re.compile(r'(?<!\\)<a id="[^"<>]*"></a>')
# Links within the document: nothing in the preview can be their target.
INTERNAL_LINK = re.compile(r"(?<![\\!])\[((?:\\.|[^\[\]\\])*)\]\(#[^()\s]*\)")
# Footnotes, which the preview does not support: a reference, or a note's start.
FOOTNOTE = re.compile(r"(?<!\\)\[\^([\w-]+)\](:?)")


def plain_footnote(match: re.Match) -> str:
    """``[1]`` in the text and in front of the note, both as literal text."""
    return f"\\[{match[1]}\\]"


def convert(path: str) -> dict:
    # Never pass `ocr`: it would send the document to a remote service.
    markdown = anydoc.to_markdown(path)
    # An image that has a URL is one hosted elsewhere: link it, so that opening
    # a document never calls out.
    markdown = IMAGE_START.sub("[", markdown)
    markdown = HTML_ANCHOR.sub("", markdown)
    markdown = FOOTNOTE.sub(plain_footnote, markdown)
    markdown = INTERNAL_LINK.sub(r"\1", markdown)
    if len(markdown) > MAX_MARKDOWN_SIZE:
        return {"failure": "too_large"}
    return {"markdown": markdown}


def limit_resources() -> None:
    try:
        import resource

        # An abort is an expected outcome: no core file in the server's directory.
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_AS, (MAX_MEMORY, MAX_MEMORY))
    except (ImportError, OSError, ValueError):
        pass  # Not enforceable everywhere (macOS); the parent still survives.


def main(path: str) -> None:
    limit_resources()
    try:
        result = convert(path)
    except anydoc.EncryptedError:
        result = {"failure": "encrypted"}
    except anydoc.ResourceLimitError:
        result = {"failure": "too_large"}
    except Exception:
        result = {"failure": "unreadable"}
    sys.stdout.buffer.write(orjson.dumps(result))


if __name__ == "__main__":
    main(sys.argv[1])
