import pytest

from tests.shape import refused
from tests.training.round.conftest import pvp, url
from training.attack import actions as attack
from training.models import Action, Round
from training.round import allocation as allocations
from training.round import lifecycle, retention
from training.round import site as pane

HOST = "w1.range.fsl.aps.or.kr"


def site(found, rest: str = "", host: str = HOST) -> str:
    return f"/site-proxy/{found.pk}/{host}/{rest}"


def answered(head: str, body: bytes = b"") -> bytes:
    return f"HTTP/1.1 200 OK\r\n{head}\r\n\r\n".encode() + body + b"\ncr.status=200\n"


def listed(client, found, after: int = 0) -> list[dict]:
    return client.get(url(found, f"site/requests/?after={after}")).json()


def test_the_attacker_s_site_pane_request_leaves_kali_as_an_attack_and_the_defender_s_leaves_a_customer_s_address(
        browser, cloud, running, other, learner):
    slot = cloud.in_slot(running.allocation.slot)
    browser.force_authenticate(other)
    by_the_attacker = browser.get(site(running, "search/?q=hello"), HTTP_USER_AGENT="Mozilla/5.0 (attacker)")
    browser.force_authenticate(learner)
    by_the_defender = browser.get(site(running))

    [action] = Action.objects.filter(round=running)
    drawn = [one for placed in Round.objects.get(pk=running.pk).traffic["addresses"]["customers"].values()
             for one in placed]
    [as_a_customer] = slot.customers.matching(running.allocation.browse_marker)
    assert (by_the_attacker.status_code, by_the_attacker.content, by_the_attacker["X-Origins-Left"]) == (
        200, b"<p>hello</p>", "3")
    assert (action.kind, action.meta["path"]) == ("site", "/search/?q=hello")
    assert "Mozilla/5.0 (attacker)" in slot.box.matching(action.marker)[-1].text
    assert by_the_defender.status_code == 200 and "X-Origins-Left" not in by_the_defender
    assert any(f"--interface {address}" in as_a_customer.text for address in drawn)
    assert not slot.box.matching(running.allocation.browse_marker)


