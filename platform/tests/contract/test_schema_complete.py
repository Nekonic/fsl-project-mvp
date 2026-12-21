import pytest
from drf_spectacular.generators import EndpointEnumerator, SchemaGenerator
from drf_spectacular.openapi import AutoSchema

from cr import errors

SCHEMA_ROUTES = {"/api/schema/"}
BODY_METHODS = {"post", "put", "patch"}
SIDES = ("attack", "defence")
TYPED = {"type", "$ref", "allOf", "oneOf", "anyOf", "enum"}


def generated(monkeypatch=None):
    undeclared = {"request": set(), "responses": set()}
    if monkeypatch is not None:
        monkeypatch.setattr(AutoSchema, "get_request_serializer",
                            lambda schema: undeclared["request"].add((schema.path, schema.method.lower())))
        monkeypatch.setattr(AutoSchema, "get_response_serializers",
                            lambda schema: undeclared["responses"].add((schema.path, schema.method.lower())))
    return SchemaGenerator().get_schema(request=None, public=True), undeclared


@pytest.fixture(scope="module")
def schema():
    return generated()[0]


def operations(schema):
    return [(path, method, operation) for path, item in schema["paths"].items()
            for method, operation in item.items()]


def test_every_api_route_is_in_the_schema(schema):
    routed = {(path, method.lower()) for path, _, method, _ in EndpointEnumerator().get_api_endpoints()
              if path.startswith("/api/") and path not in SCHEMA_ROUTES and method not in ("OPTIONS", "HEAD")}

    assert sorted(routed - {(path, method) for path, method, _ in operations(schema)}) == []


def test_every_operation_declares_its_request_and_its_responses(monkeypatch):
    _, undeclared = generated(monkeypatch)

    assert sorted(undeclared["request"]) == []
    assert sorted(undeclared["responses"]) == []


def test_the_checker_sees_a_view_that_declares_nothing(monkeypatch, settings):
    settings.ROOT_URLCONF = "tests.contract.broken_urls"

    _, undeclared = generated(monkeypatch)

    assert ("/broken/", "get") in undeclared["responses"]


def test_every_request_body_is_a_serializer(schema):
    loose = [(path, method) for path, method, operation in operations(schema)
             if "requestBody" in operation
             and "$ref" not in operation["requestBody"]["content"]["application/json"]["schema"]]

    assert loose == []


def test_every_body_method_without_a_body_says_so_on_purpose(schema):
    bodiless = sorted((path, method) for path, method, operation in operations(schema)
                      if method in BODY_METHODS and "requestBody" not in operation)

    assert all(path.endswith(("/close/", "/heartbeat/", "/start/", "/end/", "/join/", "/forfeit/", "/logout/",
                              "/approve/", "/disable/", "/next/", "/check/", "/fabric/", "/pool/", "/vpn/profile/",
                              "/discard/", "/range/", "/users/{username}/password/"))
               for path, _ in bodiless), bodiless


def test_every_success_response_has_a_serializer_unless_it_is_empty_by_status(schema):
    shapeless = []
    for path, method, operation in operations(schema):
        for status, answer in operation["responses"].items():
            if not str(status).startswith("2"):
                continue
            content = answer.get("content") or {}
            body = (content.get("application/json") or content.get("text/event-stream") or {}).get("schema")
            if str(status) == "204":
                if body is not None:
                    shapeless.append((path, method, status, "a 204 with a body"))
            elif not body:
                shapeless.append((path, method, status, "no serializer"))

    assert shapeless == []


def test_every_operation_answers_a_refusal_in_the_one_error_shape(schema):
    without = [(path, method) for path, method, operation in operations(schema)
               if operation["responses"].get("default", {}).get("content", {}).get("application/json", {})
               .get("schema", {}).get("$ref") != "#/components/schemas/Errors"]

    assert without == []


def test_every_attack_or_defence_operation_carries_exactly_its_one_side_tag(schema):
    wrong = []
    for path, method, operation in operations(schema):
        tags = set(operation.get("tags", ()))
        side = next((one for one in SIDES if f"/{one}/" in path.split("{round_id}", 1)[-1]), None)
        if side is not None and "/terminal-auth/" not in path and tags != {side}:
            wrong.append((path, method, sorted(tags)))
        if side is None and tags & set(SIDES):
            wrong.append((path, method, sorted(tags)))

    assert wrong == []


