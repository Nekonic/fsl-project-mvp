import pytest
from rest_framework.test import APIClient

from testing import factories
from tests import examples, rounds
from tests.shape import refused
from training.models import Problem, RoundRecord

PROBLEMS = "/api/staff/problems/"
HTTP, SERVER = "/etc/nginx/defence/http.conf", "/etc/nginx/defence/server.conf"
SETUP = "/etc/nginx/modsecurity/crs/crs-setup.conf"
RULE = "alert http any any -> any any (sid:1;)\n"
STEPS = [{"key": "visit", "name": "Visit", "check": "request /"}]


def created(as_staff, document) -> dict:
    answer = as_staff.post(PROBLEMS, document, format="json")
    assert answer.status_code == 201, answer.content
    return answer.json()


def contents(stored: dict) -> dict:
    kept = {key: value for key, value in stored["problem"].items()
            if key not in ("id", "revision", "author", "updated")}
    return {**stored, "problem": kept}


@pytest.mark.parametrize("document", [
    factories.round_problem(),
    factories.round_problem({"wargame": "w2", "published": True}, bot_steps=["1", "3"],
                            time_limit_s=1200, missions=STEPS),
    {**factories.round_problem(missions=[]), "start_posture": None},
    {**factories.round_problem(), "start_posture": {"suricata_rules": RULE, "waf_files": {}}},
])
def test_a_problem_is_read_listed_exported_and_imported_unpublished_as_it_was_saved(as_staff, document):
    other = created(as_staff, factories.round_problem({"title": "Another"}))
    saved = created(as_staff, document)
    one = f"{PROBLEMS}{saved['problem']['id']}/"

    exported = as_staff.get(f"{one}export/").json()
    imported = as_staff.post(f"{PROBLEMS}import/", exported, format="json").json()

    assert (saved["problem"]["revision"], saved["problem"]["author"]) == (1, "operator")
    assert as_staff.get(one).json() == saved
    assert contents(saved) == exported == document
    assert contents(imported) == {**document, "problem": {**document["problem"], "published": False}}
    assert {(row["id"], row["title"], row["published"]) for row in as_staff.get(PROBLEMS).json()} == {
        (stored["problem"]["id"], stored["problem"]["title"], stored["problem"]["published"])
        for stored in (other, saved, imported)}


@pytest.mark.parametrize("edit, path, code, given", [
    (lambda doc: doc["problem"].update(wargame="bank"), "problem.wargame", "unknown_wargame",
     {"choices": ["w1", "w2"]}),
    (lambda doc: doc.pop("round"), "round", "required", {}),
    (lambda doc: doc["round"].update(bot_steps=["9"]), "round.bot_steps[0]", "unknown_step",
     {"choices": ["1", "2", "3"]}),
    (lambda doc: doc["round"].update(posture="nowhere"), "round.posture", "unknown_field",
     {"choices": ["time_limit_s", "bot_steps", "missions"]}),
    (lambda doc: (doc["problem"].update(wargame="w2"),
                  doc["round"].update(missions=[{**STEPS[0], "check": "loot"}])),
     "round.missions[0].check", "loot_not_taken", {}),
    (lambda doc: doc.update(notes={}), "notes", "unknown_field", {"choices": ["problem", "round", "start_posture"]}),
    (lambda doc: doc.update(start_posture=["rules"]), "start_posture", "not_an_object", {}),
    (lambda doc: doc["start_posture"].update(owner="x"), "start_posture.owner", "unknown_field",
     {"choices": ["suricata_rules", "waf_files"]}),
    (lambda doc: doc["start_posture"].update(suricata_rules=f"# starting rules\n{RULE}\nalerts http any (sid:2;)\n"),
     "start_posture.suricata_rules", "ids_rule_form", {"line": 4}),
    (lambda doc: doc["start_posture"].update(waf_files=["not", "a", "map"]), "start_posture.waf_files", "crs_refused",
     {}),
    (lambda doc: doc["start_posture"]["waf_files"].update({HTTP: "deny all;\naccess_log off;\n"}),
     f"start_posture.waf_files.{HTTP}", "crs_refused", {"line": 2}),
    (lambda doc: doc["start_posture"].update(waf_files={SETUP: "SecRuleEngine On\n# setvar:tx.crs_setup_version=4251\n"}),
     f"start_posture.waf_files.{SETUP}", "crs_setup_replaced", {"file": "REQUEST-900-EXCLUSION-RULES-BEFORE-CRS.conf"}),
])
def test_a_broken_document_is_refused_by_path_with_what_it_may_hold_and_nothing_is_saved(
        as_staff, edit, path, code, given):
    examples.judged_by_changes_alone("w2")
    saved = created(as_staff, factories.round_problem())
    broken = factories.round_problem()
    edit(broken)
    one = f"{PROBLEMS}{saved['problem']['id']}/"

    for answer in (as_staff.post(PROBLEMS, broken, format="json"),
                   as_staff.post(f"{PROBLEMS}import/", broken, format="json"),
                   as_staff.put(one, {**broken, "base_revision": 1}, format="json")):
        found = refused(answer, 400, code, path)
        assert given.items() <= {**found, **found.get("params", {})}.items()

    assert as_staff.get(one).json() == saved and Problem.objects.count() == 1


