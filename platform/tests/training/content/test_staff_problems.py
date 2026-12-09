import pytest

from testing import factories
from tests import rounds
from tests.shape import refused
from training.content import catalog, problems
from training.models import Problem


@pytest.fixture
def saved(source, as_staff):
    answer = as_staff.post("/api/staff/problems/", factories.round_problem(), format="json")
    assert answer.status_code == 201, answer.content
    return answer.json()


def without_stamps(document):
    shown = {**document, "problem": dict(document["problem"])}
    for name in ("id", "revision", "author", "updated"):
        shown["problem"].pop(name, None)
    return shown


def test_a_new_problem_is_stored_whole_at_revision_one(saved, as_staff):
    stored = as_staff.get(f"/api/staff/problems/{saved['problem']['id']}/").json()

    assert stored == saved
    assert stored["problem"]["revision"] == 1 and stored["problem"]["author"] == "operator"
    assert stored["start_posture"] == {"name": "placeholder start", "suricata_rules": "",
                                       "waf_files": factories.WAF_FILES}
    assert without_stamps(stored) == factories.ROUND


def test_staff_list_problems_with_their_revision(saved, as_staff):
    listed = as_staff.get("/api/staff/problems/").json()

    assert [(row["id"], row["title"], row["revision"]) for row in listed] == [
        (saved["problem"]["id"], "Placeholder round", 1)]


def broken(edit):
    document = factories.round_problem()
    edit(document)
    return document


@pytest.mark.parametrize("edit, path, code", [
    (lambda doc: doc["problem"].update(wargame="bank"), "problem.wargame", "unknown_wargame"),
    (lambda doc: doc["start_posture"]["waf_files"].update({"/etc/nginx/nginx.conf": ""}),
     "start_posture.waf_files./etc/nginx/nginx.conf", "crs_refused"),
    (lambda doc: doc["start_posture"].update(crs_tuning={"paranoia": 2}), "start_posture.crs_tuning", "unknown_field"),
    (lambda doc: doc.update(notes={}), "notes", "unknown_field"),
    (lambda doc: doc["problem"].update(difficulty=3), "problem.difficulty", "unknown_field"),
    (lambda doc: doc["start_posture"].update(engine="ids"), "start_posture.engine", "unknown_field"),
])
def test_validator_errors_come_back_by_path_and_nothing_is_saved(source, as_staff, edit, path, code):
    refused(as_staff.post("/api/staff/problems/", broken(edit), format="json"), 400, code, path)

    assert Problem.objects.count() == 0


@pytest.mark.parametrize("setup, path, code", [
    ({"posture": "nowhere"}, "round.posture", "unknown_posture"),
    ({"matchups": ["def_vs_bot"]}, "round.matchups", "unknown_field"),
    ({"objectives": ["board-auth-user-admin"]}, "round.objectives", "unknown_field"),
    ({"bot_steps": ["9"]}, "round.bot_steps[0]", "unknown_step"),
    ({"missions": [{"key": "a", "name": "a", "check": "request /"}]}, "round.missions", "missions_need_attack_seat"),
    ({"time_limit": 600}, "round.time_limit", "unknown_field"),
    ({"hp": {"budget": 100}}, "round.hp", "unknown_field"),
])
def test_round_setup_errors_come_back_by_path(source, as_staff, setup, path, code):
    refused(as_staff.post("/api/staff/problems/", factories.round_problem(**setup), format="json"), 400, code, path)


def test_a_round_problem_stores_its_seat_step_posture_and_time_limit(source, as_staff):
    answer = as_staff.post("/api/staff/problems/", factories.round_problem({"side": "both"}, bot_steps=["2"],
                                                                           time_limit_s=1200), format="json")

    assert answer.status_code == 201, answer.content
    assert answer.json()["problem"]["side"] == "both"
    assert answer.json()["round"] == {**factories.ROUND["round"], "bot_steps": ["2"], "time_limit_s": 1200}


def test_a_published_problem_names_exactly_one_bot_step(source, as_staff):
    refused(as_staff.post("/api/staff/problems/", factories.round_problem({"published": True}, bot_steps=["1", "2"]),
                          format="json"), 400, "one_bot_step", "round.bot_steps")


def test_validate_reports_errors_by_path_without_saving(source, as_staff):
    found = as_staff.post("/api/staff/problems/validate/",
                          broken(lambda doc: doc["problem"].update(wargame="bank")), format="json").json()
    clean = as_staff.post("/api/staff/problems/validate/", factories.round_problem(), format="json").json()

    assert found == {"ok": False, "errors": [{"path": "problem.wargame", "code": "unknown_wargame",
                                              "params": {"choices": ["w1", "w2"]}}]}
    assert clean == {"ok": True, "errors": []}
    assert Problem.objects.count() == 0


