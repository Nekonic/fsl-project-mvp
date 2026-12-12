from pathlib import Path
from types import SimpleNamespace

import pytest

from training.attack import cases as harness
from tests import examples
from training.attack.cases import build_request
from training.attack.tools import status


def _launcher(exit_code=0, output="200"):
    calls = []

    def launch(argv, timeout=None):
        calls.append(argv)
        return SimpleNamespace(exit_code=exit_code, output=output)

    return launch, calls

BASE = "http://localhost:8080"

def test_build_request_omits_marker_for_window_cases():
    case = {
        "case_id": "abc",
        "correlation": "window",
        "request": {"method": "GET", "path": "/"},
    }

    prepared = build_request(case, BASE)

    assert "X-Request-ID" not in prepared.headers

def test_default_cases_file_has_both_labels_known_correlations_and_unique_names():
    cases = examples.cases("w1")
    names = [c["name"] for c in cases]

    assert any(c["malicious"] for c in cases), "no attack cases"
    assert any(not c["malicious"] for c in cases), (
        "no benign cases: without scoring false positives, a block-everything rule wins"
    )
    assert {c["correlation"] for c in cases} <= {"marker", "window"}
    assert len(names) == len(set(names))

def test_default_cases_survive_request_preparation():
    from training.attack.cases import check_path_preserved
    from training.attack.tools import is_tool_case

    for case in examples.cases("w1"):
        if is_tool_case(case):
            continue
        case = dict(case, case_id="probe")
        prepared = build_request(dict(case, case_id="probe"), BASE)
        check_path_preserved(case["request"]["path"], prepared.url)

def test_fire_refuses_to_send_a_case_whose_path_was_altered(monkeypatch):
    launch, launched = _launcher()

    class Prepared:
        url = "https://w1.range.fsl.aps.or.kr/y"
        method = "GET"
        headers: dict = {}
        body = None

    monkeypatch.setattr(harness, "build_request", lambda case, base, marker=None: Prepared())
    case = {
        "case_id": "c", "name": "n", "correlation": "marker",
        "request": {"method": "GET", "path": "/x/../y"},
    }

    with pytest.raises(harness.CaseRequestAltered):
        harness.fire(case, launch, BASE)
    assert launched == [], "a case whose path changed must never reach the attacker box"


def test_fire_launches_an_http_case_as_curl_on_the_attacker_box():
    launch, launched = _launcher()
    case = {
        "case_id": "abc", "name": "board-sqli-search", "correlation": "marker",
        "request": {"method": "GET", "path": "/search/", "params": {"q": "' OR 1=1--"}},
    }

    harness.fire(case, launch, "http://10.9.0.5")

    assert len(launched) == 1, "an HTTP case must fire through the attacker-box launcher"
    argv = launched[0]
    assert argv[0] == "curl"
    assert "--path-as-is" in argv
    assert "X-Request-ID: abc" in argv, "the marker the proxy labels the request by must be sent"
    assert argv[-1] == build_request(case, "http://10.9.0.5").url, (
        "curl is sent exactly the prepared path to the in-range tool target, unaltered"
    )


@pytest.mark.parametrize("exit_code, output, request_", [
    (7, "curl: (7) Failed to connect", {"method": "GET", "path": "/search/"}),
    (0, "no token on this page", {"method": "GET", "path": "/a",
                                  "prefetch": {"from": "/form", "pattern": r'"nonce":"([a-f0-9]+)"'}}),
])
def test_fire_raises_when_the_request_never_reaches_the_target_as_the_case_built_it(exit_code, output, request_):
    launch, _ = _launcher(exit_code=exit_code, output=output)
    case = {"case_id": "c", "name": "n", "correlation": "marker", "request": request_}

    with pytest.raises(harness.ToolUnavailable):
        harness.fire(case, launch, "http://10.9.0.5")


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


