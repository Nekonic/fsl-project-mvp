import copy

import pytest

from sandbox import openstack
from sandbox import service as sandbox
from testing import factories
from tests import examples
from tests.shape import refused
from tests.training.content.conftest import REPO, example
from training.content import problems
from training.content import wargames as stored
from django.utils import timezone

from training.models import Wargame, WargameVersion

SHOP = {"name": "Shop", "lead": "Flask", "about": "A shop the club runs."}


@pytest.fixture
def reader(learner):
    from rest_framework.test import APIClient

    made = APIClient(REMOTE_ADDR="203.0.113.8")
    made.force_authenticate(learner)
    return made


def shop(**changes) -> dict:
    document = copy.deepcopy(example("w2")["document"])
    document.update(changes)
    return {"wargame": dict(SHOP), "document": document}


def created(as_staff, doc=None) -> dict:
    answer = as_staff.post("/api/staff/wargames/", doc or shop(), format="json")
    assert answer.status_code == 201, answer.content
    return answer.json()


def test_a_new_wargame_takes_the_next_number_and_starts_unchecked(source, as_staff):
    made = created(as_staff)

    assert (made["id"], made["name"], made["lead"], made["revision"]) == ("w3", "Shop", "Flask", 1)
    assert {key: value for key, value in made["version"].items() if key != "saved"} == {
        "number": 1, "author": "operator", "check_state": "unchecked", "check_result": None}
    assert made["passed_version"] is None and made["document"] == shop()["document"]
    assert made["site"] == "w3.range.fsl.aps.or.kr"


def test_the_staff_list_names_the_site_each_wargame_answers_on(source, as_staff):
    assert [(one["id"], one["site"]) for one in as_staff.get("/api/staff/wargames/").json()] == [
        ("w1", "w1.range.fsl.aps.or.kr"), ("w2", "w2.range.fsl.aps.or.kr")]


def test_the_staff_list_gives_the_ids_rules_a_round_starts_with_the_passed_version_s_until_a_later_one_passes(
        source, as_staff):
    def listed():
        return {one["id"]: one["ids_rules"] for one in as_staff.get("/api/staff/wargames/").json()}

    first, second = (f'alert http any any -> any any (msg:"{name}"; sid:{sid}; rev:1;)\n'
                     for name, sid in (("first", 9100001), ("second", 9100002)))
    made = created(as_staff, shop(ids_rules=first))
    assert listed()["w3"] == first

    WargameVersion.objects.filter(wargame_id="w3").update(check_state="passed")
    edited = {**shop(ids_rules=second), "base_revision": made["revision"]}
    assert as_staff.put("/api/staff/wargames/w3/", edited, format="json").json()["version"]["number"] == 2
    assert listed()["w3"] == first

    WargameVersion.objects.filter(wargame_id="w3", number=2).update(check_state="passed")
    assert listed()["w3"] == second


def test_a_wargame_no_version_of_which_passed_is_neither_listed_for_learners_nor_offered_to_a_published_problem(
        source, as_staff, reader):
    created(as_staff)

    assert [one["id"] for one in reader.get("/api/wargames/").json()] == ["w1", "w2"]
    found = refused(as_staff.post("/api/staff/problems/", factories.round_problem({"wargame": "w3", "published": True}),
                                  format="json"), 400, "wargame_not_checked", "problem.wargame")
    assert found["params"]["choices"] == ["w1", "w2"]


def drafted_problem(as_staff) -> dict:
    created(as_staff)
    answer = as_staff.post("/api/staff/problems/", factories.round_problem({"wargame": "w3"}), format="json")
    assert answer.status_code == 201, answer.content
    return answer.json()


def test_a_draft_on_a_wargame_no_version_of_which_passed_is_saved_read_back_exported_and_imported(source, as_staff):
    draft = drafted_problem(as_staff)
    problem = f"/api/staff/problems/{draft['problem']['id']}/"

    exported = as_staff.get(f"{problem}export/").json()
    imported = as_staff.post("/api/staff/problems/import/", exported, format="json")
    retitled = as_staff.put(problem, {**factories.round_problem({"wargame": "w3", "title": "Second title"}),
                                      "base_revision": 1}, format="json")

    assert exported == factories.round_problem({"wargame": "w3"})
    assert imported.status_code == 201 and imported.json()["problem"]["wargame"] == "w3"
    assert retitled.status_code == 200 and as_staff.get(problem).json() == retitled.json()
    assert [(one["wargame"], one["title"]) for one in as_staff.get("/api/staff/problems/").json()] == [
        ("w3", "Second title"), ("w3", "Placeholder round")]


