import ast
import functools
import sys
from dataclasses import dataclass
from pathlib import Path


PLATFORM = Path(__file__).resolve().parents[2]
SKIPPED = (".venv", "node_modules", "migrations")


@dataclass(frozen=True)
class Bound:
    defined: frozenset[str]
    imported: dict[str, str]
    loaded: frozenset[str]


def python_files() -> tuple[str, ...]:
    return tuple(sorted(str(path.relative_to(PLATFORM)) for path in PLATFORM.rglob("*.py")
                        if not set(path.relative_to(PLATFORM).parts) & set(SKIPPED)))


def product(path: str) -> bool:
    return not path.startswith("tests/")


@functools.cache
def first_party() -> frozenset[str]:
    return frozenset(path.name.removesuffix(".py") for path in PLATFORM.iterdir()
                     if (path.is_dir() and path.name not in SKIPPED) or path.suffix == ".py")


@functools.cache
def module_file(dotted: str) -> str | None:
    base = PLATFORM.joinpath(*dotted.split("."))
    for found in (base.with_suffix(".py"), base / "__init__.py"):
        if found.is_file():
            return str(found.relative_to(PLATFORM))
    return None


def dotted_from(path: str, level: int, module: str | None) -> str:
    package = path.removesuffix(".py").split("/")[:-1]
    base = package[:len(package) - (level - 1)] if level > 1 else package
    return ".".join([*base, *([module] if module else [])])


def names_in(target: ast.AST) -> set[str]:
    return {node.id for node in ast.walk(target) if isinstance(node, ast.Name)}


def top_level(body: list[ast.stmt]):
    for node in body:
        yield node
        if isinstance(node, (ast.If, ast.Try, ast.With)):
            for part in ("body", "orelse", "finalbody", "handlers"):
                for inner in getattr(node, part, ()) or ():
                    yield from top_level(inner.body if isinstance(inner, ast.ExceptHandler) else [inner])


def imported_by(nodes, path: str) -> dict[str, str]:
    imported: dict[str, str] = {}
    for node in nodes:
        if isinstance(node, ast.Import):
            imported.update({alias.asname or alias.name.split(".")[0]: alias.name if alias.asname
                             else alias.name.split(".")[0] for alias in node.names})
        elif isinstance(node, ast.ImportFrom):
            module = node.module if node.level == 0 else dotted_from(path, node.level, node.module)
            imported.update({alias.asname or alias.name: f"{module}.{alias.name}" for alias in node.names})
    return imported


def bound_in(source: str, path: str) -> Bound:
    tree = ast.parse(source, filename=path)
    defined: set[str] = set()
    for node in top_level(tree.body):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined.add(node.name)
        elif isinstance(node, ast.Assign):
            defined |= set().union(*(names_in(target) for target in node.targets))
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
            defined |= names_in(node.target)
    loaded = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}
    return Bound(frozenset(defined), imported_by(top_level(tree.body), path), frozenset(loaded))


def imported_anywhere(tree: ast.AST, path: str) -> dict[str, str]:
    return imported_by(ast.walk(tree), path)


@functools.cache
def bound(path: str) -> Bound:
    return bound_in((PLATFORM / path).read_text(encoding="utf-8"), path)


def own(dotted: str) -> bool:
    return dotted.split(".")[0] in first_party()


def only_imported(module: str, name: str, bound_of=bound) -> str | None:
    path = module_file(module)
    if path is None:
        return None
    held = bound_of(path)
    source = held.imported.get(name)
    if name in held.defined or source is None or not own(source) or module_file(source):
        return None
    return source


def modules_named(imported: dict[str, str]) -> dict[str, str]:
    return {local: dotted for local, dotted in imported.items() if own(dotted) and module_file(dotted)}


def reexports_reached(source: str, path: str, bound_of=bound) -> list[str]:
    tree = ast.parse(source, filename=path)
    imported = imported_anywhere(tree, path)
    found = []
    for local, dotted in imported.items():
        module, _, name = dotted.rpartition(".")
        if own(dotted) and not module_file(dotted) and (origin := only_imported(module, name, bound_of)):
            found.append(f"{local} from {module}, which imports it from {origin}")
    named = modules_named(imported) if product(path) else {}
    for node in ast.walk(tree):
        if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in named
                and (origin := only_imported(named[node.value.id], node.attr, bound_of))):
            found.append(f"{node.value.id}.{node.attr}, which {named[node.value.id]} imports from {origin}")
    return sorted(set(found))


