from types import SimpleNamespace

import pytest

from tests import examples
from training.attack import cases as harness
from training.attack.tools import LONGEST_ARG, MOST_ARGS, ToolUnavailable, UnknownTool, free_argv, status

BASE = "http://10.9.0.5"
SITE = "https://w1.range.fsl.aps.or.kr"
FORM_PAGE = ("HTTP/1.1 200 OK\r\nSet-Cookie: csrftoken=Cookie64; Path=/; SameSite=Lax\r\n\r\n"
             '<form method="post"><input type="hidden" name="csrfmiddlewaretoken" value="Masked64"></form>')
WITH_TOKEN = {"method": "POST", "path": "/a", "data": {"t": "{nonce}"},
              "prefetch": {"from": "/form", "pattern": 'nonce="([a-f0-9]+)"'}}
SENT, NOT_SENT = "http_code=000 sent=412 seconds=15.002\n", "http_code=000 sent=0 seconds=0.001\n"


def fired(case, *answers, base=BASE, **given):
    launched, waiting = [], [answer if isinstance(answer, tuple) else (0, answer) for answer in answers or ("200",)]

    def launch(argv, timeout=None):
        launched.append(argv)
        exit_code, output = waiting.pop(0) if len(waiting) > 1 else waiting[0]
        return SimpleNamespace(exit_code=exit_code, output=output)

    try:
        ran = harness.fire({"case_id": "c", "name": "n", "correlation": "marker", **case}, launch, base, **given)
    except ToolUnavailable as unavailable:
        ran = unavailable
    return ran, launched


@pytest.mark.parametrize("request_, sent", [
    ({"path": "/static/admin/%2e%2e%2f%2e%2e%2fetc/passwd"}, "/static/admin/%2e%2e%2f%2e%2e%2fetc/passwd"),
    ({"path": "/search/?q=%55NION%20SELECT"}, "/search/?q=%55NION%20SELECT"),
    ({"path": "/search/?q=%55NION", "params": {"page": "2"}}, "/search/?q=%55NION&page=2"),
    ({"path": "/x/../y"}, "/x/../y"),
    ({"path": "/검색 결과"}, "/%EA%B2%80%EC%83%89%20%EA%B2%B0%EA%B3%BC"),
])
def test_an_http_case_goes_out_with_its_path_exactly_as_written(request_, sent):
    _, [argv] = fired({"request": request_})

    assert argv[0] == "curl" and "--path-as-is" in argv and argv[-1] == f"{BASE}{sent}"


@pytest.mark.parametrize("written, sent", [("/x/../y", "/y"), ("/%2e%2e%2fetc/passwd", "/..%2Fetc/passwd")])
def test_a_case_whose_path_was_altered_never_reaches_the_attacker_box(monkeypatch, written, sent):
    monkeypatch.setattr(harness, "written_url", lambda base, path, params: f"{base}{sent}")

    with pytest.raises(harness.CaseRequestAltered):
        fired({"request": {"path": written}})


@pytest.mark.parametrize("case, marked", [
    ({"request": {"path": "/"}}, "X-Request-ID: {}"),
    ({"request": WITH_TOKEN}, "X-Request-ID: {}"),
    ({"tool": "curl", "args": ["-s", "{target}/"]}, "X-Request-ID: {}"),
    ({"tool": "sqlmap", "args": ["-u", "{target}/"]}, "--headers=X-Request-ID: {}"),
])
def test_everything_a_case_sends_carries_the_marker_and_a_window_case_carries_none(case, marked):
    page = 'nonce="ab12"'
    _, own = fired(case, page)
    _, chosen = fired({**case, "correlation": "window"}, page, marker="action-9")
    _, window = fired({**case, "correlation": "window"}, page)

    assert own and all(marked.format("c") in argv for argv in own)
    assert all(marked.format("action-9") in argv for argv in chosen)
    assert "X-Request-ID" not in repr(window)


def test_a_sqlmap_case_leaves_its_loot_in_a_folder_of_its_own_marker():
    _, [argv] = fired({"tool": "sqlmap", "args": ["-u", "{target}/?q=1"]}, runs="/tmp/sqlmap-runs", marker="action-9")

    assert argv[:3] == ["sqlmap", "-u", f"{BASE}/?q=1"] and argv[-1] == "--output-dir=/tmp/sqlmap-runs/action-9"


def test_a_form_page_the_waf_refuses_is_the_case_s_own_answer():
    ran, launched = fired({"request": WITH_TOKEN}, "HTTP/1.1 403 Forbidden\r\n\r\n<html>403</html>")

    assert len(launched) == 1 and status(ran.output) == 403


@pytest.mark.parametrize("case, answers, reached", [
    ({"request": WITH_TOKEN}, ['nonce="ab12"', (28, SENT)], True),
    ({"request": {"path": "/"}}, [(28, SENT)], True),
    ({"request": {"path": "/"}}, [(7, NOT_SENT)], False),
    ({"request": WITH_TOKEN}, ["no token on this page"], False),
    ({"request": WITH_TOKEN}, [(7, "curl: (7) Failed to connect")], False),
    ({"tool": "sqlmap", "args": []}, [(127, "sh: 1: sqlmap: not found")], False),
    ({"tool": "sqlmap", "args": []}, [(126, "sh: 1: sqlmap: Permission denied")], False),
])
def test_a_case_counts_as_sent_once_its_request_went_out_whether_or_not_an_answer_came(case, answers, reached):
    ran, launched = fired(case, *answers)

    assert isinstance(ran, ToolUnavailable) != reached
    assert not reached or "sent=%{size_request}" in launched[-1][launched[-1].index("-w") + 1]


