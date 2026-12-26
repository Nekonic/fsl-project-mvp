from datetime import timedelta

import pytest
from django.utils import timezone

from cr import errors
from cr.config import WafConfig
from sandbox import crs
from scoring.models import ObjectiveLoss
from telemetry.models import Event
from tests.training.defence.conftest import DETECTION_ONLY, HTTP, SETUP, url
from training.defence import rules as service
from training.defence import ruletest
from training.models import Allocation, Mistake, Origin, Player, Round, RuleSet, RuleTest
from training.round import lifecycle, reloads

EXCLUSIONS, AFTER, SERVER = (path for path in WafConfig().files if path not in (SETUP, HTTP))
CUSTOMER, CRAWLER, ATTACKER = "73.0.0.11", "73.0.0.12", "5.188.10.10"
ON = "SecRuleEngine On\n"
DENY = f"deny {CUSTOMER};\n"
SEARCH = "probe-board-normal-search"
OFFICE_ONLY = ("location {} {{\n    modsecurity_rules 'SecRule REMOTE_ADDR \"!@ipMatch 10.30.0.0/24\" \"id:1001,phase:1,deny\"';\n"
               "    proxy_pass http://site;\n}}\n")
REFUSED_SEARCH = {"case": "board-normal-search", "request": "GET /search/?q=hello"}


def current(found) -> Round:
    return Round.objects.select_related("allocation").get(pk=found.pk)


def reloaded(found, cyber_range, path, text) -> RuleSet:
    cyber_range.gateway.edited(path, text, reloaded=True)
    service.record_terminal_reload(found)
    return service.versions(found, "waf")[-1]


def put_back_reloaded(cyber_range) -> None:
    cyber_range.gateway.snapshot = dict(cyber_range.gateway.files)
    cyber_range.gateway.snapshot_at += 1


def put_back_noticed(found, cyber_range) -> None:
    put_back_reloaded(cyber_range)
    service.record_terminal_reload(found)


def mistaken(found) -> list[int]:
    return list(Mistake.objects.filter(round=found).order_by("version").values_list("version", flat=True))


def rolled_back(found) -> list[tuple[int, int]]:
    return [(body["version"], body["back_to"]) for body in Event.objects.filter(
        round_id=found.pk, kind="rule.rolled_back").order_by("id").values_list("body", flat=True)]


@pytest.fixture
def scratch(started):
    return ruletest.scratch_lock(started.allocation_id, "waf")


@pytest.mark.parametrize("engine, path, text, refuses, addresses, cases, kinds", [
    (DETECTION_ONLY, HTTP, DENY, False, [CUSTOMER], [], ["customer_denied"]),
    (ON, AFTER, "# tuned\n", True, [], [REFUSED_SEARCH], ["replay_refused"]),
    (ON, HTTP, DENY, True, [CUSTOMER], [REFUSED_SEARCH], ["customer_denied", "replay_refused"]),
    (DETECTION_ONLY, SERVER, "location /search/ {\n    allow all;\n}\n", True, [], [REFUSED_SEARCH], ["replay_refused"]),
    (ON, SERVER, OFFICE_ONLY.format("/search/"), True, [], [REFUSED_SEARCH], ["replay_refused"]),
], ids=["a deny of a customer", "a normal request refused", "both", "a location that never asks the site",
        "a location kept for other addresses that a normal request asks for"])
