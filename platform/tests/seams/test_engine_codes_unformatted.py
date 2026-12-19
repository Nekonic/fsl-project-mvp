import ast
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[2]


def platform_modules() -> dict[str, ast.Module]:
    return {str(path.relative_to(PLATFORM)): ast.parse(path.read_text())
            for path in PLATFORM.rglob("*.py")
            if not str(path.relative_to(PLATFORM)).startswith(("tests/", "testing/")) and "__pycache__" not in path.parts}


def names_in(node: ast.AST) -> set[str]:
    found = set()
    for one in ast.walk(node):
        if isinstance(one, ast.Name):
            found.add(one.id)
        elif isinstance(one, ast.Attribute):
            found.add(one.attr)
        elif isinstance(one, ast.Constant) and isinstance(one.value, str):
            found.add(one.value)
    return found


def engine_joined_with_signature(tree: ast.Module) -> list[int]:
    return [node.lineno for node in ast.walk(tree) if isinstance(node, ast.JoinedStr)
            and any("engine" in names_in(part) for part in node.values if isinstance(part, ast.FormattedValue))
            and any("signature" in names_in(part) for part in node.values if isinstance(part, ast.FormattedValue))]


def test_no_platform_code_writes_an_alert_s_engine_code_into_one_line_with_its_signature():
    joined = {name: lines for name, tree in platform_modules().items() if (lines := engine_joined_with_signature(tree))}

    assert joined == {}, (
        "user-orders #221: the check sent 'ids 9000201 WordPress …' as one string, so the console printed the API's "
        "lowercase engine code. An alert leaves the platform as engine, rule, signature and count, and the front end "
        "names the engine (CLAUDE.md: the API sends stable English codes and the front end maps them)")


def test_the_scan_finds_the_line_that_once_sent_the_engine_code_as_display_text():
    tree = ast.parse("held = [f\"{engine} {alert['rule']} {alert['signature']}\" for alert in row]")

    assert engine_joined_with_signature(tree) == [1]
