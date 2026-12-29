"""Only forward a bounded, inert subset of an MCP input schema to the grammar."""

import re


def arguments_schema(spec, depth=0):
    basic = {"type": "object"}
    if not isinstance(spec, dict) or depth >= 3:
        return basic
    props = spec.get("properties")
    if not isinstance(props, dict) or len(props) > 24:
        return basic
    fields = {}
    for key, prop in props.items():
        if not re.fullmatch(r"[\w.-]{1,70}", key) or not isinstance(prop, dict):
            return basic
        kind = prop.get("type")
        if kind == "object":
            fields[key] = arguments_schema(prop, depth + 1)
        elif kind in ("string", "integer", "number", "boolean"):
            field = {"type": kind}
            items = prop.get("enum")
            if (
                isinstance(items, list)
                and 0 < len(items) <= 20
                and all(isinstance(x, str) and len(x) <= 120 for x in items)
                and kind == "string"
            ):
                field["enum"] = items
            fields[key] = field
        elif (
            kind == "array"
            and isinstance(prop.get("items"), dict)
            and prop["items"].get("type") in ("string", "integer", "number", "boolean")
        ):
            fields[key] = {"type": "array", "items": {"type": prop["items"]["type"]}}
        else:
            return basic
    required = spec.get("required", [])
    if not isinstance(required, list) or any(not isinstance(x, str) or x not in fields for x in required):
        return basic
    if not fields and spec.get("additionalProperties") is not False:
        return basic
    return dict(
        type="object", properties=fields, required=list(dict.fromkeys(required)), additionalProperties=False
    )