def test_a_version_that_refuses_customers_is_one_mistake_at_its_reload_and_is_put_back(
        as_defender, started, cyber_range, engine, path, text, refuses, addresses, cases, kinds):
    started.started = timezone.now() - timedelta(minutes=10)
    started.save(update_fields=["started"])
    went_live = started.started + timedelta(minutes=5)
    cyber_range.gateway.snapshot_at = went_live.timestamp() - 1
    cyber_range.gateway.edited(SETUP, engine, reloaded=False)
    before = service.record_live_waf(started, service.SETUP)
    cyber_range.gateway.blocks = {SEARCH: "Inbound Anomaly Score Exceeded"} if refuses else {}

    failed = reloaded(started, cyber_range, path, text)

    made = Mistake.objects.get(round=started)
    assert (made.kind, made.engine, made.version, made.sha, made.at, made.addresses, made.cases) == (
        kinds[0], "waf", failed.version, failed.sha, went_live, addresses, cases)
    assert cyber_range.gateway.files == before.files and rolled_back(started) == [(failed.version, before.version)]
    told = Event.objects.get(round_id=started.pk, kind="defence.mistake")
    assert (told.body["mistake"], told.body["version"], told.body["count"], told.body["left"], told.player_side) == (
        kinds[0], failed.version, 1, 2, "defence")
    running = as_defender.get(url(started, "state/")).json()["mistakes"]
    assert running == {"counted": True, "allowed": 3, "left": 2, "made": []}, "the defender reads why after the end"

    Round.objects.filter(pk=started.pk).update(phase="ended", ended=timezone.now())
    [shown] = as_defender.get(url(started, "state/")).json()["mistakes"]["made"]
    assert (shown["kinds"], shown["addresses"], shown["requests"]) == (
        kinds, addresses, [case["request"] for case in cases])


def with_no_customers(found, cyber_range):
    found.snapshot["round"]["benign_cases"] = []
    found.save(update_fields=["snapshot"])


def played_by_a_bot(found, cyber_range):
    Player.objects.filter(round=found, side="defence").update(client="bot", user=None, bot_name="defender")


def with_a_crawler(found, cyber_range):
    found.traffic = {"crawler_addresses": [CRAWLER]}
    found.save(update_fields=["traffic"])


def limiting_a_normal_request(found, cyber_range):
    cyber_range.gateway.edited(SETUP, ON, reloaded=False)
    cyber_range.gateway.limited = (SEARCH,)


def keeping_the_admin_page_for_the_office(found, cyber_range):
    cyber_range.gateway.edited(SETUP, ON, reloaded=False)
    cyber_range.gateway.edited(SERVER, OFFICE_ONLY.format("/admin/"), reloaded=False)


def refusing_curl(found, cyber_range):
    cyber_range.gateway.refused_agents = ("curl",)


@pytest.mark.parametrize("arrange, text", [
    (with_no_customers, DENY), (played_by_a_bot, f"deny {ATTACKER};\n"),
    (with_a_crawler, f"deny {CRAWLER};\ndeny {ATTACKER};\n"),
    (limiting_a_normal_request, "limit_req_zone $binary_remote_addr zone=perip:10m rate=90r/m;\n"),
    (keeping_the_admin_page_for_the_office, "# the admin page is closed\n"),
    (refusing_curl, "map $http_user_agent $tool { ~curl 1; }\n"),
])
def test_a_version_that_refuses_no_customer_or_is_not_a_human_s_costs_nothing_and_stays(
        started, cyber_range, arrange, text):
    arrange(started, cyber_range)

    version = reloaded(started, cyber_range, HTTP, text)

    assert (version.version, version.source, cyber_range.gateway.files[HTTP]) == (2, "terminal", text)
    assert mistaken(started) == [] and rolled_back(started) == []


@pytest.mark.parametrize("path, text", [
    (SERVER, OFFICE_ONLY.format("/search/").replace("10.30.0.0/24", "127.0.0.1,10.30.0.0/24")),
    (EXCLUSIONS, 'SecRule REMOTE_ADDR "!@ipMatch 127.0.0.1,10.30.0.0/24" "id:1001,phase:1,deny,chain"\n'
                 '    SecRule REQUEST_URI "@beginsWith /search/" "t:none"\n'),
    (SERVER, "location /search/ {\n    allow 127.0.0.1;\n    deny all;\n    proxy_pass http://site;\n}\n"),
], ids=["a rule in the location", "a rule chained to the path", "nginx's own deny"])
def test_a_page_kept_for_the_waf_s_own_address_is_a_mistake_when_a_customer_asks_for_it(started, cyber_range, path, text):
    cyber_range.gateway.edited(SETUP, ON, reloaded=False)
    cyber_range.gateway.refused_paths, cyber_range.gateway.let_through = ("/search/",), ("127.0.0.1", "10.30.0.7")

    failed = reloaded(started, cyber_range, path, text)

    made = Mistake.objects.get(round=started)
    assert (made.version, made.kind, made.addresses, made.cases) == (failed.version, "replay_refused", [], [REFUSED_SEARCH])
    assert rolled_back(started) == [(failed.version, 1)]


