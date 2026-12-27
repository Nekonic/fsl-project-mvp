import ipaddress
import itertools
import json
import re
import urllib.parse
from pathlib import Path

import pytest
from django.urls import resolve

from cr import errors
from tests import nginx_container
from training.round import views

PLATFORM = Path(__file__).resolve().parents[1]
SITE = "w1.range.fsl.aps.or.kr"
SPACE = "/kibana/s/soc-logs-1"
BUNDLES = "/kibana/0baf8aa34687/bundles/plugin/discover/1.0.0"
LENS = "/kibana/0baf8aa34687/bundles/plugin/lens/1.0.0/"
STOPS_REFRESHING = "return e!==R.LOADING&&e!==R.PARTIAL}"
SIDES = {"attack": 7691, "defence": 7692, "ids": 7693}
REFUSED = {21: errors.Conflict(code="round_closed"), 22: errors.Conflict(code="round_not_started"),
           23: errors.NotFound(code="unknown_round"), 24: errors.NotAPlayer()}
ECHO = "\\n".join(f"{name}=${variable}" for name, variable in {
    "port": "server_port", "method": "request_method", "uri": "request_uri", "address": "http_x_forwarded_for",
    "scheme": "http_x_forwarded_proto", "cookie": "http_cookie", "kibana": "http_x_kibana_uri",
    "upgrade": "http_upgrade"}.items())
BEHIND = f"""pid /tmp/behind.pid;
events {{}}
http {{
    access_log off;
    map $uri $refusal {{
        {" ".join(f"~/rounds/{number}/ {refusal.code};" for number, refusal in REFUSED.items())}
    }}
    server {{
        listen 127.0.0.1:8001;
        default_type text/plain;
        add_header Set-Cookie "target=1";
        add_header X-Frame-Options DENY;
        add_header Cache-Control "no-store";
        location / {{ return 200 "{ECHO}"; }}
        location = /api/me/ {{
            if ($cookie_cr_session = "") {{ return 401; }}
            return 200 "{ECHO}";
        }}
        location ~ ^/api/rounds/(\\d+)/terminal-auth/(\\w+)/$ {{
            add_header {views.REFUSAL_HEADER} $refusal always;
            if ($cookie_cr_session = "") {{ return 401; }}
            if ($cookie_cr_session = "$2-of-$1") {{ return 204; }}
            {" ".join(f"if ($refusal = {one.code}) {{ return {one.status}; }}" for one in REFUSED.values())}
            return 500;
        }}
        location ~ /stream/$ {{ limit_rate 500; root /given; try_files /slow-stream =404; }}
        location ~ /slow-file$ {{ add_header X-Accel-Buffering no; limit_rate 500; root /given; try_files /slow-stream =404; }}
        location ~ /linked$ {{
            default_type text/html;
            return 200 '<a href="/a"></a><img src="/b"><form action="/c"></form><a href="https://{SITE}/d"></a><input value="https://{SITE}/e"><style>src:url(/f.woff2)</style>';
        }}
        location ~ /moved$ {{ return 302 https://{SITE}/after/; }}
    }}
    server {{
        listen 5601;
        default_type application/javascript;
        listen 127.0.0.1:7691;
        listen 127.0.0.1:7692;
        listen 127.0.0.1:7693;
        location / {{ return 200 "{ECHO}"; }}
        location = {SPACE}/bootstrap.js {{ return 200 '{{"discover":"{BUNDLES}/","lens":"{LENS}"}}["{BUNDLES}/a.js"]\\n{ECHO}'; }}
        location = {BUNDLES}/discover.chunk.153.js {{ return 200 '{STOPS_REFRESHING}\\n{ECHO}'; }}
    }}
}}
"""
START = """mkdir -p /app /data/acme/.well-known/acme-challenge
cp /given/nginx.conf /app/nginx.conf
cp -r /given/front /srv/front
echo challenge > /data/acme/.well-known/acme-challenge/token
sh /given/nginx-proxies.sh /tmp
sh /given/nginx-tls.sh > /tmp/nginx-tls.conf
: > /tmp/nginx-platform-addresses.conf
nginx -c /given/behind.conf
exec nginx -c /app/nginx.conf -g 'daemon off;'
"""
learners = (f"198.51.{one}.{two}" for one in range(1, 255) for two in range(1, 255))


