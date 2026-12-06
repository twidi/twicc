"""Prepare ordinary MCP commands without invoking them or importing the catalog."""
from copy import deepcopy
from functools import lru_cache
from typing import NamedTuple

from jsonschema.exceptions import best_match
from jsonschema.validators import validator_for
import orjson

from twicc.rpc.generator import CommandSpec


class UnknownToolError(Exception):
    pass


class PreparedTool(NamedTuple):
    name: str
    spec: CommandSpec
    arguments: dict


@lru_cache(maxsize=512)
def schema_validator(name: str, schema_bytes: bytes):
    """The validator of a tool's schema, checked against its metaschema once.

    The schema bytes are part of the key: an injected registry never reuses a stale validator.
    """
    schema = orjson.loads(schema_bytes)
    cls = validator_for(schema)
    cls.check_schema(schema)
    return cls(schema)


def check_caller_arguments(name: str, arguments: dict, *, external: bool) -> None:
    if not external:
        return
    from twicc.cli._remote import HOST_BOUND_PARAMS

    if name == "whoami":
        raise UnknownToolError(name)
    if name == "topology" and not arguments.get("session_id"):
        raise ValueError("External MCP requires an explicit session_id for topology.")
    for key, value in arguments.items():
        values = value if isinstance(value, list) else [value]
        if key in HOST_BOUND_PARAMS and any(v in ("self", "parent") for v in values):
            raise ValueError(f"External MCP requires explicit IDs for {key}.")


def prepare_tool(name: str, arguments: dict, *, registry: dict[str, CommandSpec],
                 external: bool) -> PreparedTool:
    spec = registry.get(name)
    if spec is None:
        raise UnknownToolError(name)
    # ``jsonschema.validate``, with the schema checked once per schema instead of at each call.
    error = best_match(schema_validator(name, orjson.dumps(spec.validation_schema)).iter_errors(arguments))
    if error is not None:
        raise error
    check_caller_arguments(name, arguments, external=external)
    return PreparedTool(name, spec, deepcopy(arguments))