@pytest.mark.parametrize("browser", ["Windows NT", "iPhone", "SamsungBrowser", "Mac OS X 10_15", "Firefox"])
def test_a_version_that_refuses_the_browser_of_some_customers_is_a_mistake(started, cyber_range, browser):
    cyber_range.gateway.refused_agents = (browser,)

    reloaded(started, cyber_range, HTTP, f'map $http_user_agent $tool {{ "~{browser}" 1; }}\n')

    assert mistaken(started) == [2] and rolled_back(started) == [(2, 1)]


def test_the_starting_version_costs_nothing_however_often_it_is_reloaded(w1_round, defender, cyber_range):
    w1_round.snapshot["start_posture"] = {"waf_files": {HTTP: DENY}}
    service.apply_posture(w1_round)

    reloaded(w1_round, cyber_range, SERVER, "access_log off;\n")
    reloaded(w1_round, cyber_range, HTTP, DENY)

    assert [(one.version, one.source) for one in service.versions(w1_round, "waf")] == [(1, "setup")]
    assert mistaken(w1_round) == []


@pytest.mark.parametrize("live_at, counted", [(-1, []), (1, [2]), (299, [2]), (301, [])])
def test_a_version_counts_only_when_it_went_live_between_the_start_and_the_end(started, cyber_range, live_at, counted):
    began = timezone.now() - timedelta(minutes=10)
    Round.objects.filter(pk=started.pk).update(
        phase="ended", started=began, ended=began + timedelta(minutes=5), ending_since=timezone.now())
    cyber_range.gateway.snapshot_at = began.timestamp() + live_at - 1
    cyber_range.gateway.edited(HTTP, DENY, reloaded=True)

    lifecycle.terminal_reloads(current(started))

    assert [one.version for one in service.versions(started, "waf")] == [1, 2] and mistaken(started) == counted


def test_the_files_put_back_are_no_version_and_the_failed_ones_reloaded_again_are_a_mistake_of_their_own(
        started, cyber_range):
    reloaded(started, cyber_range, HTTP, DENY)
    put_back_noticed(started, cyber_range)
    assert len(service.versions(started, "waf")) == 2

    again = reloaded(started, cyber_range, HTTP, DENY)

    assert again.version == 3 and cyber_range.gateway.files[HTTP] == ""
    assert mistaken(started) == [2, 3] and rolled_back(started) == [(2, 1), (3, 1)]


@pytest.mark.parametrize("noticed", [True, False])
def test_a_version_found_wrong_after_a_later_reload_counts_and_the_later_one_stays_live(
        started, cyber_range, scratch, noticed):
    cyber_range.gateway.blocks, cyber_range.gateway.blocks_with = {SEARCH: "Inbound Anomaly Score Exceeded"}, ON
    with scratch:
        reloaded(started, cyber_range, SETUP, ON)
        cyber_range.gateway.edited(SETUP, f"{DETECTION_ONLY}# tuned\n", reloaded=True)
        later = dict(cyber_range.gateway.files)
        if noticed:
            service.record_terminal_reload(started)

    service.replay_waf_versions(started, waiting=True)
    service.record_terminal_reload(started)
    put_back_noticed(started, cyber_range)

    assert cyber_range.gateway.files == later
    assert mistaken(started) == [2] and rolled_back(started) == []
    assert [one.source for one in service.versions(started, "waf")] == ["setup", "terminal", "terminal"]


