import pytest

from tests.shape import refused
from tests.training.round.conftest import pvp, url
from training.models import Action
from training.attack import actions as attack
from training.round import lifecycle as service
from training.round import site as pane


@pytest.fixture
def running(allocation, learner, other):
    return service.start_round(pvp(allocation, other, learner))




def site(found, rest="") -> str:
    return f"/site-proxy/{found.pk}/w1.range.fsl.aps.or.kr/{rest}"


def test_the_attack_player_s_site_pane_request_is_an_action_like_any_send(browser, cloud, running, other):
    browser.force_authenticate(other)

    answer = browser.get(site(running, "search/?q=hello"))

    assert answer.status_code == 200 and answer.content == b"<p>hello</p>"
    assert answer["X-Origins-Left"] == "3"
    action = Action.objects.get(round=running)
    assert action.kind == "site" and action.meta["path"] == "/search/?q=hello"
    assert any(action.marker in text for text in cloud.in_slot(1).box.texts())


def test_the_site_pane_returns_an_image_and_passes_a_posted_body_byte_for_byte(browser, cloud, running, other):
    image = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\xfe\x80\xc3"
    upload = b"\x89PNG\r\n\x1a\n\xff\x00"
    box = cloud.in_slot(1).box
    box.answer("cr.status=", b"HTTP/1.1 200 OK\r\nContent-Type: image/jpeg\r\n\r\n" + image + b"\ncr.status=200\n")
    browser.force_authenticate(other)

    answer = browser.generic("POST", site(running, "media/avatar.jpg"), upload, content_type="application/octet-stream")

    assert answer.status_code == 200 and answer["Content-Type"] == "image/jpeg"
    assert answer.content == image
    assert box.matching("cr.status=")[-1].stdin == upload


