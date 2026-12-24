import ast
import functools
import re
import sys
from fnmatch import fnmatch
from pathlib import Path

import pytest

PLATFORM = Path(__file__).resolve().parents[2]
REPO = PLATFORM.parent
SKIPPED = ("tests", ".venv", "node_modules")
HTTP_LAYER = 10
HTTP = ("*/views*.py", "*/serializers.py", "*/urls.py", "cr/urls.py", "cr/handler.py", "cr/schema.py", "cr/settings.py",
        "cr/wsgi.py", "cr/slow_requests.py", "cr/secure_cookies.py", "cr/passwords.py",
        "*/management/commands/*.py", "*/management/*.py", "manage.py", "terminal_shell.py", "*/apps.py",
        "*/migrations/*.py")
COORDINATORS = ("training/round/lifecycle.py", "training/round/allocation.py",
                "training/round/site.py", "training/round/retention.py", "training/traffic/customers.py",
                "training/content/checks.py", "training/content/trials.py", "training/content/scratch.py",
                "training/round/bot_runs.py", "training/round/records.py", "training/round/debrief.py",
                "training/round/deadlines.py", "training/round/due.py", "training/round/notices.py",
                "training/round/reloads.py", "training/round/watch.py")
LAYERS = (
    (HTTP_LAYER, HTTP),
    (0, ("domain/*",)),
    (1, ("cr/__init__.py", "cr/changes.py", "cr/clock.py", "cr/config.py", "cr/errors.py", "cr/logtime.py",
         "cr/strings.py", "*/__init__.py", "sandbox/*", "telemetry/elastic.py", "training/attack/cases.py",
         "training/attack/tools.py", "scoring/loot.py", "scoring/effect.py", "testing/*")),
    (2, ("users/*",)),
    (3, ("training/background.py", "training/models.py", "training/round/player_tokens.py")),
    (4, ("telemetry/*",)),
    (5, ("scoring/*",)),
    (8, COORDINATORS),
    (6, ("training/round/auth.py", "training/content/catalog.py", "training/content/problems.py",
         "training/content/bot_catalog.py", "training/content/wargames.py")),
    (7, ("training/attack/actions.py", "training/attack/origins.py", "training/attack/missions.py",
         "training/defence/*")),
)
UNITS = ("users", "telemetry", "training", "scoring")
TRAINING_PARTS = ("content", "round", "traffic", "attack", "defence")
SIDES = ("training/attack", "training/defence")
SIDE_SERVICES = {"training/attack/actions.py", "training/defence/rules.py"}
SURFACES = {
    "users": {"users/permissions.py"},
    "telemetry": {"telemetry/events.py", "telemetry/alerts.py", "telemetry/edge_log.py", "telemetry/command_log.py",
                  "telemetry/stream.py"},
    "scoring": {"scoring/baseline.py", "scoring/losses.py", "scoring/score.py", "scoring/__init__.py"},
    "training": {"training/background.py"},
    "training/content": {"training/content/problems.py", "training/content/checks.py", "training/content/bot_catalog.py",
                         "training/content/wargames.py", "training/content/trials.py"},
    "training/round": {"training/round/lifecycle.py", "training/round/allocation.py", "training/round/auth.py"},
    "training/traffic": {"training/traffic/customers.py"},
    "training/attack": {"training/attack/actions.py", "training/attack/origins.py"},
    "training/defence": {"training/defence/rules.py", "training/defence/terminal.py",
                         "training/defence/kibana_gate.py"},
}
SHARED_TO_VIEWS = {"cr/errors.py", "training/round/auth.py", "training/round/views_base.py", "users/permissions.py"}
VIEWS_ALONE = {"training/defence/views_kibana.py": {"cr/strings.py"},
               "training/round/views.py": {"sandbox/service.py"}}
CONTENT_REACHES = {"cr/config.py", "cr/errors.py", "cr/strings.py", "sandbox/crs.py", "training/attack/cases.py",
                   "training/models.py"}