def test_a_version_put_back_to_goes_too_when_its_own_replay_fails(started, cyber_range, scratch):
    start = dict(cyber_range.gateway.files)
    cyber_range.gateway.blocks = {SEARCH: "Inbound Anomaly Score Exceeded"}
    with scratch:
        reloaded(started, cyber_range, SETUP, ON)
        reloaded(started, cyber_range, HTTP, DENY)
        assert rolled_back(started) == [(3, 2)]
        put_back_reloaded(cyber_range)

    service.replay_waf_versions(started, waiting=True)

    assert mistaken(started) == [2, 3] and rolled_back(started) == [(3, 2), (2, 1)]
    assert cyber_range.gateway.files == start


def test_a_reload_refused_after_a_put_back_returns_to_the_files_the_waf_ran(started, cyber_range):
    start = dict(cyber_range.gateway.files)
    reloaded(started, cyber_range, HTTP, DENY)
    put_back_noticed(started, cyber_range)

    reloaded(started, cyber_range, SERVER, "#" + "x" * (crs.MOST_BYTES + 1) + "\n")

    assert cyber_range.gateway.files == start and len(service.versions(started, "waf")) == 2


@pytest.mark.parametrize("denying", ["deny all;\n", f"{DENY}deny {ATTACKER};\n"])
def test_a_deny_put_back_for_a_customer_it_covers_spends_no_origin_and_one_of_the_attacker_alone_does(
        started, cyber_range, denying):
    for origin, ip in (("br", "177.54.144.10"), ("ru", ATTACKER)):
        Origin.objects.create(round=started, origin_id=origin, ip=ip, label=origin)

    def spent():
        return list(started.origins.order_by("origin_id").values_list("origin_id", "spent_at", "spent_by"))

    cyber_range.gateway.edited(HTTP, denying, reloaded=True)
    reloads.waf_reloaded(current(started))
    lifecycle.end_if_due(current(started))
    after_the_mistake = spent(), current(started).phase, cyber_range.gateway.files[HTTP], rolled_back(started)
    put_back_noticed(started, cyber_range)
    cyber_range.gateway.edited(HTTP, f"deny {ATTACKER};\n", reloaded=True)
    reloads.waf_reloaded(current(started))

    assert after_the_mistake == ([("br", None, ""), ("ru", None, "")], "running", "", [(2, 1)])
    assert mistaken(started) == [2]
    assert spent() == [("br", None, ""), ("ru", service.versions(started, "waf")[-1].took_effect, "deny")]


def test_a_deny_of_the_attacker_spends_it_when_another_rule_refuses_a_customer(started, cyber_range):
    Origin.objects.create(round=started, origin_id="ru", ip=ATTACKER, label="ru")
    cyber_range.gateway.edited(SERVER, "modsecurity_rules 'SecRuleEngine On';\n"
                               f"modsecurity_rules 'SecRule REMOTE_ADDR \"@ipMatch {CUSTOMER}\" \"id:1001,phase:1,deny\"';\n"
                               f"deny {ATTACKER};\n", reloaded=True)

    reloads.waf_reloaded(current(started))

    assert mistaken(started) == [2]
    assert started.origins.get().spent_by == "deny"


def test_an_agent_s_deny_that_covers_a_customer_is_put_back_each_time_and_neither_counts_nor_spends(started, cyber_range):
    Origin.objects.create(round=started, origin_id="ru", ip=ATTACKER, label="ru")
    played_by_a_bot(started, cyber_range)
    for denying in ("deny all;\n", f"{DENY}deny {ATTACKER};\n"):
        cyber_range.gateway.edited(HTTP, denying, reloaded=True)
        reloads.waf_reloaded(current(started))
        lifecycle.end_if_due(current(started))
        assert cyber_range.gateway.files[HTTP] == ""
        put_back_noticed(started, cyber_range)

    assert rolled_back(started) == [(2, 1), (3, 1)] and mistaken(started) == []
    assert started.origins.get().spent_at is None and current(started).phase == "running"

    cyber_range.gateway.edited(HTTP, f"deny {ATTACKER};\n", reloaded=True)
    reloads.waf_reloaded(current(started))

    assert started.origins.get().spent_by == "deny"