def test_a_put_on_the_current_revision_replaces_the_document_and_moves_the_revision(saved, as_staff):
    document = factories.round_problem({"title": "Placeholder round, edited"})

    answer = as_staff.put(f"/api/staff/problems/{saved['problem']['id']}/", {**document, "base_revision": 1},
                          format="json")

    assert answer.status_code == 200, answer.content
    assert answer.json()["problem"]["revision"] == 2
    assert answer.json()["problem"]["title"] == "Placeholder round, edited"


def test_a_put_on_a_stale_revision_is_refused_with_the_current_one(saved, as_staff):
    problem_id = saved["problem"]["id"]
    as_staff.put(f"/api/staff/problems/{problem_id}/", {**factories.round_problem(), "base_revision": 1}, format="json")

    found = refused(as_staff.put(f"/api/staff/problems/{problem_id}/",
                                 {**factories.round_problem({"title": "Late edit"}), "base_revision": 1}, format="json"),
                    409, "stale_revision")

    assert found["params"] == {"current_revision": 2}
    assert as_staff.get(f"/api/staff/problems/{problem_id}/").json()["problem"]["title"] == "Placeholder round"


def test_a_stored_document_read_back_is_accepted_as_the_next_put(saved, as_staff):
    problem_id = saved["problem"]["id"]

    answer = as_staff.put(f"/api/staff/problems/{problem_id}/", {**saved, "base_revision": 1}, format="json")

    assert answer.status_code == 200, answer.content
    assert answer.json()["problem"]["revision"] == 2


def test_a_put_without_a_base_revision_is_refused(saved, as_staff):
    refused(as_staff.put(f"/api/staff/problems/{saved['problem']['id']}/", factories.round_problem(), format="json"),
            400, "required", "base_revision")


def test_an_invalid_put_leaves_the_stored_document_and_revision_alone(saved, as_staff):
    problem_id = saved["problem"]["id"]
    document = factories.round_problem(bot_steps=["9"])

    refused(as_staff.put(f"/api/staff/problems/{problem_id}/", {**document, "base_revision": 1}, format="json"),
            400, "unknown_step", "round.bot_steps[0]")

    assert as_staff.get(f"/api/staff/problems/{problem_id}/").json() == saved


def test_export_then_import_carries_the_same_document_into_a_new_problem(saved, as_staff):
    exported = as_staff.get(f"/api/staff/problems/{saved['problem']['id']}/export/").json()

    imported = as_staff.post("/api/staff/problems/import/", exported, format="json")

    assert "id" not in exported["problem"] and "revision" not in exported["problem"]
    assert exported == without_stamps(saved)
    assert imported.status_code == 201
    assert imported.json()["problem"]["id"] != saved["problem"]["id"]
    assert without_stamps(imported.json()) == exported


def test_an_import_of_a_published_problem_lands_unpublished_and_leaves_the_original_alone(source, as_staff):
    document = factories.round_problem()
    document["problem"]["published"] = True
    original = as_staff.post("/api/staff/problems/", document, format="json").json()
    exported = as_staff.get(f"/api/staff/problems/{original['problem']['id']}/export/").json()

    imported = as_staff.post("/api/staff/problems/import/", exported, format="json")

    assert exported["problem"]["published"] is True
    assert imported.status_code == 201 and imported.json()["problem"]["published"] is False, (
        "review r10: importing problem 20's export put a published copy on every learner's home at once")
    assert Problem.objects.get(pk=original["problem"]["id"]).published is True


def test_an_import_of_a_document_exported_with_the_old_kind_field_loads(saved, as_staff):
    exported = as_staff.get(f"/api/staff/problems/{saved['problem']['id']}/export/").json()
    exported["problem"]["kind"] = "round"

    imported = as_staff.post("/api/staff/problems/import/", exported, format="json")

    assert imported.status_code == 201 and "kind" not in imported.json()["problem"]


def test_an_import_of_a_document_exported_with_the_old_attack_cards_loads_without_them(saved, as_staff):
    exported = as_staff.get(f"/api/staff/problems/{saved['problem']['id']}/export/").json()
    exported["round"]["cards"] = ["A1", "A3"]

    imported = as_staff.post("/api/staff/problems/import/", exported, format="json")

    assert imported.status_code == 201, imported.content
    assert "cards" not in imported.json()["round"]
    assert "cards" not in as_staff.get(f"/api/staff/problems/{imported.json()['problem']['id']}/export/").json()["round"]


