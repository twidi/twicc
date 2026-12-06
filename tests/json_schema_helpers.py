"""JSON Schema validation that checks each schema against its metaschema once."""

import jsonschema
import orjson

_validators = {}


def validate_json(instance, schema) -> None:
    """``jsonschema.validate(instance, schema)``, with the schema check done once per schema.

    ``jsonschema.validate`` checks the schema against its metaschema at every
    call: tens of milliseconds for the batch output schema, far more than the
    validation of one payload. A schema is recognized by its content, so a
    schema that changes is checked again.
    """
    key = orjson.dumps(schema, option=orjson.OPT_SORT_KEYS)
    validator = _validators.get(key)
    if validator is None:
        validator_class = jsonschema.validators.validator_for(schema)
        validator_class.check_schema(schema)
        validator = _validators[key] = validator_class(schema)
    error = jsonschema.exceptions.best_match(validator.iter_errors(instance))
    if error is not None:
        raise error
