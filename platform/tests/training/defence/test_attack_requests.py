from datetime import timedelta

from training.defence import rules as service
from training.models import Action, Origin

ORIGIN = "5.188.10.10"


def logged(at, request, vhost="w1.range.fsl.aps.or.kr"):
    return {"@timestamp": at.isoformat(), "time": at.isoformat(), "event": {"module": "nginx_access"},
            "client_ip": ORIGIN, "status": 200, "vhost": vhost, "request": request}


def test_the_replay_list_carries_origin_requests_once_per_identical_line_without_a_body(board_round, es, at):
    Origin.objects.create(round=board_round, origin_id="o1", ip=ORIGIN, label="current")
    es.add("a1", logged(at, "GET /search/?q=%27+or+1%3D1-- HTTP/1.1"))
    es.add("a2", logged(at + timedelta(seconds=1), "GET /search/?q=%27+or+1%3D1-- HTTP/1.1"))
    es.add("a3", logged(at + timedelta(seconds=2), "POST /accounts/login/ HTTP/1.1"))

    replayed = service.attack_requests(board_round)

    assert replayed == [
        {"marker": "log:a1", "markers": ["log:a1", "log:a2"], "method": "GET", "host": "w1.range.fsl.aps.or.kr",
         "path": "/search/?q=%27+or+1%3D1--", "headers": {}, "body": None, "response": None, "body_missing": False},
        {"marker": "log:a3", "markers": ["log:a3"], "method": "POST", "host": "w1.range.fsl.aps.or.kr",
         "path": "/accounts/login/", "headers": {}, "body": None, "response": None, "body_missing": True}]


def test_an_origin_request_by_any_host_is_replayed_to_the_round_s_one_site(board_round, es, at):
    board_round.snapshot = {**board_round.snapshot, "wargame": {**board_round.snapshot["wargame"], "hosts": ["w2.range.fsl.aps.or.kr"]}}
    board_round.save(update_fields=["snapshot"])
    Origin.objects.create(round=board_round, origin_id="o1", ip=ORIGIN, label="current")
    es.add("a1", logged(at, "GET /wp-login.php HTTP/1.1", vhost="121.134.88.42"))
    es.add("a2", logged(at + timedelta(seconds=1), "GET /wp-login.php HTTP/1.1", vhost="w2.range.fsl.aps.or.kr"))
    es.add("a3", logged(at + timedelta(seconds=2), "GET /search/ HTTP/1.1", vhost="w1.range.fsl.aps.or.kr"))

    replayed = service.attack_requests(board_round)

    assert [(one["host"], one["path"], one["markers"]) for one in replayed] == [
        ("w2.range.fsl.aps.or.kr", "/wp-login.php", ["log:a1", "log:a2"]),
        ("w2.range.fsl.aps.or.kr", "/search/", ["log:a3"])]


def answered(at, request, marker="", status=200, upstream=True):
    return {**logged(at, request), "status": status, "request_id": marker,
            "upstream_time": "0.010" if upstream else "-"}


def test_an_action_limit_req_refused_live_is_left_out_of_the_replay_and_one_the_app_answered_is_not(
        board_round, defender, es, at):
    Origin.objects.create(round=board_round, origin_id="o1", ip=ORIGIN, label="current")
    for marker in ("m-limited", "m-app-429", "m-passed"):
        Action.objects.create(round=board_round, player=defender, kind="request", marker=marker,
                              correlation="marker", source_ip=ORIGIN, started=at, ended=at,
                              meta={"method": "GET", "path": f"/search/?q={marker}", "host": "w1.range.fsl.aps.or.kr"})
    es.add("l1", answered(at, "GET /search/?q=m-limited HTTP/1.1", "m-limited", status=429, upstream=False))
    es.add("l2", answered(at, "GET /search/?q=m-app-429 HTTP/1.1", "m-app-429", status=429))
    es.add("l3", answered(at, "GET /search/?q=m-passed HTTP/1.1", "m-passed"))

    replayed = service.attack_requests(board_round)

    assert [one["marker"] for one in replayed] == ["m-app-429", "m-passed"], (
        "the replay sends every request from one loopback address, so it cannot repeat the rate an origin "
        "sent at; an action limit_req refused live is no request a WAF version can be asked to refuse again")


def test_a_free_request_limit_req_refused_live_is_left_out_of_the_replay(board_round, es, at):
    Origin.objects.create(round=board_round, origin_id="o1", ip=ORIGIN, label="current")
    es.add("a1", answered(at, "GET /search/?q=1 HTTP/1.1", status=503, upstream=False))
    es.add("a2", answered(at + timedelta(seconds=1), "GET /search/?q=2 HTTP/1.1", status=503))

    replayed = service.attack_requests(board_round)

    assert [one["markers"] for one in replayed] == [["log:a2"]]