def test_an_import_of_a_document_exported_before_the_learner_seat_loads_without_the_removed_round_keys(saved, as_staff):
    exported = as_staff.get(f"/api/staff/problems/{saved['problem']['id']}/export/").json()
    removed = {"matchups": ["def_vs_bot"], "objectives": ["board-auth-user-admin"], "traffic": None,
               "probe_cases": ["board-sqli-search"], "benign_every_s": 30}
    exported["round"].update(removed)

    imported = as_staff.post("/api/staff/problems/import/", exported, format="json")

    assert imported.status_code == 201, imported.content
    assert imported.json()["round"] == factories.ROUND["round"]


OLD_STEPS = [{"key": "visit", "name": "Visit", "check": "request /"}]


def test_an_old_export_of_a_defence_problem_with_mission_steps_imports_without_them(source, as_staff):
    exported = factories.round_problem({"side": "defence"}, missions=OLD_STEPS, matchups=["def_vs_bot"],
                                       objectives=[], probe_cases=[], traffic=None, benign_every_s=30)

    imported = as_staff.post("/api/staff/problems/import/", exported, format="json")

    assert imported.status_code == 201, imported.content
    assert imported.json()["problem"]["side"] == "defence" and imported.json()["round"]["missions"] is None


@pytest.mark.parametrize("matchups, side, missions", [
    (["def_vs_bot"], "defence", None),
    (["atk_vs_bot"], "attack", OLD_STEPS),
    (["def_vs_bot", "atk_vs_bot"], "both", OLD_STEPS),
])
def test_an_old_export_of_a_both_problem_takes_the_seat_migration_0023_gives_the_stored_row(
        source, as_staff, matchups, side, missions):
    exported = factories.round_problem({"side": "both"}, missions=OLD_STEPS, matchups=matchups)

    imported = as_staff.post("/api/staff/problems/import/", exported, format="json")

    assert imported.status_code == 201, imported.content
    assert (imported.json()["problem"]["side"], imported.json()["round"]["missions"]) == (side, missions)


def test_a_current_document_of_a_defence_problem_with_mission_steps_is_still_refused_on_import(source, as_staff):
    refused(as_staff.post("/api/staff/problems/import/", factories.round_problem(missions=OLD_STEPS), format="json"),
            400, "missions_need_attack_seat", "round.missions")


def test_an_import_is_validated_like_any_save(source, as_staff):
    refused(as_staff.post("/api/staff/problems/import/", broken(lambda doc: doc["problem"].update(side="red")),
                          format="json"), 400, "not_a_choice", "problem.side")


def test_an_import_error_on_a_closed_set_names_the_values_it_allows(source, as_staff):
    def edit(doc):
        doc["colour"] = "red"
        doc["start_posture"]["owner"] = "x"
        doc["round"].update(posture="nowhere", bot_steps=["9"])

    answer = as_staff.post("/api/staff/problems/import/", broken(edit), format="json")

    assert answer.status_code == 400
    allowed = {error["path"]: error.get("params", {}).get("choices") for error in answer.json()["errors"]}
    assert allowed["colour"] == ["problem", "round", "start_posture"]
    assert allowed["start_posture.owner"] == ["name", "suricata_rules", "waf_files"]
    assert allowed["round.bot_steps[0]"] == ["1", "2", "3"]
    assert "placeholder start" in allowed["round.posture"]


def test_an_import_with_no_round_and_an_unknown_wargame_names_both(source, as_staff):
    def edit(doc):
        doc.pop("round")
        doc["problem"]["wargame"] = "nowhere"

    answer = as_staff.post("/api/staff/problems/import/", broken(edit), format="json")

    shown = {error["path"]: (error["code"], error.get("params", {}).get("choices")) for error in answer.json()["errors"]}
    assert shown["round"] == ("required", None)
    assert shown["problem.wargame"][0] == "unknown_wargame" and "w1" in shown["problem.wargame"][1]


def test_a_problem_is_deleted_and_then_unknown(saved, as_staff):
    problem_id = saved["problem"]["id"]

    assert as_staff.delete(f"/api/staff/problems/{problem_id}/").status_code == 204
    refused(as_staff.get(f"/api/staff/problems/{problem_id}/"), 404, "unknown_problem")


def test_deleting_a_problem_a_round_still_holds_is_in_use(saved, as_staff):
    problem_id = saved["problem"]["id"]
    rounds.opened(Problem.objects.get(pk=problem_id))

    refused(as_staff.delete(f"/api/staff/problems/{problem_id}/"), 409, "in_use")

    assert Problem.objects.filter(pk=problem_id).exists()


def test_a_learner_is_refused_every_staff_problem_route(saved, as_learner):
    problem_id = saved["problem"]["id"]

    refused(as_learner.get("/api/staff/problems/"), 403, "not_staff")
    refused(as_learner.post("/api/staff/problems/", factories.round_problem(), format="json"), 403, "not_staff")
    refused(as_learner.get(f"/api/staff/problems/{problem_id}/export/"), 403, "not_staff")
    refused(as_learner.post("/api/staff/problems/validate/", factories.round_problem(), format="json"), 403, "not_staff")


