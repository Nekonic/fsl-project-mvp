import copy
from datetime import timedelta
from importlib import import_module

import pytest
from django.apps import apps
from django.db.models.signals import post_init
from django.utils import timezone

from domain.problems import TITLE_MAX
from domain.wargames import EXPECT_MAX, TOOL_MAX, WARGAME_LEAD_MAX, WARGAME_NAME_MAX
from sandbox import openstack, targets
from sandbox import service as sandbox
from testing import factories
from tests import examples, rounds
from tests.shape import refused
from training.content import catalog, checks, problems
from training.content import wargames as stored
from training.models import Action, Allocation, Problem, RoundRecord, ToolRun, Wargame, WargameVersion
from training.round import deadlines, records

WARGAMES = "/api/staff/wargames/"
SHOP = {"name": "Shop", "lead": "Flask", "about": "A shop the club runs."}


def shop(**changes) -> dict:
    return {"wargame": dict(SHOP), "document": {**copy.deepcopy(examples.exported("w2")["document"]), **changes}}


def created(as_staff, given=None, path=WARGAMES) -> dict:
    answer = as_staff.post(path, given or shop(), format="json")
    assert answer.status_code == 201, answer.content
    return answer.json()


def passed(wargame: str, number: int = 1) -> None:
    WargameVersion.objects.filter(wargame_id=wargame, number=number).update(check_state="passed")


def allocated(wargame: str, purpose: str, closed=None) -> Allocation:
    return Allocation.objects.create(wargame_id=wargame, purpose=purpose, slot=1, closed=closed,
                                     expires_at=timezone.now() + timedelta(hours=1),
                                     checked_version=None if purpose == "round" else 1)


@pytest.fixture
def probes(settings, tmp_path):
    settings.CR_PROBES = tmp_path / "probes"
    for folder in ("w1/v1", "w3/v2"):
        (settings.CR_PROBES / folder).mkdir(parents=True)
    return settings.CR_PROBES


@pytest.mark.parametrize("path", [WARGAMES, f"{WARGAMES}import/"])
def test_a_new_wargame_takes_the_lowest_free_number_with_no_check_and_no_probes_of_its_own_yet(as_staff, probes, path):
    made = created(as_staff, path=path)

    assert made["version"].pop("saved")
    assert made == {"id": "w3", **SHOP, "site": "w3.range.fsl.aps.or.kr", "revision": 1, "passed_version": None,
                    "ready_ranges": 1, "document": shop()["document"],
                    "version": {"number": 1, "author": "operator", "check_state": "unchecked", "check_result": None}}
    assert as_staff.get(f"{WARGAMES}w3/").json()["document"] == shop()["document"]
    assert [folder.name for folder in probes.iterdir()] == ["w1"]


@pytest.mark.parametrize("edit, path, code, line", [
    (lambda doc: doc["wargame"].update(name=" "), "wargame.name", "required", None),
    (lambda doc: doc["document"].update(port=22), "document.port", "invalid_choice", None),
    (lambda doc: doc["document"]["attack_requests"][0].update(name="login.sqli"), "document.attack_requests[0].name",
     "not_a_key", None),
    (lambda doc: doc["document"].update(ids_rules="# kept\nalret tcp any any -> any any (sid:1;)\n"),
     "document.ids_rules", "ids_rule_form", 2),
])
def test_a_broken_wargame_is_refused_by_path_and_line_and_nothing_is_saved(as_staff, edit, path, code, line):
    broken = shop()
    edit(broken)

    for answer in (as_staff.post(WARGAMES, broken, format="json"),
                   as_staff.post(f"{WARGAMES}import/", broken, format="json"),
                   as_staff.put(f"{WARGAMES}w2/", {**broken, "base_revision": 1}, format="json")):
        assert refused(answer, 400, code, path).get("line") == line

    assert as_staff.get(f"{WARGAMES}w2/export/").json() == examples.exported("w2")
    assert list(Wargame.objects.values_list("pk", "revision")) == [("w1", 1), ("w2", 1)]