@pytest.fixture(scope="module")
def front(tmp_path_factory):
    files = {name: (PLATFORM / name).read_text() for name in ("nginx.conf", "nginx-proxies.sh", "nginx-tls.sh")}
    files |= {"behind.conf": BEHIND, "slow-stream": "x" * 20000, "front/index.html": "the console", "front/assets/app.js": "x" * 2000}
    with nginx_container.running(tmp_path_factory.mktemp("front"), files, START, [8000, 80], alias="kibana",
                                 environment=lambda gateway: {"CR_TRUSTED_PROXIES": gateway}) as served:
        yield served


@pytest.fixture
def browse(front):
    address = next(learners)

    def asked(path, method="GET", session="learner", **headers):
        cookie = {"Cookie": f"theme=dark; cr_session={session}"} if session else {}
        answer = front.read(path, method, **{"X_Forwarded_For": address, "X_Forwarded_Proto": "https", **cookie, **headers})
        answer.text = answer.body.decode(errors="replace")
        answer.reached = dict(line.partition("=")[::2] for line in answer.text.splitlines() if "=" in line)
        return answer

    asked.address = address
    return asked


def where(answer):
    reached = answer.reached
    return (int(reached["port"]), reached["uri"]) if "port" in reached else (answer.status, answer.headers["Location"])


@pytest.mark.parametrize("side", SIDES)
def test_a_player_s_terminal_reaches_the_shell_of_its_own_round_and_side(browse, side):
    for rest in ("", "ws", "token"):
        answer = browse(f"/vm-terminal/{side}/7/{rest}?arg=5&arg=8", session=f"{side}-of-7", Connection="Upgrade",
                        Upgrade="websocket")

        assert where(answer) == (SIDES[side], f"/vm-terminal/{side}/{rest}?arg=7")
        assert answer.reached["upgrade"] == "websocket"
    others = {"attack": "defence", "defence": "ids", "ids": "attack"}
    for path in (f"/vm-terminal/{side}/8/ws", f"/vm-terminal/{others[side]}/7/ws"):
        assert browse(path, session=f"{side}-of-7").status == 503


@pytest.mark.parametrize("raw", [
    "/vm-terminal/defence/7/../../attack/5/ws", "/vm-terminal/attack/7/../5/ws", "/vm-terminal/attack/%35/ws",
    "/vm-terminal//attack/5/ws", "/vm-terminal/attack/7/./../5/token", "/vm-terminal/attack/7%2f..%2f5/ws",
    "/vm-terminal/ids/7/%2e%2e/%2e%2e/attack/5/ws", "/vm-terminal/attack/x/", "/vm-terminal/attack/5",
])
def test_a_path_written_to_check_one_seat_and_open_another_opens_no_shell(browse, raw):
    for session in ("attack-of-7", "defence-of-7", "ids-of-7"):
        assert "port" not in browse(raw, session=session).reached


@pytest.mark.parametrize("side", SIDES)
def test_a_refused_terminal_answers_in_the_api_s_status_and_error_shape(browse, side):
    for number, refusal in {**REFUSED, 25: errors.Unavailable()}.items():
        answer = browse(f"/vm-terminal/{side}/{number}/ws")
        assert (answer.status, json.loads(answer.body)) == (refusal.status, refusal.shown())

    assert where(browse(f"/vm-terminal/{side}/7/", session="")) == (302, f"/login/?next=/vm-terminal/{side}/7/")