def test_the_staff_wargame_list_carries_every_case_of_the_wargame_for_the_editor_s_catalog(source, as_staff):
    listed = {wargame["id"]: wargame for wargame in as_staff.get("/api/staff/wargames/").json()}

    cases = {case["name"]: case for case in listed["w1"]["cases"]}
    assert set(cases) == {case.name for case in catalog.read(source, "w1").cases}
    assert cases["board-normal-search"]["malicious"] is False
    assert cases["board-sqli-orderby-sqlmap"]["tool_case"] is True
    assert cases["board-sqli-search"]["recorded"] is True and cases["board-sqli-search"]["title"]


def test_the_staff_wargame_list_says_when_a_wargame_s_probes_were_recorded_and_how_many_cases_they_hold(source, as_staff):
    listed = {wargame["id"]: wargame for wargame in as_staff.get("/api/staff/wargames/").json()}

    board = listed["w1"]["probes"]
    assert board["recorded_at"] and 0 < board["recorded"] <= board["total"]


def test_the_check_of_an_empty_draft_names_what_publishing_it_still_needs_while_saving_the_draft_succeeds(
        source, as_staff):
    draft = factories.round_problem({"summary": "", "body": ""}, bot_steps=[])

    found = as_staff.post("/api/staff/problems/validate/", draft, format="json").json()

    assert found["ok"] is False
    assert {(error["path"], error["code"]) for error in found["errors"]} == {
        ("problem.summary", "required"), ("problem.body", "required"), ("round.bot_steps", "required")}
    assert as_staff.post("/api/staff/problems/", draft, format="json").status_code == 201


def test_a_problem_still_names_its_author_after_the_author_s_account_is_deleted(saved, as_staff, make_user):
    writer = make_user("writer", staff=True)
    as_staff.force_authenticate(writer)
    written = as_staff.post("/api/staff/problems/", factories.round_problem(), format="json").json()
    as_staff.force_authenticate(Problem.objects.get(pk=saved["problem"]["id"]).author)

    assert as_staff.delete("/api/staff/users/writer/").status_code == 204

    assert as_staff.get(f"/api/staff/problems/{written['problem']['id']}/").json()["problem"]["author"] == "writer"


ATTACKER = {"side": "attack"}
STEPS = [{"key": "probe", "name": "probe the admin page", "check": "request /admin/"}]


def test_a_problem_s_own_steps_are_stored_exported_and_frozen(source, as_staff):
    answer = as_staff.post("/api/staff/problems/", factories.round_problem(ATTACKER, missions=STEPS), format="json")
    problem_id = answer.json()["problem"]["id"]

    assert answer.status_code == 201 and answer.json()["round"]["missions"] == STEPS
    assert as_staff.get(f"/api/staff/problems/{problem_id}/export/").json()["round"]["missions"] == STEPS
    assert problems.snapshot(problems.problem(problem_id))["missions"] == STEPS


def test_an_empty_step_list_is_kept_apart_from_none_given(source, as_staff):
    empty = as_staff.post("/api/staff/problems/", factories.round_problem(ATTACKER, missions=[]), format="json").json()
    default = as_staff.post("/api/staff/problems/", factories.round_problem(), format="json").json()

    assert empty["round"]["missions"] == [] and default["round"]["missions"] is None
    assert problems.snapshot(problems.problem(empty["problem"]["id"]))["missions"] == []
    assert [step["key"] for step in problems.snapshot(problems.problem(default["problem"]["id"]))["missions"]] == \
        ["visit", "scan", "search", "sqlmap", "loot"]


@pytest.mark.parametrize("steps, path, code", [
    ([{"key": "a", "name": "a", "check": "shell ls"}], "round.missions[0].check", "not_a_check"),
    ([{"key": "a", "name": "a", "check": "request /"}, {"key": "a", "name": "b", "check": "loot"}],
     "round.missions[1].key", "duplicate_key"),
    ({"key": "a"}, "round.missions", "not_a_list"),
])
def test_broken_steps_are_refused_by_path(source, as_staff, steps, path, code):
    refused(as_staff.post("/api/staff/problems/", factories.round_problem(ATTACKER, missions=steps), format="json"), 400,
            code, path)


def test_a_loot_step_is_refused_where_the_wargame_takes_no_loot(source, as_staff):
    document = factories.round_problem({"wargame": "w2", "side": "attack"},
                                       missions=[{"key": "a", "name": "a", "check": "loot"}])

    refused(as_staff.post("/api/staff/problems/", document, format="json"), 400, "loot_not_taken",
            "round.missions[0].check")