def test_an_empty_draft_is_saved_and_published_only_with_what_a_learner_reads(as_staff):
    empty = {"summary": "", "body": ""}

    answer = as_staff.post(PROBLEMS, factories.round_problem({**empty, "published": True}, bot_steps=[]), format="json")

    assert created(as_staff, factories.round_problem(empty, bot_steps=[]))["problem"]["published"] is False
    assert answer.status_code == 400 and {(error["path"], error["code"]) for error in answer.json()["errors"]} == {
        ("problem.summary", "required"), ("problem.body", "required"), ("round.bot_steps", "required")}


def test_a_save_on_the_current_revision_replaces_that_problem_alone_and_one_on_an_older_revision_is_refused(as_staff):
    kept, edited = created(as_staff, factories.round_problem()), created(as_staff, factories.round_problem())
    one = f"{PROBLEMS}{edited['problem']['id']}/"
    edited["problem"]["title"], edited["start_posture"]["waf_files"] = "Edited", {HTTP: "deny all;\n"}

    saved = as_staff.put(one, {**edited, "base_revision": 1}, format="json").json()
    late = {**factories.round_problem({"title": "Late"}), "base_revision": 1}
    stale = refused(as_staff.put(one, late, format="json"), 409, "stale_revision")

    refused(as_staff.put(one, factories.round_problem(), format="json"), 400, "required", "base_revision")
    assert contents(saved) == contents(edited) and saved["problem"]["revision"] == 2
    assert stale["params"] == {"current_revision": 2}
    assert as_staff.get(one).json() == saved
    assert as_staff.get(f"{PROBLEMS}{kept['problem']['id']}/").json() == kept


@pytest.mark.parametrize("side", ["both", "attack", "defence"])
@pytest.mark.parametrize("posture", [None, "start"])
def test_an_export_that_names_a_side_is_imported_without_the_keys_removed_since(as_staff, side, posture):
    exported = factories.round_problem({"side": side, "kind": "round"}, missions=STEPS, matchups=["def_vs_bot"],
                                       objectives=[], cards=["A1"], probe_cases=[], traffic=None, benign_every_s=30,
                                       posture=posture)
    exported["start_posture"]["name"] = "start"

    imported = as_staff.post(f"{PROBLEMS}import/", exported, format="json")

    assert imported.status_code == 201, imported.content
    assert contents(imported.json()) == factories.round_problem(missions=STEPS)