def test_a_draft_is_published_only_once_a_version_of_its_wargame_passed(source, as_staff):
    draft = drafted_problem(as_staff)
    problem = f"/api/staff/problems/{draft['problem']['id']}/"
    published = {**factories.round_problem({"wargame": "w3", "published": True}), "base_revision": 1}

    refused(as_staff.put(problem, published, format="json"), 400, "wargame_not_checked", "problem.wargame")
    assert as_staff.get(problem).json() == draft

    WargameVersion.objects.filter(wargame_id="w3").update(check_state="passed")
    assert as_staff.put(problem, published, format="json").json()["problem"]["published"] is True


def test_a_draft_on_an_unchecked_wargame_shows_no_learner_anything_and_opens_no_range_or_round(
        source, as_staff, reader):
    from training.models import Allocation

    number = drafted_problem(as_staff)["problem"]["id"]
    tried = Allocation.objects.create(wargame_id="w3", purpose="try", slot=1, expires_at=timezone.now(),
                                      checked_version=1)

    assert reader.get("/api/problems/").json() == [] and reader.get("/api/staff/problems/").status_code == 403
    refused(reader.get(f"/api/problems/{number}/"), 404, "unknown_problem")
    assert as_staff.get(f"/api/problems/{number}/").json()["matchups"] == ["def_vs_bot"]
    refused(as_staff.post("/api/allocations/", {"wargame": "w3"}, format="json"), 400, "wargame_not_checked", "wargame")
    refused(as_staff.post(f"/api/allocations/{tried.pk}/rounds/", {
        "problem": number, "matchup": "def_vs_bot", "players": {}}, format="json"), 400, "wargame_not_checked", "wargame")
    assert [(one["id"], one["passed_version"]) for one in as_staff.get("/api/staff/wargames/").json()] == [
        ("w1", 1), ("w2", 1), ("w3", None)]


def test_a_draft_keeps_its_unchecked_wargame_from_being_deleted(source, as_staff):
    number = drafted_problem(as_staff)["problem"]["id"]

    refused(as_staff.delete("/api/staff/wargames/w3/"), 409, "in_use")
    assert as_staff.delete(f"/api/staff/problems/{number}/").status_code == 204
    assert as_staff.delete("/api/staff/wargames/w3/").status_code == 204
    refused(as_staff.post("/api/staff/problems/", factories.round_problem({"wargame": "w3"}), format="json"), 400,
            "unknown_wargame", "problem.wargame")


def test_a_document_the_checks_refuse_is_not_stored(source, as_staff):
    answer = as_staff.post("/api/staff/wargames/", shop(port=22), format="json")

    refused(answer, 400, "invalid_choice", "document.port")
    refused(as_staff.post("/api/staff/wargames/", {"wargame": {"name": " "}, "document": shop()["document"]},
                          format="json"), 400, "required", "wargame.name")
    assert not Wargame.objects.filter(pk="w3").exists()


def test_a_refused_starting_ids_rule_names_its_line_where_the_error_shape_carries_it(source, as_staff):
    answer = as_staff.post("/api/staff/wargames/", shop(ids_rules="# kept\nalret tcp any any -> any any (sid:1;)\n"),
                           format="json")

    found = refused(answer, 400, "ids_rule_form", "document.ids_rules")
    assert found["line"] == 2 and "line" not in found.get("params", {})


def test_a_staff_member_reads_one_wargame_with_its_latest_document(source, as_staff):
    found = as_staff.get("/api/staff/wargames/w1/").json()

    assert found["document"] == example("w1")["document"] and found["version"]["check_state"] == "passed"
    refused(as_staff.get("/api/staff/wargames/w9/"), 404, "not_found", "wargame")


def test_saving_a_wargame_tells_its_open_try_range(source, as_staff, monkeypatch):
    told = []
    monkeypatch.setattr("training.content.trials.version_saved", told.append)
    created(as_staff)

    as_staff.put("/api/staff/wargames/w3/", {**shop(port=443), "base_revision": 1}, format="json")

    assert told == ["w3"]


def test_saving_a_changed_document_adds_a_version_and_an_unchanged_one_keeps_it(source, as_staff):
    made = created(as_staff)

    renamed = as_staff.put("/api/staff/wargames/w3/", {**shop(), "wargame": {**SHOP, "name": "Shop 2"},
                                                        "base_revision": 1}, format="json").json()
    moved = as_staff.put("/api/staff/wargames/w3/", {**shop(port=443), "base_revision": 2}, format="json").json()

    assert (renamed["name"], renamed["revision"], renamed["version"]["number"]) == ("Shop 2", 2, 1)
    assert (moved["name"], moved["revision"], moved["version"]["number"]) == ("Shop", 3, 2)
    assert moved["document"]["port"] == 443 and made["document"]["port"] == 80
    assert list(WargameVersion.objects.filter(wargame_id="w3").values_list("number", flat=True)) == [1, 2]