def test_a_save_adds_a_version_for_a_changed_document_alone_and_one_on_an_older_revision_is_refused(as_staff):
    created(as_staff)
    one = f"{WARGAMES}w3/"

    renamed = as_staff.put(one, {**shop(), "wargame": {**SHOP, "name": "Shop 2"}, "base_revision": 1},
                           format="json").json()
    moved = as_staff.put(one, {**shop(port=443), "base_revision": 2}, format="json").json()
    stale = refused(as_staff.put(one, {**shop(port=8080), "base_revision": 2}, format="json"), 409, "stale_revision")

    refused(as_staff.put(one, shop(), format="json"), 400, "required", "base_revision")
    refused(as_staff.put(f"{WARGAMES}w9/", {**shop(), "base_revision": 1}, format="json"), 404, "not_found", "wargame")
    assert (renamed["name"], renamed["revision"], renamed["version"]["number"]) == ("Shop 2", 2, 1)
    assert (moved["name"], moved["revision"], moved["version"]["number"]) == ("Shop", 3, 2)
    assert stale["params"] == {"current_revision": 3}
    assert as_staff.get(f"{one}export/").json() == shop(port=443)
    assert as_staff.get(f"{WARGAMES}w1/export/").json() == examples.exported("w1")
    assert {line["id"]: line["revision"] for line in as_staff.get(WARGAMES).json()} == {"w1": 1, "w2": 1, "w3": 3}


def test_a_save_tells_the_page_of_the_wargame_s_open_range_that_a_newer_version_waits(as_staff):
    tried, other = allocated("w1", "try"), allocated("w2", "try")
    seen = [deadlines.allocation_seen(held) for held in (tried, other)]

    as_staff.put(f"{WARGAMES}w1/", {**examples.exported("w1"), "base_revision": 1}, format="json")

    assert [deadlines.allocation_seen(held) == before for held, before in zip((tried, other), seen)] == [False, True]


@pytest.mark.no_example_wargames
def test_an_import_into_a_wargame_that_holds_no_version_gives_it_its_first(as_staff):
    for wargame in ("w1", "w2"):
        Wargame.objects.create(pk=wargame)
    before = as_staff.get(f"{WARGAMES}w2/").json()

    made = created(as_staff, examples.exported("w2"), f"{WARGAMES}import/?into=w2")

    assert before["version"] is None
    assert (made["id"], made["name"], made["revision"], made["version"]["number"], made["passed_version"]) == (
        "w2", examples.exported("w2")["wargame"]["name"], before["revision"] + 1, 1, None)
    assert as_staff.get(f"{WARGAMES}w1/").json()["version"] is None
    for into, status, code in (("w2", 409, "conflict"), ("w7", 404, "not_found")):
        refused(as_staff.post(f"{WARGAMES}import/?into={into}", examples.exported("w2"), format="json"), status, code, "into")


def test_a_wargame_is_drafted_on_by_staff_and_reaches_learners_once_a_version_of_it_passed(as_staff, reader):
    apps.get_app_config("training").ready()
    rules = 'alert http any any -> any any (msg:"shop"; sid:9100001; rev:1;)\n'
    created(as_staff, shop(ids_rules=rules))
    Wargame.objects.create(pk="w10", name="Tenth", ready_ranges=0)
    stored.versioned(Wargame.objects.get(pk="w10"), shop()["document"], None, "passed")
    shown = [{"id": wargame, **examples.exported(wargame)["wargame"], "host": f"{wargame}.range.fsl.aps.or.kr", "customers": True}
             for wargame in ("w1", "w2")]
    draft = as_staff.post("/api/staff/problems/", factories.round_problem({"wargame": "w3"}), format="json").json()
    one = f"/api/staff/problems/{draft['problem']['id']}/"
    published = {**factories.round_problem({"wargame": "w3", "published": True}), "base_revision": 1}

    before = as_staff.get("/api/wargames/").json()
    found = refused(as_staff.put(one, published, format="json"), 400, "wargame_not_checked", "problem.wargame")
    refused(reader.post("/api/allocations/", {"wargame": "w3"}, format="json"), 400, "wargame_not_checked", "wargame")
    refused(reader.post("/api/allocations/", {"wargame": "w9"}, format="json"), 400, "unknown_wargame", "wargame")

    assert before[:2] == shown and [line["id"] for line in before] == ["w1", "w2", "w10"]
    assert set(found["params"]["choices"]) == {"w1", "w2", "w10"}
    assert as_staff.get(one).json() == draft
    assert as_staff.get(WARGAMES).json()[2]["ids_rules"] == rules
    assert sandbox.shares() == {"w1": 1, "w2": 1}

    passed("w3")
    assert sandbox.shares() == {"w1": 1, "w2": 1, "w3": 1}
    assert as_staff.put(one, published, format="json").json()["problem"]["published"] is True
    assert [line["id"] for line in as_staff.get("/api/wargames/").json()] == ["w1", "w2", "w3", "w10"]


