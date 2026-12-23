import json
import re
from datetime import timedelta

import pytest
from django.utils import timezone

from sandbox.runner import NotBaked
from scoring.loot import RESET
from testing.fakerange import OK_PAGE
from tests.shape import refused
from tests.training.round.conftest import keep_ready
from tests.training.round.test_wargame_checks import CHECK, checked, checking, codes, shown
from training.content import checks
from training.content import wargames as stored
from training.models import Allocation, Problem, WargameVersion

WARGAMES = "/api/staff/wargames/"
FLAG = "FLAG{0123456789abcdef0123456789abcdef}"
WIKI, SHOP = "dokuwiki/dokuwiki:stable", "bkimminich/juice-shop"
TEXTS = {"name": "Club wiki", "lead": "Someone is after the flag.", "about": "The wiki the club writes its notes in."}
OBJECTIVES = [{"key": "flag", "name": "The flag in /flag.txt", "judge": "values_any", "min_matched": 1}]


def small(docker=WIKI, **texts) -> dict:
    return {"wargame": {**TEXTS, **texts}, "document": {"docker": docker, "judge_files": ["reset"],
                                                        "objectives": OBJECTIVES}}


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


@pytest.fixture
def held_back(site, monkeypatch):
    waiting = []
    monkeypatch.setattr(checks, "threaded", waiting.append)
    yield waiting
    checks.baking.clear()


def test_a_name_and_a_docker_image_become_a_checked_wargame_with_a_published_problem(as_staff, site, settings):
    wargame = made(as_staff)["id"]

    started = as_staff.post(CHECK.format(wargame))
    progress = as_staff.get(CHECK.format(wargame)).json()

    assert (started.status_code, started.json()) == (202, {"wargame": wargame, "version": 1, "allocation": None})
    assert progress["state"] == "passed" and progress["allocation"] is not None
    assert [code for code, _ in codes(progress)] == [
        "site_baked", "range_ready", "ids_rules", "target_clock", "judge_file", "reset_values", "pages_collected",
        "benign_answered", "benign_answered"]
    assert shown(progress, "pages_collected") == [("", True, "pages", {"count": 2})]
    [(name, user_data)] = site.bakes
    assert re.fullmatch(rf"site-{wargame}-v1-[0-9a-f]{{6}}", name) and f"SITE='{WIKI}'" in user_data
    assert document(wargame)["image"] == "img-1"
    assert [case["request"]["path"] for case in document(wargame)["benign_requests"]] == ["/", "/start?do=index"]
    [problem] = Problem.objects.filter(wargame=wargame)
    assert (problem.title, problem.summary, problem.body, problem.side, problem.published, problem.author.username) == (
        TEXTS["name"], TEXTS["lead"], TEXTS["about"], "defence", True, "operator")
    assert problem.setup.time_limit_s == 1800 and problem.setup.bot_steps


def test_a_check_after_the_first_pass_publishes_no_second_problem_and_a_wargame_with_one_keeps_it(as_staff, site):
    wargame = made(as_staff)["id"]
    checked(as_staff, wargame)
    Problem.objects.filter(wargame=wargame).delete()

    assert checked(as_staff, wargame)["state"] == "passed"

    assert not Problem.objects.filter(wargame=wargame).exists() and len(site.bakes) == 1


def test_a_failed_bake_names_its_step_and_the_next_press_bakes_again(as_staff, site):
    wargame = made(as_staff)["id"]
    site.bake_refused = NotBaked("pull", "pull access denied")

    failed = checked(as_staff, wargame)
    site.bake_refused = None

    assert (failed["state"], failed["check_state"], checks.baking) == ("failed", "failed", set())
    assert shown(failed, "site_baked") == [("", False, "bake_step", {"step": "pull"})]
    assert failed["lines"][0]["detail"] == "pull access denied" and "image" not in document(wargame)
    assert checked(as_staff, wargame)["state"] == "passed" and len(site.bakes) == 2


def test_no_free_range_after_a_bake_is_a_line_of_its_own_and_the_image_is_kept_for_the_next_press(as_staff, site):
    wargame = made(as_staff)["id"]
    site.slots, site.missing, site.room = 3, {3}, False
    for slot in (1, 2, 3):
        Allocation.objects.create(wargame_id="w1", purpose="round", slot=slot,
                                  expires_at=timezone.now() + timedelta(hours=1))

    progress = checked(as_staff, wargame)

    assert codes(progress) == [("site_baked", True), ("range_ready", False)]
    assert shown(progress, "range_ready") == [("", False, "no_range", {})]
    assert document(wargame)["image"] in site.site_images


def test_a_check_that_goes_on_from_its_bake_keeps_the_time_it_started(as_staff, held_back):
    wargame = made(as_staff)["id"]
    as_staff.post(CHECK.format(wargame))
    baking = as_staff.get(CHECK.format(wargame)).json()

    held_back.pop()()
    ranged = as_staff.get(CHECK.format(wargame)).json()

    assert (baking["state"], baking["allocation"], baking["lines"]) == ("running", None, [])
    assert (ranged["state"], ranged["started"], codes(ranged)) == ("running", baking["started"], [("site_baked", True)])
    assert ranged["allocation"] is not None


def test_while_a_site_is_baked_a_second_press_and_a_deletion_are_refused(as_staff, held_back):
    wargame = made(as_staff)["id"]
    as_staff.post(CHECK.format(wargame))

    refused(as_staff.post(CHECK.format(wargame)), 409, "check_running")
    refused(as_staff.delete(f"{WARGAMES}{wargame}/"), 409, "in_use")
    saved(as_staff, wargame, small(SHOP))
    refused(as_staff.post(CHECK.format(wargame)), 409, "check_running")

    assert len(held_back) == 1 and as_staff.get(CHECK.format(wargame)).json()["version"] == 1


