import pytest
from drf_spectacular.generators import EndpointEnumerator, SchemaGenerator

SIDES = ("attack", "defence")


@pytest.fixture(scope="module")
def operations():
    paths = SchemaGenerator().get_schema(request=None, public=True)["paths"]
    return {(path, method): operation for path, item in paths.items() for method, operation in item.items()}


def test_every_api_route_is_in_the_schema(operations):
    routed = {(path, method.lower()) for path, _, method, _ in EndpointEnumerator().get_api_endpoints()
              if path.startswith("/api/") and path != "/api/schema/" and method not in ("OPTIONS", "HEAD")}

    assert routed and sorted(routed - operations.keys()) == []


def test_an_operation_is_one_side_s_exactly_when_its_path_is_so_a_bot_is_handed_only_its_own(operations):
    def side_in(path):
        rest = path.split("{round_id}", 1)[-1]
        return {side for side in SIDES if f"/{side}/" in rest and "/terminal-auth/" not in rest}

    assert {side for path, _ in operations for side in side_in(path)} == set(SIDES)
    assert [(path, method) for (path, method), operation in operations.items()
            if set(operation["tags"]) & set(SIDES) != side_in(path) or side_in(path) and len(operation["tags"]) > 1] == []
