import json
from datetime import datetime

import pytest
from django.utils import timezone

from cr import strings
from domain import collect
from scoring.loot import RESET
from testing.fakerange import OK_PAGE
from tests.shape import refused
from tests.training.round.conftest import keep_ready
from tests.training.round.test_wargame_checks import CHECK, checked, checking, codes, drafted, shown
from training import background
from training.content import checks
from training.content import wargames as stored
from training.models import Problem

WARGAMES = "/api/staff/wargames/"
FLAG = "FLAG{0123456789abcdef0123456789abcdef}"
WIKI, SHOP = "img-wiki", "img-shop"
TEXTS = {"name": "Club wiki", "lead": "", "about": "The wiki the club writes its notes in."}
OBJECTIVES = [{"key": "any-value", "name": "The wiki's data", "judge": "values_any", "min_matched": 1}]


def small(image=WIKI, **texts) -> dict:
    return {"wargame": {**TEXTS, **texts}, "document": {"image": image, "judge_files": ["reset"],
                                                        "objectives": OBJECTIVES}}


def judge_broken(cloud, mode: str = "755") -> None:
    for one in (cloud.in_slot(1), cloud.in_slot(2)):
        one.target.answer("stat -c", f"root {mode}")


def paths(wargame: str) -> list[str]:
    return [case["request"]["path"] for case in document(wargame).get("benign_requests", [])]


def made(as_staff, given=None) -> dict:
    answer = as_staff.post(WARGAMES, given or small(), format="json")
    assert answer.status_code == 201, answer.content
    keep_ready({})
    return answer.json()


def saved(as_staff, wargame: str, given: dict) -> dict:
    revision = as_staff.get(f"{WARGAMES}{wargame}/").json()["revision"]
    answer = as_staff.put(f"{WARGAMES}{wargame}/", {**given, "base_revision": revision}, format="json")
    assert answer.status_code == 200, answer.content
    return answer.json()


def document(wargame: str) -> dict:
    return stored.latest(stored.stored_wargame(wargame)).document


@pytest.fixture
def site(checking):
    page = OK_PAGE.replace("hello", '<a href="/start?do=index">hello</a> <a href="/start?do=admin">x</a>')
    for one in (checking.in_slot(1), checking.in_slot(2)):
        one.target.answer(RESET, json.dumps({"values": {"flag": FLAG}})).answer("stat -c", "root 700")
        one.customers.answer("cr.status=", page)
    return checking


def test_a_name_and_an_image_become_a_checked_wargame_with_a_published_problem(as_staff, site, settings):
    wargame = made(as_staff)["id"]

    started = as_staff.post(CHECK.format(wargame))
    progress = as_staff.get(CHECK.format(wargame)).json()

    assert (started.status_code, started.json()) == (
        202, {"wargame": wargame, "version": 1, "allocation": progress["allocation"]})
    assert progress["state"] == "passed"
    assert [code for code, _ in codes(progress)] == [
        "range_ready", "ids_rules", "target_clock", "judge_file", "reset_values", "pages_collected",
        "benign_answered", "benign_answered", "objective_lost"]
    assert shown(progress, "objective_lost") == [("any-value", True, "not_tried", {})]
    assert shown(progress, "pages_collected") == [("", True, "pages", {"count": 2})]
    assert paths(wargame) == ["/", "/start?do=index"]
    [problem] = Problem.objects.filter(wargame=wargame)
    assert (problem.title, problem.summary, problem.body, problem.side, problem.published, problem.author.username) == (
        TEXTS["name"], strings.line("problem.first_summary"), TEXTS["about"], "defence", True, "operator")
    assert problem.setup.time_limit_s == 1800 and problem.setup.bot_steps


def test_a_check_counts_from_the_press_and_not_from_when_the_cloud_took_the_range(as_staff, site, monkeypatch):
    asked, opening = [], checks.allocations.open_check
    monkeypatch.setattr(checks.allocations, "open_check", lambda *args: (asked.append(timezone.now()), opening(*args))[1])
    wargame = made(as_staff)["id"]

    started = checked(as_staff, wargame)["started"]

    assert datetime.fromisoformat(started) <= asked[0]


