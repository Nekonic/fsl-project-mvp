import json

from testing import factories
from training.content import problems as service


def stored(as_staff, document):
    answer = as_staff.post("/api/staff/problems/", document, format="json")
    assert answer.status_code == 201, answer.content
    return answer.json()["problem"]["id"]


def test_a_snapshot_freezes_the_problem_with_its_revision_posture_and_benign_cases(source, as_staff):
    problem_id = stored(as_staff, factories.round_problem())

    frozen = service.snapshot(service.problem(problem_id))

    assert frozen["problem"]["revision"] == 1
    assert frozen["wargame"]["public_url"] == "https://w1.range.fsl.aps.or.kr"
    assert frozen["round"]["posture"] == {"name": "placeholder start", "suricata_rules": "",
                                          "waf_files": factories.WAF_FILES}
    assert (frozen["round"]["limit_floor_rpm"], frozen["round"]["limit_floor_burst"]) == (90, 4)
    assert frozen["round"]["matchups"] == ["def_vs_bot"]
    assert set(frozen["round"]) == {"posture", "time_limit_s", "bot_steps", "missions", "matchups", "benign_cases",
                                    "limit_floor_rpm", "limit_floor_burst"}
    assert "board-normal-search-with-apostrophe" in frozen["round"]["benign_cases"]
    assert not any(name.startswith("board-sqli") for name in frozen["round"]["benign_cases"])
    assert [tier["key"] for tier in frozen["objectives"]] == [tier.key for tier in service.read_wargame("w1").objectives]
    assert {key: value for key, value in frozen["wargame"].items() if key != "name"} == {
        "id": "w1", "version": 1, "image": service.read_wargame("w1").target_image, "port": 80,
        "public_url": "https://w1.range.fsl.aps.or.kr", "hosts": ["w1.range.fsl.aps.or.kr"], "judge_files": ["reset"]}
    assert [case["name"] for case in frozen["cases"]] == [case.name for case in service.read_wargame("w1").cases]
    assert json.loads(json.dumps(frozen)) == frozen


def test_a_staff_edit_after_the_snapshot_leaves_the_snapshot_unchanged(source, as_staff):
    problem_id = stored(as_staff, factories.round_problem())
    frozen = service.snapshot(service.problem(problem_id))
    kept = json.dumps(frozen, sort_keys=True)

    edited = factories.round_problem({"title": "Edited mid-round"}, time_limit_s=60)
    edited["start_posture"]["waf_files"] = {"/etc/nginx/defence/http.conf": "deny all;\n"}
    as_staff.put(f"/api/staff/problems/{problem_id}/", {**edited, "base_revision": 1}, format="json")

    assert json.dumps(frozen, sort_keys=True) == kept
    later = service.snapshot(service.problem(problem_id))
    assert later["problem"]["revision"] == 2 and later["problem"]["title"] == "Edited mid-round"
    assert frozen["round"]["time_limit_s"] == 900


def test_a_problem_s_round_offers_the_bot_matchups_of_its_learner_seat(source, as_staff):
    seats = {side: service.snapshot(service.problem(stored(as_staff, factories.round_problem({"side": side}))))
             for side in ("attack", "defence", "both")}

    assert {side: frozen["round"]["matchups"] for side, frozen in seats.items()} == {
        "attack": ["atk_vs_bot"], "defence": ["def_vs_bot"], "both": ["def_vs_bot", "atk_vs_bot"]}
