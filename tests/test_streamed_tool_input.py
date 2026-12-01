"""A streamed tool input is parsed only as far as the status line needs, then exactly at the end."""
import time

import orjson
import pytest

from twicc.providers.claude_code.agent import streamed_tool_input as module
from twicc.providers.claude_code.agent.streamed_tool_input import StreamedToolInput


class _Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def _chunks(value: dict, size: int = 40) -> list[str]:
    text = orjson.dumps(value).decode()
    return [text[index:index + size] for index in range(0, len(text), size)]


def test_the_first_chunk_is_parsed_at_once_then_at_most_once_per_interval():
    clock = _Clock()
    streamed = StreamedToolInput(clock)
    assert streamed.add('{"file_path": "/tmp/a') == {'file_path': '/tmp/a'}
    clock.now += module.PARSE_INTERVAL / 2
    assert streamed.add('.py", "co') is None  # too soon
    clock.now += module.PARSE_INTERVAL
    assert streamed.add('ntent": "x') == {'file_path': '/tmp/a.py', 'content': 'x'}


def test_a_complete_prefix_is_parsed_once_then_never_again():
    clock = _Clock()
    streamed = StreamedToolInput(clock)
    chunks = _chunks({'command': 'echo ' + 'y' * 10_000, 'description': 'Print many y'})
    parses = []
    for chunk in chunks:
        clock.now += 0.001  # chunks arrive faster than the interval
        if (parsed := streamed.add(chunk)) is not None:
            parses.append(parsed)
    # The first chunk, then the chunk that completes the prefix: never the 250 later ones.
    assert len(parses) == 2
    assert parses[-1]['command'].startswith('echo yyy')
    assert len(parses[-1]['command']) < module.PARSE_PREFIX
    assert 'description' not in parses[-1]
    # The end of the block gives the exact input, the description written after the command included.
    assert streamed.final() == {'command': 'echo ' + 'y' * 10_000, 'description': 'Print many y'}


def test_a_long_input_costs_a_bounded_time():
    """The old code re-parsed the whole input at every chunk: seconds for a few KB."""
    content = 'def f(x):\n    return x * 2  # é\n' * 2000  # 64 KB, escapes and accents
    streamed = StreamedToolInput()  # the real clock: no interval saves a parse here
    started = time.perf_counter()
    for chunk in _chunks({'file_path': '/tmp/x.py', 'content': content}):
        streamed.add(chunk)
    assert streamed.final()['content'] == content
    assert time.perf_counter() - started < 0.5


def test_an_invalid_complete_input_falls_back_to_the_prefix():
    streamed = StreamedToolInput()
    streamed.add('{"pattern": "TODO", "path": "src')
    assert streamed.final() == {'pattern': 'TODO', 'path': 'src'}


@pytest.mark.parametrize('text', ['[1, 2', '"just a string'])
def test_a_non_object_input_is_no_input(text):
    streamed = StreamedToolInput()
    assert streamed.add(text) is None
    assert streamed.final() is None


# ----------------------------------------------------------------------
# Streaming parse: exact prefix closer + orjson, json_repair only for an ambiguous end
# ----------------------------------------------------------------------


@pytest.fixture
def repair_calls(monkeypatch):
    """Prefixes the streaming parse handed to ``json_repair`` (which still parses them)."""
    calls = []
    real = module.json_repair

    class Spy:
        @staticmethod
        def loads(text):
            calls.append(text)
            return real.loads(text)

    monkeypatch.setattr(module, 'json_repair', Spy)
    return calls


def _parse_once(prefix: str):
    """The streaming parse of ``prefix`` (a first chunk is always parsed at once)."""
    return StreamedToolInput(_Clock()).add(prefix)