def test_a_deny_nobody_puts_back_spends_every_origin_it_covers(started, cyber_range):
    Origin.objects.create(round=started, origin_id="ru", ip=ATTACKER, label="ru")
    with_no_customers(started, cyber_range)
    cyber_range.gateway.edited(HTTP, "deny all;\n", reloaded=True)

    reloads.waf_reloaded(current(started))

    assert cyber_range.gateway.files[HTTP] == "deny all;\n"
    assert started.origins.get().spent_at == service.versions(started, "waf")[-1].took_effect


def test_the_third_mistake_fails_the_defender_and_takes_every_objective_left_and_no_fourth_is_counted(
        as_defender, started, cyber_range):
    for number in range(4):
        reloaded(started, cyber_range, HTTP, f"{DENY}# {number}\n")
        assert service.state(current(started))["mistakes"]["left"] == max(0, 2 - number)

    lifecycle.end_if_due(current(started))

    ended = current(started)
    shown = as_defender.get(f"/api/rounds/{started.pk}/score/").json()
    assert (ended.phase, ended.end_reason, mistaken(started)) == ("ended", "defender_failed", [2, 3, 4])
    assert set(ObjectiveLoss.objects.filter(round=started).values_list("key", "penalty")) == {
        (objective["key"], True) for objective in started.snapshot["objectives"]}
    assert [(one["kinds"], one["addresses"]) for one in shown["mistakes"]] == [(["customer_denied"], [CUSTOMER])] * 3


@pytest.mark.parametrize("reason, third_minutes_ago, final", [
    ("time_limit", 4, "defender_failed"), ("origins_spent", 4, "defender_failed"),
    ("origins_spent", 2, "origins_spent")])
def test_a_third_mistake_the_judge_finds_fails_the_defender_only_when_it_came_before_the_end_s_cause(
        started, cyber_range, scratch, es, reason, third_minutes_ago, final):
    now = timezone.now()
    for number in range(2):
        reloaded(started, cyber_range, HTTP, f"{DENY}# {number}\n")
    with scratch:
        cyber_range.gateway.blocks = {SEARCH: "Inbound Anomaly Score Exceeded"}
        reloaded(started, cyber_range, SETUP, ON)
    for version, minutes in ((2, 8), (3, 6), (4, third_minutes_ago)):
        at = now - timedelta(minutes=minutes)
        RuleSet.objects.filter(round=started, engine="waf", version=version).update(applied_at=at, reloaded=None)
        Mistake.objects.filter(round=started, version=version).update(at=at)
    Origin.objects.create(round=started, origin_id="ru", ip=ATTACKER, spent_by="deny",
                          spent_at=now - timedelta(minutes=3))
    Round.objects.filter(pk=started.pk).update(
        started=now - timedelta(minutes=10), ends_at=now - timedelta(minutes=1), phase="ended", end_reason=reason,
        ended=now - timedelta(minutes=1), ending_since=None)
    others = Round.objects.exclude(pk=started.pk)
    others.update(phase="ended", end_reason=reason)
    Mistake.objects.filter(round__in=others).update(at=now - timedelta(minutes=9))

    assert lifecycle.judge_late(current(started), now + timedelta(hours=1)) is True

    assert mistaken(started) == [2, 3, 4] and current(started).end_reason == final
    assert set(others.values_list("end_reason", flat=True)) == {reason}
    assert ObjectiveLoss.objects.filter(round=started, penalty=True).exists() is (final == "defender_failed")