@pytest.mark.parametrize("path,view", [
    ("/api/me/", "Me"), ("/api/auth/login/", "Login"), ("/api/auth/password/", "PasswordChange"),
    ("/api/auth/signup/", "SignUp"), ("/api/rounds/7/", "RoundDetail"),
    (f"/site/7/{SITE}/posts/?q=%27a", "SiteProxy"), ("/kibana/s/soc-logs-1/api/x", "KibanaGate"),
])
def test_django_is_told_the_learner_s_address_and_scheme_whatever_the_client_claims(front, browse, path, view):
    reached = browse(path).reached
    assert (reached["address"], reached["scheme"], reached["port"]) == (browse.address, "https", "8001")
    assert resolve(urllib.parse.urlsplit(reached["uri"]).path).func.view_class.__name__ == view

    claimed = nginx_container.docker(
        "exec", front.name, "curl", "-s", "-H", "X-Forwarded-For: 203.0.113.9", "-H", "X-Forwarded-Proto: https",
        "-H", "Cookie: cr_session=learner", f"http://127.0.0.1:8000{path}")
    assert "address=127.0.0.1\nscheme=http\n" in claimed


@pytest.mark.parametrize("path", ["/player-terminal", "/signed-in", f"/site-proxy/7/{SITE}/", "/kibana-gate/",
                                  "/terminal-shell/"])
def test_a_route_only_nginx_may_ask_is_not_found_from_outside(browse, path):
    answer = browse(path)

    assert answer.status == 404 and answer.reached == {}


TOO_MANY = {"errors": [{"path": "", "code": "too_many"}]}


INTERFACES = ("0:0:0:1", "1:0:0:1", "1:2:3:4", "0:1:0:1", "1:0:1:0", "abcd:0:0:0", "0:0:1:0")


@pytest.mark.parametrize("path,network", [
    *((path, network) for path in ("/api/auth/login/", "/api/auth/signup/") for network in ("", "2001:db8:1:2")),
    ("/api/auth/password/", ""), ("/api/auth/login/", "2001:db8:0:0"), ("/api/auth/login/", "2001:0:0:5"),
    ("/api/auth/login/", "2001:0:1:0"), ("/api/auth/login/", "2001:db8:0:1"), ("/api/auth/login/", "fe80:0:0:0"),
])
def test_a_club_meeting_signs_up_and_in_at_once_from_one_address_or_ipv6_network_which_is_limited_past_it(browse, path, network):
    taken = 41
    named = [str(ipaddress.ip_address(f"{network}:{one}")) for one in INTERFACES] if network else [browse.address]
    addresses = [address for _, address in zip(range(taken + 1), itertools.cycle(named))]
    neighbour = f"{network[:-1]}9::1" if network else next(learners)

    answers = [browse(path, "POST", X_Forwarded_For=address) for address in addresses]

    assert [answer.status for answer in answers] == [200] * taken + [429]
    assert json.loads(answers[-1].body) == TOO_MANY and "too_many" in errors.CODES
    assert browse(path, "POST", X_Forwarded_For=neighbour).status == 200


def test_two_agents_at_one_address_are_limited_each_by_its_own_token(browse):
    flooded = [browse("/api/me/", session="", Authorization="Bearer one").status for _ in range(120)]

    assert flooded[:40] == [401] * 40 and 429 in flooded
    assert browse("/api/me/", session="", Authorization="Bearer two").status == 401
    assert browse("/api/me/").status == 200


@pytest.mark.parametrize("path", ["/api/problems/", "/api/wargames/"])
def test_a_visitor_that_makes_up_a_session_each_time_is_limited_by_its_address_on_the_main_page_s_lists(browse, path):
    flooded = [browse(path, session=f"made-up-{one}").status for one in range(200)]

    assert flooded[:40] == [200] * 40 and 429 in flooded
    assert browse(path, X_Forwarded_For=next(learners)).status == 200


@pytest.mark.parametrize("path,view", [
    ("/api/rounds/7/events/stream/", "RoundEventStream"), ("/api/allocations/7/stream/", "AllocationStream"),
    ("/api/staff/range/stream/", "StaffRangeStream"), ("/api/rounds/stream/", "RoundsStream"),
])
def test_a_stream_arrives_as_it_is_written_and_one_client_holds_ten_open(front, browse, path, view):
    held = [front.ask(path, X_Forwarded_For=browse.address, Cookie=f"cr_session={view}") for _ in range(11)]
    try:
        assert [one.answer.read(1) for one in held[:10]] == [b"x"] * 10
        assert held[10].status == 429 and json.loads(held[10].answer.read()) == TOO_MANY
    finally:
        for one in held:
            one.connection.close()
    assert resolve(path).func.view_class.__name__ == view