def test_a_problem_is_deleted_once_its_rounds_have_ended_and_the_round_and_its_record_stay(as_staff):
    held, free, tried = (created(as_staff, factories.round_problem())["problem"]["id"] for _ in range(3))
    rounds.opened(Problem.objects.get(pk=held))
    over = rounds.opened(Problem.objects.get(pk=tried), phase="ended")
    kept = RoundRecord.objects.create(round_number=over.pk, wargame_id="w1", problem_id=tried)

    refused(as_staff.delete(f"{PROBLEMS}{held}/"), 409, "in_use")
    assert [as_staff.delete(f"{PROBLEMS}{one}/").status_code for one in (free, tried)] == [204, 204]

    refused(as_staff.get(f"{PROBLEMS}{free}/"), 404, "unknown_problem")
    assert [row["id"] for row in as_staff.get(PROBLEMS).json()] == [held]
    for left in (over, kept):
        left.refresh_from_db()
        assert left.problem is None
    assert as_staff.get(f"/api/records/{kept.pk}/").json()["problem_title"] is None


def test_a_problem_names_its_author_after_the_account_is_deleted(as_staff, staff, make_user):
    as_staff.force_authenticate(make_user("writer", staff=True))
    written = created(as_staff, factories.round_problem())
    as_staff.force_authenticate(staff)

    assert as_staff.delete("/api/staff/users/writer/").status_code == 204

    assert as_staff.get(f"{PROBLEMS}{written['problem']['id']}/").json()["problem"]["author"] == "writer"


def test_a_learner_reads_the_published_problems_alone_and_staff_play_an_unpublished_one_first(as_staff, reader):
    engine_on = {"suricata_rules": "", "waf_files": {SERVER: "modsecurity_rules 'SecRuleEngine On';\n"}}
    hidden, first, second = (as_staff.post(PROBLEMS, {**factories.round_problem(problem, bot_steps=steps), **posture},
                                           format="json").json()["problem"]["id"]
                             for problem, steps, posture in (
                                 ({"title": "Hidden"}, ["1"], {}), ({"published": True}, ["2"], {}),
                                 ({"published": True}, ["1", "2", "3"], {"start_posture": engine_on})))
    line = {"wargame": "w1", "title": "Placeholder round", "summary": "Placeholder summary"}
    shown = {"id": first, **line, "bot_steps": ["2"], "time_limit_s": 900, "sets_rule_engine": False}

    assert reader.get("/api/problems/").json() == as_staff.get("/api/problems/").json() == [
        shown, {"id": second, **line, "bot_steps": ["1", "2", "3"], "time_limit_s": 900, "sets_rule_engine": True}]
    assert reader.get(f"/api/problems/{first}/").json() == {**shown, "body": "Placeholder body"}
    refused(reader.get(f"/api/problems/{hidden}/"), 404, "unknown_problem")
    assert as_staff.get(f"/api/problems/{hidden}/").json()["title"] == "Hidden"


def test_a_visitor_reads_only_what_the_main_page_shows_of_the_published_problems_and_their_wargames(as_staff):
    posture = {"start_posture": {"suricata_rules": "", "waf_files": {SERVER: "modsecurity_rules 'SecRuleEngine On';\n"}}}
    _, shown = (created(as_staff, {**factories.round_problem(problem), **posture})["problem"]["id"]
                for problem in ({"title": "Hidden", "wargame": "w2"}, {"published": True}))
    visitor = APIClient()
    about = examples.exported("w1")["wargame"]

    assert visitor.get("/api/problems/").json() == [{"id": shown, "wargame": "w1", "title": "Placeholder round"}]
    assert visitor.get("/api/wargames/").json() == [
        {"id": "w1", "name": about["name"], "lead": about["lead"], "host": "w1.range.fsl.aps.or.kr"}]
    for listed in ("problems", "wargames"):
        refused(visitor.post(f"/api/{listed}/"), 405, "method_not_allowed")
    refused(visitor.get(f"/api/problems/{shown}/"), 401, "not_signed_in")