def test_a_wargame_is_listed_to_learners_while_a_problem_of_it_is_published_and_to_staff_always(as_staff, reader):
    def listed(client):
        return [line["id"] for line in client.get("/api/wargames/").json()]

    made = as_staff.post("/api/staff/problems/", factories.round_problem({"wargame": "w2", "published": True}),
                         format="json").json()["problem"]
    rounds.problem("w1")
    seen = [(listed(reader), listed(as_staff))]

    as_staff.put(f"/api/staff/problems/{made['id']}/",
                 {**factories.round_problem({"wargame": "w2", "published": False}), "base_revision": made["revision"]},
                 format="json")

    assert [*seen, (listed(reader), listed(as_staff))] == [(["w2"], ["w1", "w2"]), ([], ["w1", "w2"])]


def test_ranges_and_rounds_are_built_from_the_newest_version_that_passed(as_staff):
    apps.get_app_config("training").ready()
    problem = Problem.objects.get(pk=rounds.problem("w1").pk)
    first, second, third = (f'alert http any any -> any any (msg:"{name}"; sid:{sid}; rev:1;)\n'
                            for name, sid in (("first", 9100001), ("second", 9100002), ("third", 9100003)))
    examples.stored_as("w1", port=443, ids_rules=first)
    examples.stored_as("w2", port=8443)

    def played():
        listed = as_staff.get(WARGAMES).json()[0]
        frozen = problems.snapshot(problem)["wargame"]
        return (listed["passed_version"], listed["ids_rules"], frozen["version"], frozen["port"],
                targets.declared()["w1"].port, targets.declared()["w1"].ids_rules)

    as_staff.put(f"{WARGAMES}w1/", {**examples.exported("w1"), "document": {**examples.exported("w1")["document"], "ids_rules": second},
                                    "base_revision": 1}, format="json")
    assert as_staff.get(f"{WARGAMES}w1/").json()["version"]["number"] == 3
    assert played() == (2, first, 2, 443, 443, first)

    examples.stored_as("w1", port=8080, ids_rules=third)
    assert played() == (4, third, 4, 8080, 8080, third)
    assert (targets.declared()["w2"].port, sandbox.shares()) == (8443, {"w1": 1, "w2": 1})
    assert stored.read("w1") is stored.read("w1"), "a document is checked in 16 ms and read at every state request"


def test_the_wargames_list_loads_the_newest_passed_version_of_each_alone(reader):
    document = examples.exported("w1")["document"]
    for number, state in ((7, "passed"), (8, "passed"), (9, "failed")):
        WargameVersion.objects.create(wargame_id="w1", number=number, document=document, check_state=state)
    loaded = []

    def seen(instance, **_):
        loaded.append((instance.wargame_id, instance.number))

    post_init.connect(seen, sender=WargameVersion)
    try:
        assert reader.get("/api/wargames/").status_code == 200
    finally:
        post_init.disconnect(seen, sender=WargameVersion)

    assert sorted(loaded) == [("w1", 8), ("w2", 1)]