def test_a_name_is_reached_where_it_is_defined_not_through_a_module_that_imports_it():
    reached = {path: found for path in python_files()
               if (found := reexports_reached((PLATFORM / path).read_text(encoding="utf-8"), path))}

    assert len(python_files()) > 350
    assert reached == {}, f"import each from the module that defines it: {reached}"


def patch_targets(source: str, path: str) -> list[tuple[int, str, str]]:
    tree = ast.parse(source, filename=path)
    named = modules_named(imported_anywhere(tree, path))
    found = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "setattr"
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "monkeypatch" and node.args):
            continue
        if any(keyword.arg == "raising" for keyword in node.keywords):
            continue
        first = node.args[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str) and own(first.value):
            module, _, name = first.value.rpartition(".")
            if module_file(module):
                found.append((node.lineno, module, name))
        elif (isinstance(first, ast.Name) and first.id in named and len(node.args) > 2
              and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str)):
            found.append((node.lineno, named[first.id], node.args[1].value))
    return found


def patch_misses(module: str, name: str, bound_of=bound) -> str | None:
    held = bound_of(module_file(module))
    if name in held.defined:
        return None
    if name in held.imported:
        return None if name in held.loaded else f"{module} imports {name} and never calls it"
    return f"{module} binds no {name}"


def test_every_monkeypatch_replaces_a_name_its_module_defines_or_uses():
    patched = {path: patch_targets((PLATFORM / path).read_text(encoding="utf-8"), path)
               for path in python_files() if not product(path)}
    missed = {path: [f"line {line}: {said}" for line, module, name in found if (said := patch_misses(module, name))]
              for path, found in patched.items()}

    assert sum(map(len, patched.values())) > 120
    assert {path: said for path, said in missed.items() if said} == {}, "patch the module whose code calls the name"


RELAY = "from training.round.lifecycle import end_reads\n"
MOVED = "def end_reads(found):\n    return found\n"


def planted(files: dict[str, str]):
    def bound_of(path: str) -> Bound:
        return bound_in(files[path], path) if path in files else bound(path)
    return bound_of


def test_the_checker_sees_a_name_reached_through_a_module_that_only_imports_it(monkeypatch):
    bound_of = planted({"training/round/lifecycle.py": "from training.round.ending import end_reads\n"})
    on_disk = module_file
    monkeypatch.setattr(sys.modules[__name__], "module_file",
                        lambda dotted: "training/round/ending.py" if dotted == "training.round.ending"
                        else None if dotted.endswith(("end_reads", "settle")) else on_disk(dotted))

    assert reexports_reached(RELAY, "training/round/deadlines.py", bound_of) == [
        "end_reads from training.round.lifecycle, which imports it from training.round.ending.end_reads"]
    assert reexports_reached("from training.round import lifecycle\nlifecycle.end_reads(1)\n",
                             "training/round/deadlines.py", bound_of) == [
        "lifecycle.end_reads, which training.round.lifecycle imports from training.round.ending.end_reads"]
    assert reexports_reached("from training.round.lifecycle import settle\n", "training/round/deadlines.py") == []
    assert reexports_reached("from training.round import lifecycle\nlifecycle.end_reads(1)\n",
                             "tests/training/round/test_sample.py", bound_of) == []
    assert reexports_reached(RELAY, "tests/training/round/test_sample.py", bound_of) == [
        "end_reads from training.round.lifecycle, which imports it from training.round.ending.end_reads"]


def test_the_checker_sees_a_patch_of_a_name_its_module_only_relays():
    relaying = planted({"training/round/lifecycle.py": RELAY})
    defining = planted({"training/round/lifecycle.py": MOVED})
    calling = planted({"training/round/lifecycle.py": RELAY + "def judge(found):\n    return end_reads(found)\n"})
    targets = patch_targets('from training.round import lifecycle\n'
                            'def test_it(monkeypatch):\n'
                            '    monkeypatch.setattr(lifecycle, "end_reads", print)\n'
                            '    monkeypatch.setattr("training.round.lifecycle.end_reads", print)\n'
                            '    monkeypatch.setattr(lifecycle, "made_up", print, raising=False)\n',
                            "tests/training/round/test_sample.py")

    assert targets == [(3, "training.round.lifecycle", "end_reads"), (4, "training.round.lifecycle", "end_reads")]
    assert patch_misses("training.round.lifecycle", "end_reads", relaying) == (
        "training.round.lifecycle imports end_reads and never calls it")
    assert patch_misses("training.round.lifecycle", "end_reads", defining) is None
    assert patch_misses("training.round.lifecycle", "end_reads", calling) is None
    assert patch_misses("training.round.lifecycle", "never_there", defining) == "training.round.lifecycle binds no never_there"