def test_the_technology_line_staff_wrote_is_not_the_first_problem_s_summary(as_staff, site):
    wargame = made(as_staff, small(lead="Django, MySQL"))["id"]

    assert checked(as_staff, wargame)["state"] == "passed"

    assert Problem.objects.get(wargame=wargame).summary == strings.line("problem.first_summary")


def test_a_check_after_the_first_pass_publishes_no_second_problem_and_a_wargame_with_one_keeps_it(as_staff, site):
    wargame = made(as_staff)["id"]
    checked(as_staff, wargame)
    Problem.objects.filter(wargame=wargame).delete()

    assert checked(as_staff, wargame)["state"] == "passed"

    assert not Problem.objects.filter(wargame=wargame).exists()


def test_a_first_problem_staff_deleted_stays_deleted_after_a_check_that_failed(as_staff, site):
    wargame = made(as_staff)["id"]
    checked(as_staff, wargame)
    Problem.objects.filter(wargame=wargame).delete()

    judge_broken(site)
    failed = checked(as_staff, wargame)["state"]
    judge_broken(site, "700")

    assert (failed, checked(as_staff, wargame)["state"]) == ("failed", "passed")
    assert not Problem.objects.filter(wargame=wargame).exists()


def test_a_pass_publishes_no_problem_once_another_image_is_saved_and_that_one_s_pass_does(as_staff, site, monkeypatch):
    waiting = []
    monkeypatch.setattr(background, "run", lambda name, work: waiting.append(work) if name == "cr-check" else work())
    wargame = made(as_staff)["id"]
    as_staff.post(CHECK.format(wargame))
    saved(as_staff, wargame, small(SHOP, name="Shop"))

    waiting.pop()()

    assert stored.read(wargame).version == 1 and not Problem.objects.filter(wargame=wargame).exists()
    as_staff.post(CHECK.format(wargame))
    waiting.pop()()
    assert [problem.title for problem in Problem.objects.filter(wargame=wargame)] == ["Shop"]


def test_another_image_drops_the_pages_the_check_collected_and_keeps_requests_staff_wrote(as_staff, site):
    wargame = made(as_staff)["id"]
    checked(as_staff, wargame)
    pages = document(wargame)["benign_requests"]
    written = {"name": "front", "request": {"path": "/"}}
    same, other = small(name="Notes"), small(SHOP)
    same["document"]["benign_requests"] = other["document"]["benign_requests"] = pages

    kept = saved(as_staff, wargame, same)
    dropped = saved(as_staff, wargame, other)

    assert (kept["document"], kept["version"]["number"]) == (same["document"], 1)
    assert (dropped["document"], dropped["version"]["number"]) == (small(SHOP)["document"], 2)
    mixed = small(WIKI)
    mixed["document"]["benign_requests"] = [*pages, written]
    assert saved(as_staff, wargame, mixed)["document"] == mixed["document"]


def test_a_stored_version_of_the_removed_docker_form_is_still_read(as_staff, site):
    wargame = made(as_staff)["id"]
    old = {**small()["document"], "docker": "dokuwiki/dokuwiki:stable"}
    line = {"code": "site_baked", "subject": "", "passed": True, "detail": "", "note": "bake_step", "params": {}}
    stored.versioned(stored.stored_wargame(wargame), old, None, "failed", {"state": "failed", "lines": [line]})

    assert as_staff.get(f"{WARGAMES}{wargame}/").json()["document"] == old
    assert as_staff.get(CHECK.format(wargame)).json()["lines"] == [line]
    assert wargame in [one["id"] for one in as_staff.get(WARGAMES).json()]


def test_a_site_with_no_page_to_send_fails_the_check_and_stores_none(as_staff, site):
    for one in (site.in_slot(1), site.in_slot(2)):
        one.customers.answer("cr.status=", OK_PAGE.replace("200", "403"))
    wargame = made(as_staff)["id"]

    progress = checked(as_staff, wargame)

    assert codes(progress)[-1] == ("pages_collected", False) and progress["state"] == "failed"
    assert "benign_requests" not in document(wargame) and not Problem.objects.filter(wargame=wargame).exists()