def test_a_range_for_a_check_is_built_from_the_version_under_check(as_staff):
    created(as_staff, shop(port=8443))
    held = allocated("w3", "check")

    found = stored.targets()

    assert (found[held.range_wargame]["port"], found["w1"]["port"]) == (8443, 80)
    assert held.range_wargame not in ("w1", "w2", "w3") and "w3" not in found


@pytest.mark.parametrize("hold", [
    lambda: rounds.opened(rounds.problem("w3")),
    lambda: allocated("w3", "round"),
    lambda: allocated("w3", "check"),
], ids=["a running round", "an open range", "a running check"])
def test_a_wargame_in_use_is_not_deleted(as_staff, hold):
    created(as_staff)
    passed("w3")
    hold()

    kept = list(Problem.objects.values_list("pk", flat=True))

    refused(as_staff.delete(f"{WARGAMES}w3/"), 409, "in_use")

    assert as_staff.get(f"{WARGAMES}w3/").status_code == 200
    assert list(Problem.objects.values_list("pk", flat=True)) == kept


def test_a_deleted_wargame_takes_its_problems_with_it_and_a_past_round_s_record_keeps_the_problem_s_title(
        as_staff, reader, learner):
    created(as_staff)
    passed("w3")
    other, played = rounds.problem("w1"), rounds.opened(rounds.problem("w3"), phase="ended", ended=timezone.now())
    rounds.playing(played, "defence", learner)
    Allocation.objects.filter(pk=played.allocation_id).update(closed=timezone.now())
    records.keep(played)
    title = Problem.objects.get(pk=played.problem_id).title

    assert as_staff.delete(f"{WARGAMES}w3/").status_code == 204

    [line] = reader.get("/api/records/").json()
    assert (line["wargame"], line["problem"], line["problem_title"]) == ("w3", None, title)
    assert list(Problem.objects.values_list("pk", flat=True)) == [other.pk]


@pytest.mark.django_db
def test_records_kept_before_titles_were_take_theirs_from_the_problem_or_from_the_round():
    held, gone, untitled = (rounds.opened(rounds.problem("w1"), phase="ended") for _ in range(3))
    for number, problem_id in ((held.pk, held.problem_id), (gone.pk, None), (untitled.pk + 1, None)):
        RoundRecord.objects.create(round_number=number, wargame_id="w1", problem_id=problem_id, matchup="def_vs_bot")

    import_module("training.migrations.0044_a_record_keeps_its_problem_s_title").titles_from_the_problems_and_the_kept_rounds(
        apps, None)

    title = held.snapshot["problem"]["title"]
    assert list(RoundRecord.objects.order_by("round_number").values_list("kept_title", flat=True)) == [title, title, ""]


@pytest.mark.django_db
def test_every_stored_version_loses_its_mission_steps_alone_and_is_played_and_saved_as_before():
    document = examples.document("w1")
    steps = [{"key": "visit", "name": "Visit", "check": "request /"}]
    versions = WargameVersion.objects.filter(wargame="w1")
    versions.update(document={**document, "missions": steps})
    newest = examples.stored_as("w1", port=8443)
    untouched = WargameVersion.objects.get(wargame="w2")
    before = list(versions.order_by("number").values_list("number", "saved", "check_state"))
    with pytest.raises(catalog.CatalogBroken, match="missions unknown_field"):
        stored.read("w1")

    import_module("training.migrations.0046_mission_steps_removed").drop_missions_from_documents(apps, None)
    stored.forget()

    assert list(versions.order_by("number").values_list("document", flat=True)) == [document, {**document, "port": 8443}]
    assert list(versions.order_by("number").values_list("number", "saved", "check_state")) == before
    assert WargameVersion.objects.get(wargame="w2").document == untouched.document == examples.document("w2")
    assert (stored.read("w1").version, stored.read("w1").port) == (newest.number, 8443)