def test_a_bake_a_restart_cut_off_is_closed_at_the_next_read(as_staff, held_back):
    wargame = made(as_staff)["id"]
    as_staff.post(CHECK.format(wargame))
    checks.baking.clear()

    progress = as_staff.get(CHECK.format(wargame)).json()

    assert (progress["state"], codes(progress)) == ("failed", [("check_interrupted", False)])
    assert as_staff.post(CHECK.format(wargame)).status_code == 202


@pytest.mark.parametrize("docker, texts, sent, kept", [
    (WIKI, {"name": "Notes"}, {}, True),
    (WIKI, {}, {"image": "typed-by-hand"}, True),
    (SHOP, {}, {}, False),
    (SHOP, {}, {"image": "img-1", "benign_requests": []}, False)])
def test_a_save_keeps_what_the_check_made_only_while_the_docker_image_is_the_same(
        as_staff, site, docker, texts, sent, kept):
    wargame = made(as_staff)["id"]
    checked(as_staff, wargame)
    before = document(wargame)
    given = small(docker, **texts)
    given["document"].update(sent)

    after = saved(as_staff, wargame, given)

    assert after["document"] == (before if kept else small(docker)["document"])
    assert after["version"]["number"] == (1 if kept else 2)


def test_a_save_whose_request_has_the_name_of_a_kept_page_is_refused_by_its_path(as_staff, site):
    wargame = made(as_staff)["id"]
    checked(as_staff, wargame)
    given = small()
    given["document"]["attack_requests"] = [{"name": "page-1", "expect": "SQL", "request": {"path": "/"}}]

    refused(as_staff.put(f"{WARGAMES}{wargame}/", {**given, "base_revision": as_staff.get(
        f"{WARGAMES}{wargame}/").json()["revision"]}, format="json"), 400, "duplicate_key", "document.attack_requests[0].name")


def test_a_range_to_try_requests_on_waits_for_the_first_bake(as_staff, site):
    wargame = made(as_staff)["id"]

    refused(as_staff.post(f"{WARGAMES}{wargame}/range/"), 400, "wargame_not_checked")

    assert not Allocation.objects.filter(wargame_id=wargame).exists()


def test_an_exported_docker_wargame_names_no_image_of_this_cloud(as_staff, site):
    wargame = made(as_staff)["id"]
    checked(as_staff, wargame)

    exported = as_staff.get(f"{WARGAMES}{wargame}/export/").json()
    copy = as_staff.post(f"{WARGAMES}import/", {**exported, "document": {**exported["document"], "image": "img-9"}},
                         format="json").json()

    assert "image" not in exported["document"] and "image" not in copy["document"]
    assert copy["document"]["benign_requests"] == exported["document"]["benign_requests"] != []


def test_a_new_bake_deletes_the_image_it_replaced_and_a_deletion_the_last_one(as_staff, site):
    wargame = made(as_staff)["id"]
    checked(as_staff, wargame)
    saved(as_staff, wargame, small(SHOP))
    site.bake_refused = NotBaked("pull")
    checked(as_staff, wargame)
    assert set(site.site_images) == {"img-1"}

    site.bake_refused = None
    checked(as_staff, wargame)
    assert set(site.site_images) == {"img-3"}

    Problem.objects.filter(wargame=wargame).delete()
    assert as_staff.delete(f"{WARGAMES}{wargame}/").status_code == 204
    assert site.site_images == {}


def test_a_site_image_stays_while_a_range_or_another_wargame_uses_it(as_staff, site):
    wargame = made(as_staff)["id"]
    checked(as_staff, wargame)
    held = Allocation.objects.create(wargame_id=wargame, purpose="round", slot=9,
                                     expires_at=timezone.now() + timedelta(hours=1))
    WargameVersion.objects.filter(wargame_id=wargame).delete()

    checks.site_images_dropped(wargame)
    assert set(site.site_images) == {"img-1"}

    Allocation.objects.filter(pk=held.pk).update(closed=timezone.now())
    other = stored.versioned(stored.stored_wargame("w1"), {**document("w1"), "image": "img-1"}, None)
    checks.site_images_dropped(wargame)
    assert set(site.site_images) == {"img-1"}

    other.delete()
    checks.site_images_dropped(wargame)
    assert site.site_images == {}


def test_a_site_with_no_page_to_send_fails_the_check_and_stores_none(as_staff, site):
    for one in (site.in_slot(1), site.in_slot(2)):
        one.customers.answer("cr.status=", OK_PAGE.replace("200", "403"))
    wargame = made(as_staff)["id"]

    progress = checked(as_staff, wargame)

    assert codes(progress)[-1] == ("pages_collected", False) and progress["state"] == "failed"
    assert "benign_requests" not in document(wargame) and not Problem.objects.filter(wargame=wargame).exists()


@pytest.mark.parametrize("given, path, code", [
    (small("Not An Image"), "document.docker", "not_a_docker_image"),
    (small("a';reboot;'"), "document.docker", "not_a_docker_image"),
    (small(name="wiki · notes"), "wargame.name", "text_middle_dot"),
    (small(lead=""), "wargame.lead", "required")])
def test_a_text_the_first_problem_could_not_hold_is_refused_at_the_press(as_staff, given, path, code):
    refused(as_staff.post(WARGAMES, given, format="json"), 400, code, path=path)