def test_every_domain_error_code_is_in_the_error_code_enum(schema):
    exported = set(schema["components"]["schemas"]["ErrorCodeEnum"]["enum"])

    assert sorted(errors.CODES - exported) == []
    assert sorted(exported - errors.CODES) == []


ANSWERED_UNTYPED = {
    "CheckLine.params{}": "the values its note's text is written with",
    "Event.body{}": "a body of its own per event kind",
    "FieldError.params{}": "the values its code's text is written with",
    "StoredWargame.document{}": "the wargame document, held by the document check",
    "ToolSpec.args_schema{}": "a JSON Schema",
    "WargameExport.document{}": "the wargame document, held by the document check",
    "WargameVersion.check_result{}": "the stored result of the check that version ran",
}
COMBINED = ("allOf", "anyOf", "oneOf")


def untyped_at(shape: dict, where: str):
    if not TYPED & shape.keys():
        yield where
    elif shape.get("type") == "object" and "properties" not in shape and "additionalProperties" not in shape:
        yield where
    for name, inner in shape.get("properties", {}).items():
        yield from untyped_at(inner, f"{where}.{name}")
    if isinstance(shape.get("items"), dict):
        yield from untyped_at(shape["items"], f"{where}[]")
    if shape.get("additionalProperties") is True:
        yield f"{where}{{}}"
    elif isinstance(shape.get("additionalProperties"), dict):
        yield from untyped_at(shape["additionalProperties"], f"{where}{{}}")
    for combined in COMBINED:
        for at, inner in enumerate(shape.get(combined, ())):
            yield from untyped_at(inner, f"{where}<{at}>")


def named_in(shape) -> set[str]:
    if isinstance(shape, dict):
        named = {shape["$ref"].rsplit("/", 1)[-1]} if "$ref" in shape else set()
        return named.union(*(named_in(inner) for inner in shape.values()))
    if isinstance(shape, list):
        return set().union(*(named_in(inner) for inner in shape))
    return set()


def answered_components(schema) -> set[str]:
    components = schema["components"]["schemas"]
    waiting = set().union(*(named_in(operation["responses"]) for _, _, operation in operations(schema)))
    reached: set[str] = set()
    while waiting:
        name = waiting.pop()
        reached.add(name)
        waiting |= named_in(components[name]) - reached
    return reached


def test_the_type_check_looks_inside_maps_lists_and_combined_shapes():
    assert list(untyped_at({"type": "object", "additionalProperties": {}}, "A")) == ["A{}"]
    assert list(untyped_at({"type": "object", "additionalProperties": True}, "A")) == ["A{}"]
    assert list(untyped_at({"type": "object"}, "A")) == ["A"]
    assert list(untyped_at({"type": "object", "properties": {"b": {"type": "array", "items": {}}}}, "A")) == ["A.b[]"]
    assert list(untyped_at({"oneOf": [{"type": "string"}, {}]}, "A")) == ["A<1>"]
    assert list(untyped_at({"type": "object", "additionalProperties": {"type": "string"}}, "A")) == []
    assert list(untyped_at({"type": "object", "properties": {}}, "A")) == []


def test_the_answered_components_are_those_a_response_reaches_and_no_request_body():
    shape = {"paths": {"/a/": {"post": {"requestBody": {"$ref": "#/components/schemas/AskRequest"},
                                        "responses": {"200": {"$ref": "#/components/schemas/Answer"}}}}},
             "components": {"schemas": {"AskRequest": {}, "Answer": {"$ref": "#/components/schemas/SiteRequest"},
                                        "SiteRequest": {"type": "string"}}}}

    assert answered_components(shape) == {"Answer", "SiteRequest"}


def test_every_value_an_answer_carries_has_a_type_but_the_ones_named_untyped(schema):
    components = schema["components"]["schemas"]
    loose = {where for name in answered_components(schema) for where in untyped_at(components[name], name)}

    assert sorted(loose) == sorted(ANSWERED_UNTYPED)