ATTACK_REACHES = {"cr/config.py", "cr/errors.py", "sandbox/edge.py", "sandbox/jump.py", "sandbox/substrate.py",
                  "sandbox/runner.py", "sandbox/attacker.py", "sandbox/customers.py", "sandbox/crs.py",
                  "telemetry/edge_log.py", "telemetry/command_log.py", "telemetry/events.py", "telemetry/models.py",
                  "scoring/losses.py", "training/models.py"}
ATTACK_VIEWS_REACH = ATTACK_REACHES | {"training/round/auth.py", "training/round/views_base.py"}
LOST_KIND, LOST_KIND_DECLARED = "objective.lost", "telemetry/events.py"
PLATFORM_LOADS_ALLOWED = {("bin/platform-rebuild", "platform/sandbox/cloud_config.py")}


@functools.cache
def modules() -> tuple[str, ...]:
    return tuple(sorted(
        str(path.relative_to(PLATFORM)) for path in PLATFORM.rglob("*.py")
        if not set(path.relative_to(PLATFORM).parts) & set(SKIPPED)
    ))


def layer_of(path: str) -> int | None:
    return next((layer for layer, patterns in LAYERS if any(fnmatch(path, pattern) for pattern in patterns)), None)


def part_of(path: str) -> str | None:
    unit, _, rest = path.partition("/")
    if unit == "training" and rest.partition("/")[0] in TRAINING_PARTS and "/" in rest:
        return f"training/{rest.partition('/')[0]}"
    return unit if unit in UNITS else None


@functools.cache
def first_party() -> frozenset[str]:
    return frozenset(path.name.removesuffix(".py") for path in PLATFORM.iterdir()
                     if (path.is_dir() and path.name not in SKIPPED and any(path.rglob("*.py"))) or path.suffix == ".py")


@functools.cache
def resolved(dotted: str) -> str | None:
    parts = dotted.split(".")
    if parts[0] not in first_party():
        return None
    for end in range(len(parts), 0, -1):
        base = PLATFORM.joinpath(*parts[:end])
        for found in (base.with_suffix(".py"), base / "__init__.py"):
            if found.is_file():
                return str(found.relative_to(PLATFORM))
    return None


def imports_in(source: str, path: str) -> list[str]:
    found = []
    for node in ast.walk(ast.parse(source, filename=path)):
        if isinstance(node, ast.Import):
            found += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            package = path.split("/")[:-node.level] if node.level else []
            module = ".".join([*package, *([node.module] if node.module else [])])
            found += [module, *(f"{module}.{alias.name}" for alias in node.names if alias.name != "*")]
    return found


@functools.cache
def targets(path: str) -> frozenset[str]:
    return reached_by((PLATFORM / path).read_text(), path)


def reached_by(source: str, path: str) -> frozenset[str]:
    return frozenset(filter(None, map(resolved, imports_in(source, path))))


def empty_package(path: str) -> bool:
    return path.endswith("/__init__.py") and not (PLATFORM / path).read_text().strip()


def outside_libraries(source: str, path: str) -> list[str]:
    return [dotted for dotted in imports_in(source, path)
            if dotted.split(".")[0] not in sys.stdlib_module_names | first_party()]


def upward(path, reached):
    return [] if layer_of(path) == HTTP_LAYER else [one for one in reached if layer_of(one) > layer_of(path)]


def the_other_side(path, reached):
    return [one for one in reached if {part_of(path), part_of(one)} == set(SIDES)]


def ground_truth_outside_scoring(path, reached):
    return [] if part_of(path) == "scoring" else [
        one for one in reached if part_of(one) == "scoring" and one not in SURFACES["scoring"]]


def both_side_services(path, reached):
    joined = SIDE_SERVICES & set(reached)
    return sorted(joined) if len(joined) > 1 and path not in COORDINATORS else []


def past_a_surface(path, reached):
    mine = part_of(path)
    if mine is None:
        return []
    return [one for one in reached if part_of(one) not in (None, mine) and layer_of(one) != 1
            and one not in SURFACES.get(part_of(one), set()) | SHARED_TO_VIEWS
            and not (mine == "training" and one.startswith("training/"))
            and not (one.endswith("/models.py") and layer_of(one) < layer_of(path))]