def test_a_site_page_with_twenty_files_opens_beside_ten_held_streams(front, browse):
    asked = {"X_Forwarded_For": browse.address, "Cookie": "cr_session=learner"}
    held = [front.ask(path, **asked) for path in ["/api/rounds/7/events/stream/"] * 10 + [f"/site/7/{SITE}/slow-file"] * 20]
    try:
        assert [one.status for one in held] == [200] * 30
    finally:
        for one in held:
            one.connection.close()


def test_the_site_pane_sends_the_path_as_typed_with_no_cookie_but_the_session_s(browse):
    answer = browse(f"/site/7/{SITE}/posts//1/%2e%2e/?q=%27a")

    assert answer.reached["uri"] == f"/site-proxy/7/{SITE}/posts//1/%2e%2e/?q=%27a"
    assert answer.reached["cookie"] == "cr_session=learner"
    assert answer.headers["Set-Cookie"] is None and answer.headers["X-Frame-Options"] is None


def test_the_site_pane_s_links_and_redirects_stay_in_the_pane(browse):
    pane = f"/site/7/{SITE}"

    assert browse(f"{pane}/linked").text == (
        f'<a href="{pane}/a"></a><img src="{pane}/b"><form action="{pane}/c"></form><a href="{pane}/d"></a>'
        f'<input value="https://{SITE}/e"><style>src:url({pane}/f.woff2)</style>')
    assert where(browse(f"{pane}/moved")) == (302, f"{pane}/after/")


@pytest.mark.parametrize("path", [f"/site/7/{SITE}/posts/?q=1", "/kibana/s/soc-logs-1/app/discover", "/kibana/bundles/a.js"])
def test_a_signed_out_learner_goes_to_the_sign_in_and_back_though_another_at_the_address_is_signed_in(browse, path):
    assert "port" in browse(path).reached

    assert where(browse(path, session="")) == (302, f"/login/?next={path}")


@pytest.mark.parametrize("path", [
    f"{SPACE}/app/discover?_g=(time:(from:'2026-11-16T07:49:59%2B00:00'))", f"{SPACE}/bootstrap.js", f"{SPACE}/",
    "/kibana/8aa0b59da12c/bundles/plugin/discover/8.19.26/discover.plugin.js",
])
def test_a_kibana_page_or_bundle_is_read_from_kibana(browse, path):
    assert where(browse(path)) == (5601, path)


@pytest.mark.parametrize("path", [
    f"{SPACE}/internal/search/ese", f"{SPACE}/api/console/proxy", f"{SPACE}/API/console/proxy",
    "/kibana/S/soc-logs-1/internal/search/es", "/kibana/app/discover", "/kibana/spaces/space_selector",
    "/kibana/api/saved_objects/_find", "/kibana/internal/kibana/settings", "/kibana/s/default",
    "/kibana/s/default/app/discover", f"{SPACE}/s/soc-logs-2/internal/search/ese", f"{SPACE}/api/spaces/space/soc-logs-2",
    f"{SPACE}/app/%2e%2e/internal/search/es", f"{SPACE}/app/x/../../internal/search/es", f"{SPACE}/app/a/..%2finternal",
    f"{SPACE}/app\\..\\internal", f"{SPACE}/app/discover?namespaces=*", f"{SPACE}/bootstrap.js?a=1&namespaces=*",
])
def test_a_kibana_call_or_a_way_out_of_the_space_goes_to_the_platform_s_gate_as_it_was_typed(browse, path):
    answer = browse(path)

    assert where(answer) == (8001, "/kibana-gate/") and answer.reached["kibana"] == path


def test_kibana_s_list_goes_on_refreshing_after_a_search_pressed_as_a_refresh_was_due(browse):
    changed = BUNDLES.replace("/discover/", "/discover-refreshes/")
    listed, chunk = browse(f"{SPACE}/bootstrap.js", If_None_Match='"kept"'), browse(f"{changed}/discover.chunk.153.js")

    assert listed.text.startswith(f'{{"discover":"{changed}/","lens":"{LENS}"}}["{changed}/a.js"]')
    assert chunk.text.startswith("return e!==R.LOADING&&e!==R.PARTIAL||(D&&D(),!1)}") and where(chunk) == (5601, f"{BUNDLES}/discover.chunk.153.js")
    assert "image: docker.elastic.co/kibana/kibana:8.19.26\n" in (PLATFORM.parent / "compose.yaml").read_text()


