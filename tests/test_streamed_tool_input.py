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