def out_of_a_leaf(path, reached):
    held = {"telemetry": {"training/models.py"}, "users": set()}.get(part_of(path))
    if held is None or layer_of(path) == HTTP_LAYER:
        return []
    return [one for one in reached if part_of(one) not in (None, part_of(path)) and one not in held]


def scoring_into_training(path, reached):
    return [one for one in reached if part_of(path) == "scoring" and one.startswith("training/")
            and one != "training/models.py"]


def past_the_owner_row(path, reached):
    part, http = part_of(path), layer_of(path) == HTTP_LAYER
    if part == "training/attack":
        held = ATTACK_VIEWS_REACH if http else ATTACK_REACHES
    elif part == "training/content" and not http and layer_of(path) != 8:
        held = CONTENT_REACHES
    else:
        return []
    return [one for one in reached if not one.startswith(("domain/", f"{part}/")) and one not in held]


def past_a_view_s_part(path, reached):
    if part_of(path) is None or not (fnmatch(path, "*/views*.py") or fnmatch(path, "*/serializers.py")):
        return []
    held = SHARED_TO_VIEWS | {"training/models.py", "telemetry/models.py"} | VIEWS_ALONE.get(path, set())
    return [one for one in reached if part_of(one) != part_of(path) and one not in held]


def a_log_behind_a_mistake(path, reached):
    return [one for one in reached if path == "training/defence/mistakes.py"
            and one in ("telemetry/edge_log.py", "telemetry/elastic.py")]


RULES = (upward, the_other_side, ground_truth_outside_scoring, both_side_services, past_a_surface, out_of_a_leaf,
         scoring_into_training, past_the_owner_row, past_a_view_s_part, a_log_behind_a_mistake)


def broken(source: str, path: str) -> dict[str, list[str]]:
    reached = sorted(one for one in reached_by(source, path) if not empty_package(one))
    return {rule.__name__: strays for rule in RULES if (strays := sorted(rule(path, reached)))}


def test_every_module_under_platform_has_a_layer_and_platform_itself_is_no_package():
    assert [path for path in modules() if layer_of(path) is None] == []
    assert not (PLATFORM / "__init__.py").exists(), "platform is a stdlib name"


def test_no_module_imports_past_its_layer_its_side_or_another_unit_s_surface():
    found = {path: strays for path in modules() if (strays := broken((PLATFORM / path).read_text(), path))}

    assert found == {}


@pytest.mark.parametrize("rule, path, source", [
    (upward, "scoring/score.py", "from training.round import lifecycle"),
    (upward, "sandbox/crs.py", "from training import models"),
    (the_other_side, "training/defence/rules.py", "from training.attack.actions import run"),
    (ground_truth_outside_scoring, "training/round/lifecycle.py", "from scoring import loot"),
    (ground_truth_outside_scoring, "sandbox/crs.py", "import scoring.models"),
    (both_side_services, "training/round/views.py",
     "from ..attack import actions\nfrom ..defence import rules"),
    (past_a_surface, "training/content/problems.py", "from users import blocks"),
    (out_of_a_leaf, "telemetry/alerts.py", "from users.permissions import IsStaff"),
    (scoring_into_training, "scoring/views.py", "from training.round import allocation"),
    (past_the_owner_row, "training/attack/actions.py", "from sandbox import suricata"),
    (past_the_owner_row, "training/content/problems.py", "from sandbox import openstack"),
    (past_a_view_s_part, "training/defence/views.py", "from sandbox import crs"),
    (a_log_behind_a_mistake, "training/defence/mistakes.py", "from telemetry import edge_log"),
])
def test_an_import_that_breaks_a_rule_is_named_by_it(rule, path, source):
    assert rule.__name__ in broken(source, path)


def test_the_domain_and_the_seams_import_no_framework():
    libraries = {0: set(), 1: {"requests", "yaml"}}
    django = {("cr/config.py", "django.conf"), ("cr/config.py", "django.conf.settings")}
    strays = {(path, dotted) for path in modules() if layer_of(path) in libraries
              for dotted in outside_libraries((PLATFORM / path).read_text(), path)
              if dotted.split(".")[0] not in libraries[layer_of(path)]}

    assert strays == django, "cr/config.py alone reads Django's settings"


