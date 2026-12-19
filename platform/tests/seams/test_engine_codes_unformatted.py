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


DETAIL_AT = 2
LINE_MAKERS = {"add", "line"}


def parents_of(tree: ast.Module) -> dict[ast.AST, ast.AST]:
    return {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}


def is_detail_slot(node: ast.AST, parent: ast.AST) -> bool:
    if isinstance(parent, ast.keyword):
        return parent.arg == "detail"
    if isinstance(parent, ast.Call):
        called = parent.func.attr if isinstance(parent.func, ast.Attribute) else getattr(parent.func, "id", "")
        return called in LINE_MAKERS and len(parent.args) > DETAIL_AT and parent.args[DETAIL_AT] is node
    if isinstance(parent, ast.Assign):
        return node is parent.value and all(isinstance(target, ast.Name) and target.id == "detail"
                                            for target in parent.targets)
    return False


def only_reaches_a_detail(node: ast.AST, tree: ast.Module, parents: dict[ast.AST, ast.AST], seen: frozenset = frozenset()) -> bool:
    while node in parents:
        parent = parents[node]
        if is_detail_slot(node, parent):
            return True
        if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if parent.name in seen:
                return False
            calls = [call for call in ast.walk(tree) if isinstance(call, ast.Call)
                     and getattr(call.func, "id", None) == parent.name]
            return bool(calls) and all(only_reaches_a_detail(call, tree, parents, seen | {parent.name}) for call in calls)
        node = parent
    return False


def engine_joined_with_signature(tree: ast.Module) -> list[int]:
    parents = parents_of(tree)
    return [node.lineno for node in ast.walk(tree) if isinstance(node, ast.JoinedStr)
            and any("engine" in names_in(part) for part in node.values if isinstance(part, ast.FormattedValue))
            and any("signature" in names_in(part) for part in node.values if isinstance(part, ast.FormattedValue))
            and not only_reaches_a_detail(node, tree, parents)]


def test_no_platform_code_writes_an_alert_s_engine_code_into_one_line_with_its_signature_outside_an_operator_detail():
    joined = {name: lines for name, tree in platform_modules().items() if (lines := engine_joined_with_signature(tree))}

    assert joined == {}, (
        "user-orders #221: the check sent 'ids 9000201 WordPress …' as one string, so the console printed the API's "
        "lowercase engine code. An alert leaves the platform as engine, rule, signature and count, and the front end "
        "names the engine (CLAUDE.md: the API sends stable English codes and the front end maps them)")


def test_the_scan_finds_the_line_that_once_sent_the_engine_code_as_display_text():
    tree = ast.parse("held = [f\"{engine} {alert['rule']} {alert['signature']}\" for alert in row]")

    assert engine_joined_with_signature(tree) == [1]


def test_the_scan_lets_the_english_operator_line_name_the_engine_when_it_only_becomes_a_check_line_s_detail():
    tree = ast.parse("\n".join([
        "def alerts_said(found):",
        "    return '; '.join(f\"{one['engine']} {one['rule']} {one['signature']}\" for one in found)",
        "def attack(found, lines):",
        "    lines.add('attack_alerted', True, f'expect: {alerts_said(found)}', 'name', 'alerted', {})",
        "def benign(raised, lines):",
        "    detail = f'200; alerts: {alerts_said(raised)}'",
        "    lines.add('benign_answered', True, detail)",
    ]))

    assert engine_joined_with_signature(tree) == []


def test_the_scan_still_refuses_the_operator_formatter_once_its_text_reaches_anything_but_a_detail():
    tree = ast.parse("\n".join([
        "def alerts_said(found):",
        "    return '; '.join(f\"{one['engine']} {one['rule']} {one['signature']}\" for one in found)",
        "def attack(found, lines):",
        "    lines.add('attack_alerted', True, alerts_said(found), 'name', 'alerted', {'alerts': alerts_said(found)})",
    ]))

    assert engine_joined_with_signature(tree) == [2]