CLEAN_PREFIXES = [
    '{',
    '{"command": "ls -la /tmp',
    '{"command": "ls -la /tmp", ',
    '{"command": "ls -la /tmp",',
    '{"command": "ls", "description": "List"',
    '{"command": "ls", "description": "List" ',
    '{"old_string": "a\\nb\\t\\"q\\" \\\\ \\u00e9t',
    '{"edits": [',
    '{"edits": [{"old_string": "x", "new_string": "y"}, ',
    '{"edits": [{"old_string": "x", "new_string": "y"}, {"old_string": "z',
    '{"todos": [{"content": "a", "done": true}, {"content": "b", "done": false, "n": 12}, {"n": null}',
    '{"file_path": "/tmp/é😀.py", "limit": 20, ',
    '{"a": {"b": {"c": "deep',
]


@pytest.mark.parametrize('prefix', CLEAN_PREFIXES)
def test_a_clean_prefix_parses_like_json_repair_without_it(prefix, repair_calls):
    import json_repair  # the reference the status line was built from
    assert _parse_once(prefix) == json_repair.loads(prefix)
    assert repair_calls == []


@pytest.mark.parametrize('prefix, value', [
    ('{"command": "echo a ', 'echo a'),
    ('{"command": "echo a\\n', 'echo a'),
    ('{"command": "echo a\\t\\n  ', 'echo a'),
    ('{"command": "echo a\\u0020', 'echo a'),
    ('{"command": "echo a\\n"', 'echo a'),       # complete, ending with a newline, in a cut document
    ('{"command": "echo a\\n",', 'echo a'),
])
def test_trailing_whitespace_of_the_open_string_is_stripped_like_json_repair(prefix, value, repair_calls):
    import json_repair
    assert _parse_once(prefix) == {'command': value} == json_repair.loads(prefix)
    assert repair_calls == []


@pytest.mark.parametrize('prefix', [
    '{"command": "echo \\',            # cut escape
    '{"command": "echo \\u00',         # cut \uXXXX
    '{"limit": 12',                    # number that may go on
    '{"replace_all": tr',              # cut literal
    '{"replace_all": nul',
    '{"command": "ls", "desc',         # inside a key
    '{"command": "ls", "description"',  # key without its colon
    '{"command": "ls", "description":',  # colon without its value
    '{"command": "ls", "description": ',
    '{"command": "ls, ',               # open value ending with a comma: json_repair cuts it
    '{"command": "ls}',                # open value ending with a brace: json_repair cuts it
    '{"edits": [{',                    # empty object in an array: json_repair drops it
    '{"edits": [{}',
    '{"edits": [[',
])
def test_an_ambiguous_end_falls_back_to_json_repair(prefix, repair_calls):
    import json_repair
    expected = json_repair.loads(prefix)
    assert _parse_once(prefix) == (expected if isinstance(expected, dict) else None)
    assert repair_calls == [prefix]


@pytest.mark.parametrize('prefix', ['[1, 2', '"just a', '  {"a": 1', '{"a": 1}}', '{"a" 1'])
def test_a_prefix_that_is_not_an_object_prefix_is_never_closed(prefix, repair_calls):
    import json_repair
    expected = json_repair.loads(prefix)
    assert _parse_once(prefix) == (expected if isinstance(expected, dict) else None)
    assert repair_calls == [prefix]


@pytest.mark.parametrize('value', [
    {'command': 'cd /tmp && grep -rn "x" . | head -5', 'description': 'Find x'},
    {'file_path': '/tmp/a.py', 'old_string': 'def f():\n\treturn "é"\n', 'new_string': 'pass', 'replace_all': False},
    {'edits': [{'old_string': 'a', 'new_string': 'b'}, {'old_string': '{x}', 'new_string': '[y]'}], 'n': 3},
    {'pattern': 'TODO|FIXME', 'path': 'src', '-n': True, 'head_limit': 20, 'glob': None},
])
def test_every_chunk_boundary_parses_like_json_repair(value):
    """Fed one character at a time across chunk boundaries: the incremental scan stays exact."""
    import json_repair
    text = orjson.dumps(value).decode()
    clock = _Clock()
    streamed = StreamedToolInput(clock)
    for index, char in enumerate(text):
        clock.now += 2 * module.PARSE_INTERVAL
        prefix = text[:index + 1]
        expected = json_repair.loads(prefix)
        assert streamed.add(char) == (expected if isinstance(expected, dict) else None), prefix