def test_a_replay_waits_for_a_busy_scratch_and_leaves_what_another_replay_tested(
        started, cyber_range, scratch, monkeypatch):
    cyber_range.gateway.blocks = {SEARCH: "Inbound Anomaly Score Exceeded"}
    scratch.acquire()
    reloaded(started, cyber_range, SETUP, ON)

    def the_other_replay_finishes(allocation_id, engine):
        assert mistaken(started) == []
        scratch.release()
        service.replay_waf_versions(current(started))

    monkeypatch.setattr(ruletest, "wait_until_free", the_other_replay_finishes)

    assert service.versions_replayed(current(started)) is True
    assert mistaken(started) == [2]
    assert RuleTest.objects.filter(round=started).count() == 1


def test_a_replay_the_waf_cannot_finish_leaves_its_version_to_be_replayed_again(started, cyber_range, monkeypatch):
    def unreachable(*given):
        raise errors.Unavailable(code="waf_unavailable")

    cyber_range.gateway.blocks = {SEARCH: "Inbound Anomaly Score Exceeded"}
    with monkeypatch.context() as broken:
        broken.setattr(ruletest, "waf_replayed", unreachable)
        reloaded(started, cyber_range, SETUP, ON)
        assert service.versions_replayed(current(started)) is False
    assert not RuleTest.objects.filter(round=started).exists()

    assert service.versions_replayed(current(started)) is True
    assert mistaken(started) == [2]


@pytest.mark.parametrize("closes", ["before", "while the replay waits"])
def test_no_version_is_replayed_on_a_range_that_was_returned(started, cyber_range, scratch, monkeypatch, closes):
    scratch.acquire()
    reloaded(started, cyber_range, SETUP, ON)

    def returned(*given):
        Allocation.objects.filter(pk=started.allocation_id).update(closed=timezone.now())
        scratch.release()

    if closes == "before":
        returned()
    else:
        monkeypatch.setattr(ruletest, "wait_until_free", returned)

    assert service.versions_replayed(current(started)) is False
    assert not RuleTest.objects.filter(round=started).exists()


def test_the_end_reads_count_a_version_recorded_with_no_check_at_its_reload(started, cyber_range):
    cyber_range.gateway.edited(HTTP, DENY, reloaded=False)
    missed = service.record_live_waf(started, service.TERMINAL)
    Round.objects.filter(pk=started.pk).update(phase="ended", ended=timezone.now(), ending_since=timezone.now())

    lifecycle.terminal_reloads(current(started))

    assert list(Mistake.objects.filter(round=started).values_list("version", "at")) == [(2, missed.took_effect)]
    assert rolled_back(started) == [], "a round that ended has no WAF to put back"


@pytest.mark.parametrize("http, server, asked, answered", [
    ("rate=90r/m;", "burst=4;", None, ["pass"]),
    ("rate=60r/m;", "burst=10;", None, ["floor", "least 90 4", "limit perip 60 10"]),
    ("rate=90r/m;\n" + "#" * crs.MOST_BYTES, "burst=4;", None, ["too_large", f"most {crs.MOST_BYTES}", f"file {HTTP}"]),
    ("rate=90r/m;", "burst=4;", "0" * 64, ["changed"]),
], ids=["at the floor", "below the floor", "over the cap", "edited since"])
def test_a_reload_asked_for_with_a_limit_is_answered_by_the_floor_and_tests_nothing(
        started, cyber_range, http, server, asked, answered):
    gateway = cyber_range.gateway
    gateway.files[HTTP] = f"limit_req_zone $binary_remote_addr zone=perip:10m {http}\n"
    gateway.files[SERVER] = f"limit_req zone=perip {server}\n"
    gateway.asked = asked or crs.loaded_sha(gateway.files)

    service.record_terminal_reload(started)

    assert gateway.reload_answer.splitlines()[1:] == answered
    assert not RuleTest.objects.filter(round=started).exists() and mistaken(started) == []