@pytest.mark.parametrize("side", ["other", "learner"])
def test_the_site_pane_passes_a_font_over_the_request_body_limit_whole(browser, cloud, running, side, request):
    font = b"wOF2" + bytes(range(256)) * ((attack.BODY_LIMIT + 4096) // 256)
    for slot_box in (cloud.in_slot(1).box, cloud.in_slot(1).customers):
        slot_box.answer("cr.status=", b"HTTP/1.1 200 OK\r\nContent-Type: font/woff2\r\n\r\n" + font + b"\ncr.status=200\n")
    browser.force_authenticate(request.getfixturevalue(side))

    answer = browser.get(site(running, "wp-content/themes/twentytwentyfour/assets/fonts/inter/InterVariable.woff2"))

    assert len(font) > attack.BODY_LIMIT and len(font) < pane.PASSED_WHOLE_UP_TO
    assert answer.status_code == 200 and answer.content == font


def test_the_defence_player_browses_with_the_allocation_s_marker_from_a_customer_address(browser, cloud, running, learner):
    browser.force_authenticate(learner)

    answer = browser.get(site(running))
    sent = cloud.in_slot(1).customers.matching(running.allocation.browse_marker)

    assert answer.status_code == 200 and "X-Origins-Left" not in answer
    assert not cloud.in_slot(1).box.matching(running.allocation.browse_marker)
    assert not Action.objects.filter(round=running).exists()
    running.refresh_from_db()
    drawn = [one for placed in running.traffic["addresses"]["customers"].values() for one in placed]
    assert sent and any(f"--interface {address}" in sent[-1].text for address in drawn)
    listed = browser.get(url(running, "site/requests/")).json()
    assert [(one["method"], one["url"], one["status"]) for one in listed] == [("GET", "https://w1.range.fsl.aps.or.kr/", 200)]
    assert browser.get(url(running, f"site/requests/?after={listed[-1]['id']}")).json() == []


def test_one_player_never_sees_the_other_player_s_site_requests_or_cookies(browser, cloud, running, other, learner):
    box, customers = cloud.in_slot(1).box, cloud.in_slot(1).customers
    box.answer("cr.status=", "HTTP/1.1 200 OK\r\nSet-Cookie: sessionid=attacker\r\n\r\npost\ncr.status=200\n")
    browser.force_authenticate(other)
    browser.get(site(running, "posts/1/?q=%EB%AA%A8%EC%9D%98+%ED%95%B4%ED%82%B9"))
    attack_listed = browser.get(url(running, "site/requests/")).json()
    browser.force_authenticate(learner)
    defence_listed = browser.get(url(running, "site/requests/")).json()
    browser.get(site(running))

    assert [one["url"] for one in attack_listed] == ["https://w1.range.fsl.aps.or.kr/posts/1/?q=모의 해킹"], (
        "review r35 A3: the site pane's request list showed the path percent-encoded")
    assert defence_listed == []
    assert "sessionid=attacker" not in customers.matching(running.allocation.browse_marker)[-1].text


def test_the_site_pane_takes_only_the_round_s_hosts_and_only_its_players(browser, running, other, make_user):
    browser.force_authenticate(other)
    refused(browser.get(f"/site-proxy/{running.pk}/elsewhere.com/"), 404, "not_found")
    browser.force_authenticate(make_user("stranger"))
    refused(browser.get(site(running)), 403, "not_a_player")


def test_the_terminal_opens_only_to_the_player_of_its_side_while_the_round_runs(browser, running, other, learner):
    browser.force_authenticate(other)
    assert browser.get(url(running, "terminal-auth/attack")).status_code == 204
    refused(browser.get(url(running, "terminal-auth/defence")), 403, "not_a_player")
    browser.force_authenticate(learner)
    assert browser.get(url(running, "terminal-auth/defence/")).status_code == 204
    refused(browser.get(url(running, "terminal-auth/attack")), 403, "not_a_player")
    service.end_round(running, "ended_by_operator")
    refused(browser.get(url(running, "terminal-auth/defence")), 409, "round_closed")


def test_each_terminal_refusal_names_its_code_in_a_header_nginx_can_read(browser, running, other, learner):
    browser.force_authenticate(other)
    assert browser.get(url(running, "terminal-auth/defence"))["X-Error-Code"] == "not_a_player"
    assert "X-Error-Code" not in browser.get(url(running, "terminal-auth/attack"))
    service.end_round(running, "ended_by_operator")
    assert browser.get(url(running, "terminal-auth/attack"))["X-Error-Code"] == "round_closed"
    assert browser.get("/api/rounds/999999/terminal-auth/attack/")["X-Error-Code"] == "unknown_round"


def test_a_bot_token_opens_its_terminal(browser, allocation, problem, learner):
    made = service.create_round(allocation, problem.pk, "def_vs_bot",
                                {"attack": {"bot": {"name": "claude"}}, "defence": {"username": learner.username}})
    service.start_round(made.round)

    answer = browser.get(url(made.round, "terminal-auth/attack"),
                         HTTP_AUTHORIZATION=f"Bearer {made.bot_tokens['attack']}")

    assert answer.status_code == 204


def test_staff_read_the_range_s_slots(as_staff, cloud, allocation):
    slots = as_staff.get("/api/staff/range/").json()["slots"]

    assert [(one["slot"], one["wargame"], one["allocation"], one["refill"]["state"]) for one in slots] == [
        (1, "w1", allocation.pk, "idle"), (2, "w2", None, "idle")]


def test_each_player_reads_the_learner_map_for_its_own_side(browser, running, other, learner, monkeypatch):
    from sandbox import topology

    drawn = {"zones": [], "nodes": [{"id": "ids", "kind": "sensor"}, {"id": "web", "kind": "server"},
                                    {"id": "switch:dmz", "kind": "switch"}],
             "edges": [{"id": "e", "source": "web", "target": "ids"},
                       {"id": "f", "source": "web", "target": "switch:dmz"}]}
    monkeypatch.setattr(topology, "graph", lambda learner, wiring, attacker=None: drawn)
    browser.force_authenticate(other)
    attack_map = browser.get(url(running, "topology/")).json()
    browser.force_authenticate(learner)
    defence_map = browser.get(url(running, "topology/")).json()

    assert ([node["id"] for node in attack_map["nodes"]], [edge["id"] for edge in attack_map["edges"]]) == (
        ["web", "switch:dmz"], ["f"])
    assert defence_map == drawn


def test_kali_s_address_on_the_map_is_its_current_origin_for_the_attacker_and_none_for_the_defender(
        browser, running, other, learner, monkeypatch):
    from sandbox import topology
    from training.attack import origins

    asked = []
    monkeypatch.setattr(topology, "graph", lambda learner, wiring, attacker=None: asked.append(attacker) or
                        {"zones": [], "nodes": [], "edges": []})
    browser.force_authenticate(other)
    browser.get(url(running, "topology/"))
    browser.force_authenticate(learner)
    browser.get(url(running, "topology/"))
    held = origins.remaining(running)

    assert asked == [(held.origin.ip, held.left - 1), ("", 0)], (
        "review r20: the map said 외 20개 while the console said 남은 IP 30/30, and the defender's map named the attacker's IP")


def test_the_site_pane_lists_a_page_s_own_stylesheet_as_part_of_the_page_as_the_debrief_counts_it(
        browser, running, other):
    browser.force_authenticate(other)
    browser.get(site(running))
    browser.get(site(running, "static/bootstrap.css"))
    browser.get(site(running, "search/?q=hello"))

    listed = browser.get(url(running, "site/requests/")).json()

    assert [one["url"] for one in listed] == ["https://w1.range.fsl.aps.or.kr/", "https://w1.range.fsl.aps.or.kr/search/?q=hello"], (
        "review r41 B2: the site pane listed 3 requests with bootstrap.css while the debrief said 2")
    assert len(Action.objects.filter(round=running, kind="site")) == 3


def test_the_site_pane_sends_a_page_without_its_script_elements_so_the_sandboxed_frame_refuses_none(
        browser, cloud, running, other):
    box = cloud.in_slot(1).box
    box.answer("cr.status=", b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n\r\n"
                             b"<head><SCRIPT src=\"/static/app.js\"></SCRIPT></head><p>hi</p><script>\nx()\n</script >"
                             b"\ncr.status=200\n")
    browser.force_authenticate(other)

    answer = browser.get(site(running))

    assert answer.content == b"<head></head><p>hi</p>", "review r55 S10: the frame logged a refused script per page"
    assert pane.without_scripts((("Content-Type", "text/javascript"),), b"<script>x</script>") == b"<script>x</script>"


def test_a_page_s_asset_does_not_wait_for_the_spend_read_and_each_answer_logs_its_times(
        browser, cloud, running, other, monkeypatch, caplog):
    import logging

    waited = []
    monkeypatch.setattr("training.round.views_catch_up.catch_up", lambda request, waits_for_spend=True: waited.append(waits_for_spend))
    browser.force_authenticate(other)

    with caplog.at_level(logging.INFO, logger="training.round.site"):
        browser.get(site(running), HTTP_SEC_FETCH_DEST="iframe")
        browser.get(site(running, "static/vendor/bootstrap.min.css"), HTTP_SEC_FETCH_DEST="style")
        browser.post(site(running, "login/"), {"a": "b"}, HTTP_SEC_FETCH_DEST="iframe")

    assert waited == [True, False, True], "review r55 S6: every asset waited up to 2 s for the origin spend read"
    lines = [record.getMessage() for record in caplog.records]
    assert len(lines) == 3 and "GET w1.range.fsl.aps.or.kr /static/vendor/bootstrap.min.css" in lines[1]
    assert "before the send (round reads not awaited)" in lines[1] and "to the target and back" in lines[1]