def test_the_comment_cases_post_the_form_with_the_cookie_and_the_token_the_form_page_gave():
    page = ("HTTP/1.1 200 OK\r\nSet-Cookie: csrftoken=Cookie64; Path=/; SameSite=Lax\r\n\r\n"
            '<form method="post"><input type="hidden" name="csrfmiddlewaretoken" value="Masked64"></form>')
    cases = {case["name"]: case for case in examples.cases("w1")}
    for name in ("board-xss-img-onerror-in-comment", "board-normal-comment"):
        launch, launched = _launcher(output=page)
        harness.fire(dict(cases[name], case_id="c"), launch, "https://w1.range.fsl.aps.or.kr")

        fetched, posted = launched
        form_page = "https://w1.range.fsl.aps.or.kr" + cases[name]["request"]["prefetch"]["from"]
        assert "-i" in fetched and fetched[-1] == form_page, "the form page's Set-Cookie is read"
        assert not [part for part in fetched if "{" in part], "no placeholder goes out on the form page's GET"
        assert "Cookie: csrftoken=Cookie64" in posted
        body = posted[posted.index("--data-binary") + 1]
        assert body.startswith("csrfmiddlewaretoken=Masked64&body="), (
            "the board refuses a comment without the form's CSRF token 403, so the attack would never land")
        assert "Content-Type: application/x-www-form-urlencoded" in posted, "the comment view reads request.POST"


def test_an_api_send_carries_the_marker_the_platform_chose_not_the_case_id():
    case = {"case_id": "abc", "correlation": "window", "request": {"method": "GET", "path": "/"}}

    assert build_request(case, BASE, marker="action-17").headers["X-Request-ID"] == "action-17"


def test_a_fired_case_carries_the_marker_the_platform_chose_on_http_and_on_tools():
    launch, launched = _launcher()
    http = {"case_id": "abc", "name": "n", "correlation": "window", "request": {"method": "GET", "path": "/"}}
    tool = {"case_id": "abc", "name": "t", "tool": "sqlmap", "args": ["-u", "{target}/"]}

    harness.fire(http, launch, BASE, marker="action-9")
    harness.fire(tool, launch, BASE, marker="action-10")

    assert "X-Request-ID: action-9" in launched[0]
    assert "--headers=X-Request-ID: action-10" in launched[1]
    assert http["case_id"] == "abc" and tool["case_id"] == "abc"


def test_the_prefetch_get_carries_the_action_marker_so_it_is_not_a_free_action():
    launch, launched = _launcher(output='"nonce":"ab12"')
    case = {"case_id": "c", "name": "n", "correlation": "marker",
            "request": {"method": "POST", "path": "/a", "data": {"t": "{nonce}"},
                        "prefetch": {"from": "/form", "pattern": r'"nonce":"([a-f0-9]+)"'}}}

    harness.fire(case, launch, BASE, marker="action-11")

    prefetch, sent = launched
    assert prefetch[-1] == f"{BASE}/form"
    assert "X-Request-ID: action-11" in prefetch and "X-Request-ID: action-11" in sent


def test_a_case_whose_prefetch_the_waf_refuses_answers_with_the_refusal_so_the_case_is_recorded():
    launch, launched = _launcher(output="HTTP/1.1 403 Forbidden\r\n\r\n<html>403</html>")
    case = {"case_id": "c", "name": "n", "correlation": "marker",
            "request": {"method": "POST", "path": "/a", "data": {"t": "{nonce}"},
                        "prefetch": {"from": "/form", "pattern": r'"nonce":"([a-f0-9]+)"'}}}

    ran = harness.fire(case, launch, BASE, marker="action-12")

    assert len(launched) == 1, "the attack request is not sent after the WAF refused its form page"
    assert status(ran.output) == 403


TIMED_OUT = ("curl: (28) Operation timed out after 15002 milliseconds with 0 bytes received\n"
             "http_code=000 sent=412 seconds=15.002\n")


def test_a_case_whose_request_went_out_comes_back_even_when_its_answer_ran_out_of_time():
    calls = []

    def launch(argv, timeout=None):
        calls.append(argv)
        if len(calls) == 1:
            return SimpleNamespace(exit_code=0, output='name="_wpnonce" value="ab12"')
        return SimpleNamespace(exit_code=28, output=TIMED_OUT)

    case = {"case_id": "c", "name": "corp-rogue-admin", "correlation": "marker",
            "request": {"method": "POST", "path": "/register/", "data": {"_wpnonce": "{nonce}"},
                        "prefetch": {"from": "/register/", "pattern": 'name="_wpnonce" value="([a-f0-9]+)"'}}}

    ran = harness.fire(case, launch, BASE, marker="action-13")

    assert "X-Request-ID: action-13" in calls[1], "the marker went out with the request, so the action ties to it"
    assert (ran.exit_code, status(ran.output)) == (28, 0)


def test_the_case_runner_asks_curl_how_much_of_the_request_went_out():
    launch, launched = _launcher(exit_code=7, output="curl: (7) Failed to connect\nhttp_code=000 sent=0 seconds=0.001\n")
    case = {"case_id": "c", "name": "n", "correlation": "marker", "request": {"method": "GET", "path": "/search/"}}

    with pytest.raises(harness.ToolUnavailable):
        harness.fire(case, launch, "http://10.9.0.5")
    written = launched[0][launched[0].index("-w") + 1]
    assert "sent=%{size_request}" in written and "seconds=%{time_total}" in written