def test_a_collected_page_that_answers_the_recording_otherwise_is_left_out_and_the_rest_pass(as_staff, site, settings):
    for one in (site.in_slot(1), site.in_slot(2)):
        one.box.answer("/start?do=index", OK_PAGE.replace("200", "404"))
    wargame = made(as_staff)["id"]

    progress = checked(as_staff, wargame)

    assert progress["state"] == "passed" and paths(wargame) == ["/"]
    assert shown(progress, "pages_collected") == [("", True, "pages", {"count": 1})]
    assert [subject for subject, *_ in shown(progress, "benign_answered")] == ["page-1"]
    kept = settings.CR_PROBES / wargame / "v1"
    assert list(json.loads((kept / "manifest.json").read_text())["cases"]) == ["page-1"]
    assert {path.name.partition(".")[0] for path in kept.iterdir()} == {"manifest", "page-1"}


def test_when_no_collected_page_answers_the_recording_the_check_fails_and_the_next_press_collects_again(as_staff, site):
    slots = (site.in_slot(1), site.in_slot(2))
    for one in slots:
        one.box.answer("cr.status=", OK_PAGE.replace("200", "404"))
    wargame = made(as_staff)["id"]

    failed = checked(as_staff, wargame)

    assert [(passed, params["status"]) for _, passed, _, params in shown(failed, "benign_answered")] == [(False, 404)] * 2
    assert document(wargame) == small()["document"]

    saved(as_staff, wargame, small())
    for one in slots:
        one.box.answer("cr.status=", OK_PAGE)
    assert checked(as_staff, wargame)["state"] == "passed" and paths(wargame) == ["/", "/start?do=index"]


def test_a_wargame_with_attack_requests_is_given_normal_ones_too_held_to_its_attacks_and_publishes_nothing(
        as_staff, checking):
    for one in (checking.in_slot(1), checking.in_slot(2)):
        one.customers.answer("cr.status=", OK_PAGE)
    drafted(benign_requests=[])

    progress = checked(as_staff)

    assert progress["state"] == "passed" and paths("w1") == ["/"]
    assert {(passed, note) for _, passed, note, _ in shown(progress, "objective_lost")} == {(True, "taken")}
    assert not Problem.objects.filter(wargame="w1").exists()


def test_a_request_staff_wrote_is_never_left_out_when_it_fails(as_staff, site):
    given = small()
    written = [{"name": "front", "request": {"path": "/"}}, {"name": "gone", "request": {"path": "/gone"}}]
    given["document"]["benign_requests"] = written
    for one in (site.in_slot(1), site.in_slot(2)):
        one.box.answer("/gone", OK_PAGE.replace("200", "404"))
    wargame = made(as_staff, given)["id"]

    progress = checked(as_staff, wargame)

    assert [(name, passed) for name, passed, *_ in shown(progress, "benign_answered")] == [("front", True), ("gone", False)]
    assert progress["state"] == "failed" and document(wargame)["benign_requests"] == written


@pytest.mark.parametrize("exit_code", [28, 63])
def test_a_page_curl_did_not_read_to_its_end_is_skipped_and_only_the_collector_limits_an_answer(as_staff, site, exit_code):
    slots = (site.in_slot(1), site.in_slot(2))
    for one in slots:
        one.customers.answer("/start?do=index", OK_PAGE, exit_code)
    wargame = made(as_staff)["id"]

    assert checked(as_staff, wargame)["state"] == "passed" and paths(wargame) == ["/"]

    collected = [sent for one in slots for sent in one.customers.matching("cr.status=")]
    recorded = [sent for one in slots for sent in one.box.matching("cr.status=")]
    assert collected and all(f"--max-filesize {collect.LARGEST_PAGE}" in sent.text for sent in collected)
    assert recorded and not any("--max-filesize" in sent.text for sent in recorded)


@pytest.mark.parametrize("given, path, code", [
    (small(""), "document.image", "required"),
    (small(name="wiki · notes"), "wargame.name", "text_middle_dot"),
    (small(about=""), "wargame.about", "required")])
def test_a_text_the_first_problem_could_not_hold_is_refused_at_the_press(as_staff, given, path, code):
    refused(as_staff.post(WARGAMES, given, format="json"), 400, code, path=path)