def test_a_save_from_a_stale_revision_is_refused_with_the_current_one(source, as_staff):
    created(as_staff)
    as_staff.put("/api/staff/wargames/w3/", {**shop(port=443), "base_revision": 1}, format="json")

    found = refused(as_staff.put("/api/staff/wargames/w3/", {**shop(port=8080), "base_revision": 1}, format="json"),
                    409, "stale_revision")

    assert found["params"] == {"current_revision": 2}
    refused(as_staff.put("/api/staff/wargames/w3/", shop(), format="json"), 400, "required", "base_revision")


def test_a_wargame_a_problem_names_is_in_use_and_kept(source, as_staff):
    as_staff.post("/api/staff/problems/", factories.round_problem(), format="json")

    refused(as_staff.delete("/api/staff/wargames/w1/"), 409, "in_use")
    assert as_staff.get("/api/staff/wargames/w1/").status_code == 200


def closed_allocation(wargame: str, purpose: str):
    from training.models import Allocation

    return Allocation.objects.create(wargame_id=wargame, purpose=purpose, slot=1, expires_at=timezone.now(),
                                     closed=timezone.now(), checked_version=1 if purpose in ("check", "try") else None)


@pytest.mark.parametrize("purpose", ["check", "try"])
def test_a_deleted_wargame_that_was_never_used_gives_its_number_back(source, as_staff, settings, tmp_path, purpose):
    from training.models import Allocation

    settings.CR_PROBES = tmp_path / "probes"
    created(as_staff)
    closed_allocation("w3", purpose)
    (settings.CR_PROBES / "w3" / "v1").mkdir(parents=True)

    assert as_staff.delete("/api/staff/wargames/w3/").status_code == 204

    refused(as_staff.get("/api/staff/wargames/w3/"), 404, "not_found")
    assert [one["id"] for one in as_staff.get("/api/staff/wargames/", {"include_deleted": "true"}).json()] == [
        "w1", "w2"]
    assert not WargameVersion.objects.filter(wargame_id="w3").exists()
    assert not Allocation.objects.filter(wargame_id="w3").exists()
    assert not (settings.CR_PROBES / "w3").exists()
    assert created(as_staff)["id"] == "w3"


def test_a_number_given_back_below_a_kept_one_is_the_next_given(source, as_staff):
    created(as_staff)
    created(as_staff)

    assert as_staff.delete("/api/staff/wargames/w3/").status_code == 204

    assert created(as_staff)["id"] == "w3"
    assert created(as_staff)["id"] == "w5"


@pytest.mark.parametrize("use", ["round_allocation", "round_record"])
def test_a_deleted_wargame_a_round_used_keeps_its_number(source, as_staff, use):
    from training.models import RoundRecord

    created(as_staff)
    if use == "round_allocation":
        closed_allocation("w3", "round")
    else:
        RoundRecord.objects.create(round_number=901, wargame_id="w3", matchup="pvp")

    assert as_staff.delete("/api/staff/wargames/w3/").status_code == 204

    refused(as_staff.get("/api/staff/wargames/w3/"), 404, "not_found")
    assert Wargame.objects.get(pk="w3").deleted is not None
    assert [one["id"] for one in as_staff.get("/api/staff/wargames/").json()] == ["w1", "w2"]
    assert created(as_staff)["id"] == "w4"


def test_a_wargame_whose_check_is_running_is_in_use(source, as_staff):
    from training.models import Allocation

    created(as_staff)
    Allocation.objects.create(wargame_id="w3", purpose="check", slot=1, expires_at=timezone.now(), checked_version=1)

    refused(as_staff.delete("/api/staff/wargames/w3/"), 409, "in_use")
    assert Wargame.objects.get(pk="w3").deleted is None


def test_a_new_wargame_clears_a_probes_folder_left_under_its_number(source, as_staff, settings, tmp_path):
    settings.CR_PROBES = tmp_path / "probes"
    (settings.CR_PROBES / "w3" / "v2").mkdir(parents=True)
    (settings.CR_PROBES / "w1" / "v1").mkdir(parents=True)

    assert created(as_staff)["id"] == "w3"

    assert not (settings.CR_PROBES / "w3").exists()
    assert (settings.CR_PROBES / "w1" / "v1").is_dir()