@pytest.mark.parametrize("side", ["other", "learner"])
def test_the_site_pane_passes_an_upload_and_an_answer_larger_than_a_kept_body_byte_for_byte(browser, cloud, running,
                                                                                          side, request):
    upload = b"\x89PNG\r\n\x1a\n\xff\x00"
    font = b"wOF2" + bytes(range(256)) * ((attack.BODY_LIMIT + 4096) // 256)
    boxes = [cloud.in_slot(running.allocation.slot).box, cloud.in_slot(running.allocation.slot).customers]
    for box in boxes:
        box.answer("cr.status=", answered("Content-Type: font/woff2", font))
    browser.force_authenticate(request.getfixturevalue(side))

    answer = browser.generic("POST", site(running, "media/font.woff2"), upload, content_type="application/octet-stream")

    assert (answer.status_code, answer["Content-Type"]) == (200, "font/woff2") and answer.content == font
    assert [sent.stdin for box in boxes for sent in box.matching("cr.status=")] == [upload]


def test_each_player_s_site_pane_keeps_its_own_cookies_and_lists_its_own_pages(browser, cloud, running, beside, other,
                                                                             learner):
    slot = cloud.in_slot(running.allocation.slot)
    slot.box.answer("cr.status=", answered("Set-Cookie: sessionid=attacker\r\nSet-Cookie: gone=; Max-Age=0"))
    browser.force_authenticate(beside.players.get(side="attack").user)
    browser.get(site(beside, host="w2.range.fsl.aps.or.kr"))
    browser.force_authenticate(other)
    browser.cookies["cr_session"] = "platform-session"
    for path in ("posts/1/?q=%EB%AA%A8%EC%9D%98+%ED%95%B4%ED%82%B9", "static/bootstrap.css", "search/?q=hello"):
        returned = browser.get(site(running, path))
    pages = listed(browser, running)
    since = listed(browser, running, after=pages[0]["id"])
    browser.force_authenticate(learner)
    browser.get(site(running))
    of_the_defender = listed(browser, running)

    carried = ["sessionid=attacker" in sent.text for sent in slot.box.matching(HOST)]
    assert carried == [False, True, True] and not any("gone=" in sent.text for sent in slot.box.matching(HOST))
    assert not slot.box.matching("platform-session"), "the target is the attacker's, so it is given no platform session"
    assert "Set-Cookie" not in returned.headers
    assert "sessionid" not in slot.customers.matching(running.allocation.browse_marker)[-1].text
    assert [(one["method"], one["url"], one["status"]) for one in pages] == [
        ("GET", f"https://{HOST}/posts/1/?q=모의 해킹", 200), ("GET", f"https://{HOST}/search/?q=hello", 200)]
    assert since == pages[1:] and [one["url"] for one in of_the_defender] == [f"https://{HOST}/"]


def test_the_site_pane_lets_go_of_a_deleted_round(browser, running, beside, other):
    browser.force_authenticate(beside.players.get(side="attack").user)
    browser.get(site(beside, host="w2.range.fsl.aps.or.kr"))
    browser.force_authenticate(other)
    browser.get(site(running))
    lifecycle.end_round(beside, "ended_by_operator")
    allocations.close_allocation(beside.allocation)

    retention.drop([beside.allocation_id])
    listed(browser, running)

    assert {key[0] for key in pane.kept} == {running.pk}


@pytest.mark.parametrize("kind, sent, shown", [
    ("text/html; charset=utf-8", b"<head><SCRIPT src=\"/static/app.js\"></SCRIPT></head><p>hi</p><script>\nx()\n</script >",
     b"<head></head><p>hi</p>"),
    ("text/javascript", b"'<script>x</script>'", b"'<script>x</script>'")])
def test_a_page_reaches_the_pane_s_sandboxed_frame_without_its_scripts(browser, cloud, running, other, kind, sent,
                                                                       shown):
    cloud.in_slot(running.allocation.slot).box.answer("cr.status=", answered(f"Content-Type: {kind}", sent))
    browser.force_authenticate(other)

    assert browser.get(site(running)).content == shown


def test_the_site_pane_takes_only_the_round_s_own_site_and_only_its_players(browser, running, beside, other):
    browser.force_authenticate(other)

    refused(browser.get(site(running, host="elsewhere.com")), 404, "not_found")
    refused(browser.get(site(running, host="w2.range.fsl.aps.or.kr")), 404, "not_found")
    refused(browser.get(site(beside, host="w2.range.fsl.aps.or.kr")), 403, "not_a_player")


def test_a_terminal_opens_to_the_player_of_its_side_while_the_round_runs_and_nginx_reads_why_not(browser, running,
                                                                                               other, learner):
    def asked(user, side: str) -> tuple[int, str | None]:
        browser.force_authenticate(user)
        answer = browser.get(url(running, f"terminal-auth/{side}"))
        return answer.status_code, answer.headers.get("X-Error-Code")

    while_running = [asked(user, side) for user in (other, learner) for side in ("attack", "defence")]
    lifecycle.end_round(running, "ended_by_operator")

    assert while_running == [(204, None), (403, "not_a_player"), (403, "not_a_player"), (204, None)]
    assert [asked(other, "attack"), asked(learner, "defence")] == [(409, "round_closed")] * 2
    assert browser.get("/api/rounds/999999/terminal-auth/attack/")["X-Error-Code"] == "unknown_round"


def test_a_bot_s_token_opens_its_own_terminal(browser, allocation, problem, learner):
    made = lifecycle.create_round(allocation, problem.pk, "def_vs_bot",
                                  {"attack": {"bot": {"name": "driven"}}, "defence": {"username": learner.username}})
    found = lifecycle.start_round(made.round)
    bearer = {"HTTP_AUTHORIZATION": f"Bearer {made.bot_tokens['attack']}"}

    assert [browser.get(url(found, f"terminal-auth/{side}"), **bearer).status_code for side in ("attack", "defence")] == [
        204, 403]


@pytest.mark.parametrize("started", [True, False])
def test_a_round_s_end_closes_its_open_terminals_once_no_new_one_can_open(monkeypatch, allocation, learner, other,
                                                                          started):
    happened = []
    monkeypatch.setattr("training.attack.actions.revoke_terminal", lambda found: happened.append("attack revoked"))
    monkeypatch.setattr("training.defence.terminal.revoke_terminal", lambda found: happened.append("defence revoked"))
    monkeypatch.setattr("sandbox.terminals.close", lambda round_id: happened.append(round_id))
    found = pvp(allocation, learner, other)
    if started:
        found = lifecycle.start_round(found)

    lifecycle.end_round(found, "ended_by_operator")

    assert happened[-1] == found.pk and set(happened[:-1]) == {"attack revoked", "defence revoked"}
