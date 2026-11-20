"""A sidecar scan reads only the sidecars that changed since the previous scan."""

import os

import orjson
import pytest

from twicc.providers.claude_code import subagent_meta
from twicc.providers.claude_code.subagent_meta import read_subagent_metas


@pytest.fixture
def reads(monkeypatch):
    seen = []
    original = subagent_meta.read_subagent_meta

    def counted(directory, agent_id):
        seen.append(agent_id)
        return original(directory, agent_id)

    monkeypatch.setattr(subagent_meta, "read_subagent_meta", counted)
    monkeypatch.setattr(subagent_meta, "_meta_cache", subagent_meta.OrderedDict())
    return seen


def write(directory, agent_id, tool):
    (directory / f"agent-{agent_id}.meta.json").write_bytes(orjson.dumps({"toolUseId": tool}))


def tools(directory):
    return {agent_id: meta.tool_use_id for agent_id, meta in read_subagent_metas(directory).items()}


def test_a_rescan_reads_only_new_and_changed_sidecars(tmp_path, reads):
    for number in range(3):
        write(tmp_path, f"a{number}", f"tool_{number}")
    (tmp_path / "agent-a0.jsonl").write_text("")  # not a sidecar
    assert tools(tmp_path) == {"a0": "tool_0", "a1": "tool_1", "a2": "tool_2"}
    assert sorted(reads) == ["a0", "a1", "a2"]

    reads.clear()
    assert tools(tmp_path) == {"a0": "tool_0", "a1": "tool_1", "a2": "tool_2"}
    assert reads == []  # nothing changed: nothing read

    write(tmp_path, "a3", "tool_3")
    (tmp_path / "agent-a1.meta.json").write_bytes(orjson.dumps({"toolUseId": "tool_1", "finished": True}))
    (tmp_path / "agent-a2.meta.json").unlink()
    assert tools(tmp_path) == {"a0": "tool_0", "a1": "tool_1", "a3": "tool_3"}
    assert sorted(reads) == ["a1", "a3"]


def test_a_replaced_sidecar_of_the_same_size_is_read_again(tmp_path, reads):
    write(tmp_path, "a1", "tool_x")
    assert tools(tmp_path) == {"a1": "tool_x"}
    replacement = tmp_path / "replacement"
    replacement.write_bytes(orjson.dumps({"toolUseId": "tool_y"}))  # same size, new inode
    os.replace(replacement, tmp_path / "agent-a1.meta.json")
    reads.clear()
    assert tools(tmp_path) == {"a1": "tool_y"}
    assert reads == ["a1"]


def test_the_cache_keeps_a_bounded_number_of_directories(tmp_path, reads, monkeypatch):
    monkeypatch.setattr(subagent_meta, "META_CACHE_DIRECTORIES", 1)
    first, second = tmp_path / "first", tmp_path / "second"
    for directory in (first, second):
        directory.mkdir()
        write(directory, "a1", "tool")
    tools(first)
    tools(second)
    reads.clear()
    tools(first)  # dropped when the second directory was scanned
    assert reads == ["a1"]
    assert list(subagent_meta._meta_cache) == [os.fspath(first)]


def test_a_missing_directory_has_no_sidecars(tmp_path, reads):
    assert read_subagent_metas(tmp_path / "missing") == {}