def test_a_wargame_whose_range_is_open_is_in_use(source, as_staff, monkeypatch):
    from training.models import Allocation
    from django.utils import timezone

    Allocation.objects.create(wargame_id="w2", purpose="round", slot=1, expires_at=timezone.now())

    refused(as_staff.delete("/api/staff/wargames/w2/"), 409, "in_use")


def test_the_export_of_an_example_is_its_document_in_the_repo(source, as_staff):
    assert as_staff.get("/api/staff/wargames/w1/export/").json() == example("w1")
    assert as_staff.get("/api/staff/wargames/w2/export/").json() == example("w2")


def test_an_import_takes_a_new_number_and_stays_unchecked_until_its_check_passes(source, as_staff, reader):
    answer = as_staff.post("/api/staff/wargames/import/", shop(), format="json")

    assert answer.status_code == 201, answer.content
    assert (answer.json()["id"], answer.json()["passed_version"]) == ("w3", None)
    assert answer.json()["version"]["check_state"] == "unchecked" and answer.json()["version"]["check_result"] is None
    assert [one["id"] for one in reader.get("/api/wargames/").json()] == ["w1", "w2"]


def test_a_request_name_with_a_dot_is_refused_at_import_and_at_save(source, as_staff):
    dotted = shop()
    dotted["document"]["attack_requests"][0]["name"] = "login.sqli"

    refused(as_staff.post("/api/staff/wargames/import/", dotted, format="json"), 400, "not_a_key",
            "document.attack_requests[0].name")
    refused(as_staff.post("/api/staff/wargames/", dotted, format="json"), 400, "not_a_key",
            "document.attack_requests[0].name")
    assert not Wargame.objects.filter(pk="w3").exists()


def test_a_press_on_a_wargame_no_version_of_which_passed_answers_that_it_is_not_checked(source, as_staff, reader):
    made = created(as_staff)

    refused(reader.post("/api/allocations/", {"wargame": made["id"]}, format="json"), 400, "wargame_not_checked",
            "wargame")
    refused(reader.post("/api/allocations/", {"wargame": "w9"}, format="json"), 400, "unknown_wargame", "wargame")


@pytest.mark.no_example_wargames
def test_an_import_into_a_wargame_kept_from_before_versions_gives_it_its_first_version(source, as_staff):
    Wargame.objects.create(pk="w1")
    Wargame.objects.create(pk="w2")

    answer = as_staff.post("/api/staff/wargames/import/?into=w2", examples.exported("w2"), format="json")

    assert answer.status_code == 201, answer.content
    assert (answer.json()["id"], answer.json()["name"], answer.json()["version"]["number"]) == (
        "w2", example("w2")["wargame"]["name"], 1)
    assert answer.json()["passed_version"] is None
    refused(as_staff.post("/api/staff/wargames/import/?into=w2", examples.exported("w2"), format="json"),
            409, "conflict", "into")
    refused(as_staff.post("/api/staff/wargames/import/?into=w7", examples.exported("w2"), format="json"),
            404, "not_found", "into")


def test_a_learner_reads_each_wargame_s_name_lead_site_and_whether_customers_use_it(source, as_learner):
    listed = as_learner.get("/api/wargames/").json()

    assert listed == [{"id": wargame, **example(wargame)["wargame"], "host": f"{wargame}.range.fsl.aps.or.kr",
                       "customers": True} for wargame in ("w1", "w2")]


def test_a_learner_is_refused_every_staff_wargame_call(source, as_learner):
    refused(as_learner.post("/api/staff/wargames/", shop(), format="json"), 403, "not_staff")
    refused(as_learner.get("/api/staff/wargames/w1/export/"), 403, "not_staff")
    refused(as_learner.post("/api/staff/wargames/import/", shop(), format="json"), 403, "not_staff")
    refused(as_learner.get("/api/staff/images/"), 403, "not_staff")


def test_staff_list_the_cloud_s_active_images_to_pick_a_target_from(source, as_staff, monkeypatch):
    monkeypatch.setattr(sandbox, "images", lambda: [openstack.Image(id="img-1", name="shop-v1", min_disk=20, size=3)])

    assert as_staff.get("/api/staff/images/").json() == [{"id": "img-1", "name": "shop-v1", "min_disk": 20, "size": 3}]