def test_a_case_s_own_time_limit_reaches_curl_on_the_form_page_and_on_the_request():
    launch, launched = _launcher(output='name="_wpnonce" value="ab12"\nhttp_code=302 sent=412 seconds=2.1\n')
    case = {"case_id": "c", "name": "n", "correlation": "marker", "timeout": 30,
            "request": {"method": "POST", "path": "/register/", "data": {"_wpnonce": "{nonce}"},
                        "prefetch": {"from": "/register/", "pattern": 'name="_wpnonce" value="([a-f0-9]+)"'}}}

    harness.fire(case, launch, BASE)

    assert [argv[argv.index("--max-time") + 1] for argv in launched] == ["30", "30"]
    assert harness.request_timeout({"request": {}}) == harness.REQUEST_TIMEOUT


def test_corp_s_registration_cases_wait_out_a_registration_the_site_measured():
    cases = {case["name"]: case for case in examples.cases("w2")}
    registering = sorted(name for name, case in cases.items()
                         if case.get("request", {}).get("method") == "POST"
                         and case["request"]["path"] == "/register/")

    assert "corp-rogue-admin" in registering and "corp-normal-registration" in registering
    assert {name: harness.request_timeout(cases[name]) for name in registering} == {name: 30.0 for name in registering}


def test_the_sign_in_cases_post_the_login_form_with_the_cookie_the_token_and_the_customer_s_account():
    page = ("HTTP/1.1 200 OK\r\nSet-Cookie: csrftoken=Cookie64; Path=/; SameSite=Lax\r\n\r\n"
            '<form method="post"><input type="hidden" name="csrfmiddlewaretoken" value="Masked64"></form>')
    cases = {case["name"]: case for case in examples.cases("w1")}
    for name, account in (("board-normal-login-jiwoo", "jiwoo"), ("board-normal-login-minseo", "minseo")):
        launch, launched = _launcher(output=page)
        harness.fire(dict(cases[name], case_id="c"), launch, "https://w1.range.fsl.aps.or.kr")

        fetched, posted = launched
        assert fetched[-1] == "https://w1.range.fsl.aps.or.kr/accounts/login/"
        assert posted[-1] == "https://w1.range.fsl.aps.or.kr/accounts/login/" and "POST" in posted
        assert "Cookie: csrftoken=Cookie64" in posted
        body = posted[posted.index("--data-binary") + 1]
        assert body == f"csrfmiddlewaretoken=Masked64&username={account}&password={account}1234"
        assert cases[name]["malicious"] is False and "expect" not in cases[name]


@pytest.mark.parametrize("request_, sent", [
    ({"method": "GET", "path": "/static/admin/%2e%2e%2f%2e%2e%2fetc/passwd"},
     "http://10.9.0.5/static/admin/%2e%2e%2f%2e%2e%2fetc/passwd"),
    ({"method": "GET", "path": "/search/?q=%55NION%20SELECT"}, "http://10.9.0.5/search/?q=%55NION%20SELECT"),
    ({"method": "GET", "path": "/search/?q=%55NION", "params": {"page": "2"}},
     "http://10.9.0.5/search/?q=%55NION&page=2"),
    ({"method": "GET", "path": "/x/../y"}, "http://10.9.0.5/x/../y"),
    ({"method": "GET", "path": "/검색 결과"}, "http://10.9.0.5/%EA%B2%80%EC%83%89%20%EA%B2%B0%EA%B3%BC"),
])
def test_an_http_case_goes_out_with_its_path_exactly_as_written(request_, sent):
    launch, launched = _launcher()

    harness.fire({"case_id": "c", "name": "n", "correlation": "marker", "request": request_}, launch,
                 "http://10.9.0.5")

    assert launched[0][-1] == sent


def test_a_decoded_escape_in_the_sent_path_is_an_altered_path():
    with pytest.raises(harness.CaseRequestAltered):
        harness.check_path_preserved("/static/admin/%2e%2e%2fetc/passwd",
                                     "http://10.9.0.5/static/admin/..%2Fetc/passwd")
    harness.check_path_preserved("/static/admin/%2e%2e%2fetc/passwd", "http://10.9.0.5/static/admin/%2E%2E%2Fetc/passwd")