def test_no_module_under_platform_imports_itself_through_others():
    def downstream(start):
        seen, waiting = set(), [start]
        while waiting:
            for target in targets(waiting.pop()) - seen:
                seen.add(target)
                waiting.append(target)
        return seen

    assert [path for path in modules() if path in downstream(path)] == []


def test_only_scoring_names_the_objective_lost_kind():
    naming = {path for path in modules() for node in ast.walk(ast.parse((PLATFORM / path).read_text()))
              if isinstance(node, ast.Constant) and node.value == LOST_KIND}

    assert LOST_KIND_DECLARED in naming
    assert [path for path in naming if part_of(path) != "scoring" and path != LOST_KIND_DECLARED] == []


def test_a_model_and_a_migration_point_only_to_a_lower_unit(settings):
    from django.apps import apps
    from django.db.migrations.loader import MigrationLoader

    settings.MIGRATION_MODULES = {}
    order = ["auth", "users", "training", "telemetry", "scoring"]
    pointed = {(model._meta.label, model._meta.app_label, field.related_model._meta.app_label)
               for model in apps.get_models() for field in model._meta.get_fields()
               if field.is_relation and field.related_model and not field.auto_created}
    pointed |= {(f"{app}.{name}", app, "auth" if held == "__setting__" else held)
                for (app, name), migration in MigrationLoader(None, ignore_no_migrations=True).disk_migrations.items()
                for held, _ in migration.dependencies}
    ours = {(name, app, held) for name, app, held in pointed if app in UNITS and held != app}

    assert {("scoring.ObjectiveLoss", "scoring", "training"), ("users.0003_vpn_profile", "users", "auth")} <= ours
    assert sorted(name for name, app, held in ours if held in order and order.index(held) > order.index(app)) == []


def client_scripts() -> list[str]:
    def python(path):
        return path.suffix == ".py" or (path.is_file() and not path.suffix
                                        and re.match(rb"#!.*python", path.read_bytes().split(b"\n", 1)[0]))

    return [str(path.relative_to(REPO)) for tree in ("bots", "test", "bin") for path in sorted((REPO / tree).rglob("*"))
            if "__pycache__" not in path.parts and python(path)]


def platform_reached(source: str, path: str) -> list[str]:
    beside = {entry.stem for entry in (REPO / path).parent.iterdir()} | {"bots"} | sys.stdlib_module_names
    calls = [ast.unparse(node) for node in ast.walk(ast.parse(source, filename=path)) if isinstance(node, ast.Call)]
    loading = any(loader in call for call in calls for loader in ("spec_from_file_location", "SourceFileLoader"))
    return ([dotted for dotted in imports_in(source, path) if dotted.split(".")[0] in first_party() - beside]
            + [call for call in calls if call.startswith("sys.path.") and "platform" in call]
            + (re.findall(r"""["'](platform/[\w/.-]+\.py)["']""", source) if loading else []))


def test_the_clients_never_import_the_platform_but_for_the_one_file_bin_loads_by_path():
    reached = {(path, named) for path in client_scripts()
               for named in platform_reached((REPO / path).read_text(), path)}
    front = {str(path.relative_to(REPO)) for path in (REPO / "front/src").rglob("*.ts*")
             if re.search(r"""(?:from|import)\s*\(?\s*["'][^"']*platform/""", path.read_text())}

    assert reached == PLATFORM_LOADS_ALLOWED and front == set()


@pytest.mark.parametrize("source, named", [
    ("from training.round import lifecycle", "training.round.lifecycle"),
    ("import sys\nsys.path.insert(0, str(ROOT / 'platform'))", "sys.path.insert(0, str(ROOT / 'platform'))"),
    ("spec_from_file_location('x', ROOT / 'platform/sandbox/openstack.py')", "platform/sandbox/openstack.py"),
])
def test_a_client_that_reaches_the_platform_is_named(source, named):
    assert named in platform_reached(source, "test/sample.py")