@pytest.mark.parametrize("tool, args, sent", [
    ("curl", ["-s", SITE], ["curl", "-H", "X-Request-ID: m1", "-s", SITE]),
    ("sqlmap", ["-u", SITE], ["sqlmap", "--headers=X-Request-ID: m1", "-u", SITE]),
    ("nmap", ["-p", "80"], ["nmap", "-p", "80"]),
    ("bash", ["-c", "id"], UnknownTool), ("curl", SITE, ValueError), ("curl", [SITE, 80], ValueError),
    ("curl", ["a\x00b"], ValueError), ("curl", ["a" * (LONGEST_ARG + 1)], ValueError),
    ("curl", ["-s"] * (MOST_ARGS + 1), ValueError),
], ids=["curl", "sqlmap", "nmap", "not-offered", "a-string", "a-number", "a-null-byte", "too-long", "too-many"])
def test_a_tool_an_attacker_runs_freely_is_one_the_box_offers_and_carries_the_marker_where_it_can(tool, args, sent):
    if isinstance(sent, list):
        assert free_argv(tool, args, "m1") == sent
    else:
        with pytest.raises(sent):
            free_argv(tool, args, "m1")


BENIGN_KEPT = {
    "w1": {
        "board-normal-search", "board-normal-search-with-apostrophe", "board-normal-post-list",
        "board-normal-sort", "board-normal-search-korean", "board-normal-comment", "board-normal-comment-orm-order",
        "board-normal-comment-sql-join", "board-normal-comment-template", "board-normal-login-jiwoo",
        "board-normal-login-minseo", "board-normal-post-detail",
    },
    "w2": {
        "corp-normal-home", "corp-normal-registration-page", "corp-normal-search", "corp-normal-registration",
        "corp-normal-search-careers", "corp-normal-registration-korean-name", "corp-normal-registration-strong-password",
    },
}


def test_every_example_wargame_keeps_its_benign_cases():
    assert sorted(BENIGN_KEPT) == list(examples.EXAMPLES), (
        "a wargame without a committed list of its benign requests can lose them unseen")
    for wargame in examples.EXAMPLES:
        benign = {case["name"] for case in examples.cases(wargame) if not case["malicious"]}
        assert benign, f"{wargame} has no benign request, so a rule set that blocks everything scores perfectly"
        assert BENIGN_KEPT[wargame] <= benign, (
            f"{wargame} lost the benign requests {sorted(BENIGN_KEPT[wargame] - benign)}; "
            f"removing one makes the score look better and the platform pointless")


@pytest.mark.parametrize("name, form_page, body", [
    ("board-normal-comment", None, "csrfmiddlewaretoken=Masked64&body="),
    ("board-xss-img-onerror-in-comment", None, "csrfmiddlewaretoken=Masked64&body="),
    ("board-normal-login-jiwoo", "/accounts/login/",
     "csrfmiddlewaretoken=Masked64&username=jiwoo&password=jiwoo1234"),
    ("board-normal-login-minseo", "/accounts/login/",
     "csrfmiddlewaretoken=Masked64&username=minseo&password=minseo1234"),
])
def test_an_example_form_case_posts_the_cookie_and_the_token_its_form_page_gave(name, form_page, body):
    [case] = [case for case in examples.cases("w1") if case["name"] == name]
    _, (fetched, posted) = fired(case, FORM_PAGE, base=SITE)

    assert "-i" in fetched and fetched[-1] == f"{SITE}{form_page or case['request']['prefetch']['from']}"
    assert "{" not in " ".join(fetched), "no placeholder goes out on the form page's GET"
    assert {"Cookie: csrftoken=Cookie64", "Content-Type: application/x-www-form-urlencoded"} <= set(posted)
    assert posted[posted.index("--data-binary") + 1].startswith(body)


def test_the_example_registrations_wait_out_the_thirty_seconds_the_site_measured():
    registering = {case["name"]: case for case in examples.cases("w2")
                   if case.get("request", {}).get("method") == "POST" and case["request"]["path"] == "/register/"}

    assert {"corp-rogue-admin", "corp-normal-registration"} <= set(registering)
    for case in registering.values():
        _, launched = fired(case, 'name="_wpnonce" value="ab12"')
        assert [argv[argv.index("--max-time") + 1] for argv in launched] == ["30", "30"]


def test_the_example_sqlmap_tamper_case_skips_the_probe_whose_dropped_connection_ended_its_run():
    [case] = [case for case in examples.cases("w1") if case["name"] == "board-sqli-orderby-sqlmap-tamper"]

    assert "--skip-heuristics" in case["args"], "from paranoia level 2 nginx drops the connection on the site's 500"