def test_the_space_list_holds_the_current_space_alone_and_a_write_to_it_goes_to_the_gate(browse):
    assert [space["id"] for space in json.loads(browse(f"{SPACE}/api/spaces/space").body)] == ["soc-logs-1"]
    assert where(browse(f"{SPACE}/api/spaces/space", "POST")) == (8001, "/kibana-gate/")


@pytest.mark.parametrize("app", ["management/data/index_management", "dev_tools", "home", "observability/overview",
                                 "security", "kibana_overview"])
def test_a_kibana_administration_page_sends_the_learner_back_to_discover(browse, app):
    assert where(browse(f"{SPACE}/app/{app}")) == (302, f"{SPACE}/app/discover")


def test_the_console_answers_every_page_and_an_asset_that_is_gone_is_not_found(browse):
    asset = browse("/assets/app.js", Accept_Encoding="gzip")

    assert [browse(path).text for path in ("/", "/play/7", "/staff/range")] == ["the console"] * 3
    assert asset.headers["Content-Encoding"] == "gzip" and "immutable" in asset.headers["Cache-Control"]
    assert browse("/assets/app.js").text == "x" * 2000
    assert browse("/assets/before-the-deploy.js").status == 404


@pytest.mark.parametrize("path,cache,policy", [
    ("/", "no-cache, no-transform", "frame-ancestors 'self'"),
    ("/assets/app.js", "public, max-age=31536000, immutable, no-transform", "frame-ancestors 'self'"),
    ("/api/me/", "no-store, no-transform", "frame-ancestors 'self'"),
    (f"/site/7/{SITE}/", "no-store, no-transform",
     "sandbox allow-forms allow-same-origin; script-src 'none'; object-src 'none'; base-uri 'none'"),
])
def test_every_answer_carries_the_security_headers_and_may_not_be_rewritten_on_the_way(browse, path, cache, policy):
    headers = browse(path).headers

    assert {name: headers.get_all(name) for name in (
        "Strict-Transport-Security", "X-Content-Type-Options", "Referrer-Policy", "Cache-Control",
        "Content-Security-Policy")} == {
        "Strict-Transport-Security": ["max-age=31536000"], "X-Content-Type-Options": ["nosniff"],
        "Referrer-Policy": ["same-origin"], "Cache-Control": [cache], "Content-Security-Policy": [policy]}


def test_port_80_answers_the_certificate_challenge_and_sends_the_rest_to_https(front):
    assert front.read("/.well-known/acme-challenge/token", port=80).body == b"challenge\n"
    sent = front.read("/play/7?x=1", port=80, Host="fsl.example")
    assert (sent.status, sent.headers["Location"]) == (301, "https://fsl.example/play/7?x=1")


def test_only_nginx_reaches_the_shells_and_django_the_shells_run_as_no_root_and_the_address_it_names_is_believed():
    lines = (PLATFORM / "entrypoint.sh").read_text().replace("\\\n", " ").splitlines()
    hosts = {"attack": "cr-kali", "defence": "cr-waf", "ids": "cr-infra"}
    for side, port in SIDES.items():
        [words] = [re.split(r"\s+", line.rstrip(" &")) for line in lines if f"-p {port} " in line]
        assert {"-O", "-a", "-W"} <= set(words) and words[:2] == ["gosu", "cr"]
        assert (words[words.index("-b") + 1], words[words.index("-i") + 1]) == (f"/vm-terminal/{side}", "127.0.0.1")
        assert words[-3:] == ["/app/vm-terminal.sh", hosts[side], side]
    [served] = [line for line in lines if "waitress-serve" in line]
    for option in ("--listen=127.0.0.1:8001", "--trusted-proxy=127.0.0.1", "--clear-untrusted-proxy-headers",
                   '--trusted-proxy-headers="x-forwarded-for x-forwarded-proto"'):
        assert option in served
