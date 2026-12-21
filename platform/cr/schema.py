from __future__ import annotations

from cr import errors

ERROR_CODE = "ErrorCodeEnum"
FIELD_ERROR = "FieldError"
ERRORS = "Errors"
REFUSED = {"description": "refused",
           "content": {"application/json": {"schema": {"$ref": f"#/components/schemas/{ERRORS}"}}}}


def error_components() -> dict:
    shape = {
        "type": "object",
        "properties": {"errors": {"type": "array", "items": {"$ref": f"#/components/schemas/{FIELD_ERROR}"}}},
        "required": ["errors"],
    }
    return {
        ERROR_CODE: {"type": "string", "enum": sorted(errors.CODES)},
        FIELD_ERROR: {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "code": {"$ref": f"#/components/schemas/{ERROR_CODE}"},
                "line": {"type": "integer"},
                "params": {"type": "object", "additionalProperties": {}},
            },
            "required": ["path", "code"],
        },
        ERRORS: shape,
    }


def error_shape(result, generator, request, public):
    schemas = result.setdefault("components", {}).setdefault("schemas", {})
    schemas.update(error_components())
    for item in result.get("paths", {}).values():
        for operation in item.values():
            operation.setdefault("responses", {})["default"] = REFUSED
    return result
