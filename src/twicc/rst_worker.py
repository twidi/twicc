"""Convert reStructuredText to HTML for its preview. Run as a child process.

``rst_content`` runs this file as a script (``python -I``, no ``twicc`` import):
the parser is pure Python and CPU-bound, and a hostile source can eat the
memory. Running apart also makes it safe to patch docutils' lookups here.

The preview never shows an error block. A large part of the RST files are Sphinx
sources, whose directives and roles docutils does not know.

Usage: rst_worker.py < SOURCE

Prints one JSON object: {"html": str} or {"failure": str}. The HTML is NOT safe
to insert as is (a link can be ``javascript:``): the frontend sanitizes it.
"""

import re
import sys

import orjson
from docutils import nodes
from docutils.core import publish_parts
from docutils.parsers.rst import Directive, directives, roles
from docutils.transforms import Transform
from docutils.writers.html5_polyglot import Writer

# More than the browser can render comfortably.
MAX_HTML_SIZE = 4 * 1024 * 1024
MAX_MEMORY = 1024 * 1024 * 1024

# Sphinx bookkeeping: nothing of it shows in a built page.
HIDDEN_DIRECTIVES = {
    "codeauthor", "currentmodule", "default-domain", "highlight", "index",
    "sectionauthor", "tabularcolumns",
}
# Their content is not RST.
SOURCE_DIRECTIVES = {
    "doctest", "graphviz", "mermaid", "productionlist", "prompt", "testcleanup",
    "testcode", "testoutput", "testsetup",
}
# No argument: text on the first line belongs to the content.
TEXT_DIRECTIVES = {"seealso", "todo"}
# ``name:: VERSION [explanation]``
VERSION_DIRECTIVES = {"deprecated", "versionadded", "versionchanged", "versionremoved"}
# docutils' own, replaced because Sphinx options make them fail.
CODE_DIRECTIVES = {"code", "code-block", "sourcecode"}
# Roles whose text is prose. Any other unknown role names a code object.
PROSE_ROLES = {"any", "doc", "download", "numref", "ref", "term"}

# ``Title <target>``
EXPLICIT_TITLE = re.compile(r"^(.*?)\s*<[^<>]*>$", re.DOTALL)


def display_text(text: str) -> str:
    """What Sphinx would show for a role or a toctree entry."""
    if match := EXPLICIT_TITLE.match(text):
        return match[1]
    if text.startswith("~"):
        return text[1:].rsplit(".", 1)[-1]
    return text.removeprefix("!")


class AnyOptions(dict):
    """An ``option_spec`` that accepts every option."""

    def __bool__(self):
        return True

    def __missing__(self, key):
        return directives.unchanged


def code_block(lines, language: str) -> nodes.literal_block:
    text = "\n".join(lines)
    return nodes.literal_block(text, text, classes=["code", language] if language else ["code"])


class CodeDirective(Directive):
    optional_arguments = 1
    final_argument_whitespace = True
    has_content = True
    option_spec = AnyOptions()

    def run(self):
        language = self.arguments[0].split()[0] if self.arguments else ""
        block = code_block(self.content, language)
        if caption := self.options.get("caption"):
            return [nodes.paragraph("", "", nodes.emphasis(text=caption)), block]
        return [block]


class SphinxDirective(Directive):
    """A directive docutils does not know: its name, its argument, its content."""

    optional_arguments = 1
    final_argument_whitespace = True
    has_content = True
    option_spec = AnyOptions()

    def run(self):
        if self.name in HIDDEN_DIRECTIVES:
            return []
        if self.name == "toctree":
            entries = [
                nodes.list_item("", nodes.paragraph(text=display_text(line.strip())))
                for line in self.content if line.strip()
            ]
            return [nodes.bullet_list("", *entries)] if entries else []
        # The code block has its language label: no other label.
        if self.name in SOURCE_DIRECTIVES:
            return [code_block(self.content, self.name)]
        arguments, explanation = self.arguments, ""
        if self.name in VERSION_DIRECTIVES and arguments:
            version, *rest = arguments[0].split(maxsplit=1)
            arguments, explanation = [version], "".join(rest)
        label = nodes.paragraph("", "", nodes.literal(text=" ".join([self.name, *arguments])))
        result = [label]
        if explanation:
            children, messages = self.state.inline_text(explanation, self.lineno)
            result += [nodes.paragraph(explanation, "", *children), *messages]
        # Not a block quote: the application draws those as quotes of a message.
        body = nodes.container(classes=["rst-directive-body"])
        self.state.nested_parse(self.content, self.content_offset, body)
        if body.children:
            result.append(body)
        return result