def test_a_problem_plays_its_wargame_s_latest_passed_version(source, as_staff):
    problem_id = as_staff.post("/api/staff/problems/", factories.round_problem(), format="json").json()["problem"]["id"]
    as_staff.put("/api/staff/wargames/w1/", {**examples.exported("w1"),
                                             "document": {**example("w1")["document"], "port": 8080},
                                             "base_revision": 1}, format="json")

    unchecked = problems.snapshot(problems.problem(problem_id))
    examples.stored_as("w1", port=443)
    passed = problems.snapshot(problems.problem(problem_id))

    assert (unchecked["wargame"]["version"], unchecked["wargame"]["port"]) == (1, 80)
    assert (passed["wargame"]["version"], passed["wargame"]["port"]) == (3, 443)


def test_a_snapshot_carries_the_requests_of_the_version_it_froze(source, as_staff):
    problem_id = as_staff.post("/api/staff/problems/", factories.round_problem(), format="json").json()["problem"]["id"]

    frozen = problems.snapshot(problems.problem(problem_id))
    examples.stored_as("w1", attack_requests=example("w1")["document"]["attack_requests"][:1])

    assert [case["name"] for case in frozen["cases"]] == [case["name"] for case in examples.cases("w1")]
    assert problems.snapshot_cases(frozen) == frozen["cases"]
    assert len(problems.snapshot(problems.problem(problem_id))["cases"]) == 1 + len(
        example("w1")["document"]["benign_requests"])


def test_a_snapshot_from_before_the_versions_reads_its_requests_from_its_wargame(db):
    kept = {"wargame": {"id": "w2", "name": "Corporate site", "hosts": ["w2.range.fsl.aps.or.kr"]}}

    assert [case["name"] for case in problems.snapshot_cases(kept)] == [case["name"] for case in examples.cases("w2")]
    assert next(case["title"] for case in problems.snapshot_cases(kept) if case["name"] == "corp-rogue-admin") == next(
        case["title"] for case in examples.cases("w2") if case["name"] == "corp-rogue-admin")


def test_the_range_is_planned_from_each_passed_version_s_target(db):
    stored.forget()
    examples.stored_as("w2", port=8443)

    assert {wargame: (document["image"], document.get("port")) for wargame, document in stored.targets().items()} == {
        "w1": (example("w1")["document"]["image"], 80), "w2": (example("w2")["document"]["image"], 8443)}


def test_every_example_document_is_named_by_its_folder(db):
    assert sorted(path.parent.name for path in (REPO / "wargames").glob("*/wargame.json")) == ["w1", "w2"]


@pytest.mark.no_example_wargames
def test_an_import_into_a_kept_wargame_moves_its_revision_so_a_save_read_before_it_is_refused(source, as_staff):
    Wargame.objects.create(pk="w1")
    read_before = as_staff.get("/api/staff/wargames/w1/").json()["revision"]

    as_staff.post("/api/staff/wargames/import/?into=w1", examples.exported("w1"), format="json")

    refused(as_staff.put("/api/staff/wargames/w1/", {**shop(), "base_revision": read_before}, format="json"),
            409, "stale_revision")
    assert as_staff.get("/api/staff/wargames/w1/").json()["name"] == example("w1")["wargame"]["name"]


def test_the_staff_list_names_deleted_wargames_only_when_asked(source, as_staff):
    created(as_staff)
    closed_allocation("w3", "round")
    as_staff.delete("/api/staff/wargames/w3/")

    plain = as_staff.get("/api/staff/wargames/").json()
    every = as_staff.get("/api/staff/wargames/", {"include_deleted": "true"}).json()

    assert [(one["id"], one["deleted"] is not None) for one in plain] == [("w1", False), ("w2", False)]
    assert [(one["id"], one["deleted"] is not None) for one in every] == [("w1", False), ("w2", False), ("w3", True)]


def test_a_wargame_is_deleted_only_while_its_row_is_locked_against_a_range_opening(source, as_staff, monkeypatch):
    from django.db import connection

    seen = []
    checked = stored.in_use
    monkeypatch.setattr(stored, "in_use", lambda found: seen.append(len(connection.atomic_blocks)) or checked(found))
    created(as_staff)
    outside = len(connection.atomic_blocks)

    assert as_staff.delete("/api/staff/wargames/w3/").status_code == 204
    assert seen == [outside + 1]


def test_a_problem_saved_after_its_wargame_was_deleted_is_refused(source, as_staff, monkeypatch):
    monkeypatch.setattr(problems, "validated", lambda doc: None)
    Wargame.objects.filter(pk="w2").update(deleted=timezone.now())

    answer = as_staff.post("/api/staff/problems/", factories.round_problem({"wargame": "w2"}), format="json")

    refused(answer, 400, "unknown_wargame", "problem.wargame")
    assert not problems.Problem.objects.filter(wargame_id="w2").exists()