def test_a_deleted_wargame_no_round_used_goes_with_its_checks_and_gives_its_number_back(as_staff, probes):
    created(as_staff)
    created(as_staff)
    (probes / "w3" / "v1").mkdir(parents=True)
    kept = [allocated("w4", "check"), allocated("w1", "try", timezone.now()), allocated("w1", "round")]
    RoundRecord.objects.create(round_number=901, wargame=rounds.problem("w1").wargame, matchup="pvp")
    for purpose in ("check", "try"):
        allocated("w3", purpose, timezone.now())

    assert as_staff.delete(f"{WARGAMES}w3/").status_code == 204

    refused(as_staff.get(f"{WARGAMES}w3/"), 404, "not_found", "wargame")
    assert [one["id"] for one in as_staff.get(WARGAMES, {"include_deleted": "true"}).json()] == ["w1", "w2", "w4"]
    assert list(Allocation.objects.order_by("pk")) == kept
    assert [folder.name for folder in probes.iterdir()] == ["w1"]
    assert [created(as_staff)["id"], created(as_staff)["id"]] == ["w3", "w5"]


@pytest.mark.parametrize("use", [
    lambda: allocated("w3", "round", timezone.now()),
    lambda: RoundRecord.objects.create(round_number=901, wargame_id="w3", matchup="pvp"),
], ids=["a returned range", "a round record"])
def test_a_deleted_wargame_a_round_used_is_hidden_and_keeps_its_number(as_staff, use):
    created(as_staff)
    passed("w3")
    use()

    assert as_staff.delete(f"{WARGAMES}w3/").status_code == 204

    refused(as_staff.get(f"{WARGAMES}w3/"), 404, "not_found", "wargame")
    refused(as_staff.post("/api/staff/problems/", factories.round_problem({"wargame": "w3"}), format="json"), 400,
            "unknown_wargame", "problem.wargame")
    assert [one["id"] for one in as_staff.get(WARGAMES).json()] == ["w1", "w2"]
    assert [(one["id"], one["deleted"] is not None) for one in
            as_staff.get(WARGAMES, {"include_deleted": "true"}).json()] == [("w1", False), ("w2", False), ("w3", True)]
    assert [one["id"] for one in as_staff.get("/api/wargames/").json()] == ["w1", "w2"]
    assert created(as_staff)["id"] == "w4"


def test_an_objective_whose_judge_file_cannot_be_read_fails_its_line_of_the_check_with_the_reason(as_staff):
    version = WargameVersion.objects.get(wargame_id="w2")
    version.check_result = {"state": "running", "allocation": allocated("w2", "check").pk, "lines": []}
    version.save()

    def unreachable(role):
        raise OSError("no route to the target")

    checks.objectives_lost(stored.read("w2"), unreachable, {}, {}, True,
                           checks.Lines(version.pk, version.check_result["allocation"]))

    lines = as_staff.get(f"{WARGAMES}w2/check/").json()["lines"]
    objectives = examples.document("w2")["objectives"]
    assert [(line["subject"], line["passed"]) for line in lines] == [(one["key"], False) for one in objectives]
    assert {line["subject"] for line in lines if "no route to the target" in line["detail"]} == {
        one["key"] for one in objectives if one["judge"] == "check"}


def test_staff_pick_a_target_from_the_cloud_s_images(as_staff, monkeypatch):
    monkeypatch.setattr(sandbox, "images", lambda: [openstack.Image(id="img-1", name="shop-v1", min_disk=20, size=3)])

    assert as_staff.get("/api/staff/images/").json() == [{"id": "img-1", "name": "shop-v1", "min_disk": 20, "size": 3}]


@pytest.mark.parametrize("model, field, longest", [
    (Wargame, "name", WARGAME_NAME_MAX), (Wargame, "lead", WARGAME_LEAD_MAX), (Problem, "title", TITLE_MAX),
    (Action, "expect", EXPECT_MAX), (ToolRun, "tool", TOOL_MAX)])
def test_a_text_the_checks_accept_fits_its_column(model, field, longest):
    assert longest <= model._meta.get_field(field).max_length