class TextDirective(SphinxDirective):
    optional_arguments = 0


def sphinx_role(name, rawtext, text, lineno, inliner, options=None, content=None):
    node_class = nodes.inline if name in PROSE_ROLES else nodes.literal
    return [node_class(rawtext, display_text(nodes.unescape(text)))], []


def patch_docutils() -> None:
    """Give every directive and role docutils does not know a quiet fallback."""
    find_directive = directives.directive
    find_role = roles.role

    def directive(name, language_module, document):
        if name in CODE_DIRECTIVES:
            return CodeDirective, []
        found, messages = find_directive(name, language_module, document)
        if found:
            return found, messages
        return (TextDirective if name in TEXT_DIRECTIVES else SphinxDirective), []

    def role(name, language_module, lineno, reporter):
        found, messages = find_role(name, language_module, lineno, reporter)
        if found:
            return found, messages
        return sphinx_role, []

    directives.directive = directive
    roles.role = role


class QuietMessages(Transform):
    """Remove the error reports. Keep the source an error report carries: it is
    the only trace of the block that failed."""

    default_priority = 999  # after every transform that can add a message

    def apply(self):
        for section in list(self.document.findall(nodes.section)):
            if "system-messages" in section["classes"]:
                section.parent.remove(section)
        for message in list(self.document.findall(nodes.system_message)):
            parent = message.parent
            index = parent.index(message)
            parent[index:index + 1] = [child for child in message.children if isinstance(child, nodes.literal_block)]
        for problem in list(self.document.findall(nodes.problematic)):
            # An unresolved ``name_`` or ``|name|`` reads as its name.
            text = problem.astext().strip("|").rstrip("_")
            problem.parent.replace(problem, nodes.inline(text=text or problem.astext()))


class QuietWriter(Writer):
    def get_transforms(self):
        return [*super().get_transforms(), QuietMessages]


SETTINGS = {
    # No docutils.conf of the machine or of the current directory.
    "_disable_config": True,
    # A preview never reads another file, and never takes HTML from the source.
    "file_insertion_enabled": False,
    "raw_enabled": False,
    # Warnings stay in the tree: they carry the source of the failed blocks.
    "report_level": 2,
    "halt_level": 5,
    "warning_stream": False,
    "traceback": True,
    "embed_stylesheet": False,
    # The frontend highlights the code blocks.
    "syntax_highlight": "none",
    # The browser draws MathML without any stylesheet.
    "math_output": "MathML",
}


def convert(source: str) -> dict:
    patch_docutils()
    html = publish_parts(source, writer=QuietWriter(), settings_overrides=SETTINGS)["html_body"]
    if len(html) > MAX_HTML_SIZE:
        return {"failure": "too_large"}
    return {"html": html}


def limit_resources() -> None:
    try:
        import resource

        # An abort is an expected outcome: no core file in the server's directory.
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_AS, (MAX_MEMORY, MAX_MEMORY))
    except (ImportError, OSError, ValueError):
        pass  # Not enforceable everywhere (macOS); the parent still survives.


def main() -> None:
    limit_resources()
    try:
        result = convert(sys.stdin.buffer.read().decode("utf-8", errors="replace"))
    except MemoryError:
        result = {"failure": "too_large"}
    except Exception:
        result = {"failure": "unreadable"}
    sys.stdout.buffer.write(orjson.dumps(result))


if __name__ == "__main__":
    main()
