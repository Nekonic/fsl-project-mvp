from datetime import timedelta

import pytest
from django.utils import timezone

from scoring.models import ObjectiveLoss
from telemetry import events as log
from telemetry.models import AccessCursor, AlertCursor, Detection, Event, KeptRequests
from tests import rounds
from tests.training.round.conftest import pvp, url
from tests.training.round.test_score import LOOT, alert, es, fired, looted
from training.attack import origins
from training.defence import rules
from training.models import (Action, Allocation, BotNote, BotRun, CustomerRequest, Mistake, Origin, Player, Round,
                             RoundRecord, RuleSet, RuleTest, ToolRun)
from training.round import allocation as allocations
from training.round import lifecycle, records, reloads, retention
from training.traffic import customers
from users import vpn
from users.models import VpnProfile

HTTP = "/etc/nginx/defence/http.conf"
SQLMAP = "board-sqli-orderby-sqlmap"
OF_A_ROUND = {
    Round: "pk", Allocation: "rounds", Player: "round", BotRun: "player__round", BotNote: "run__player__round",
    CustomerRequest: "round", Action: "round", ToolRun: "action__round", Origin: "round", RuleTest: "round",
    RuleSet: "round", Mistake: "round", RoundRecord: "round_number", Event: "round_id", Detection: "round",
    AlertCursor: "round", AccessCursor: "allocation__rounds", KeptRequests: "round", ObjectiveLoss: "round",
    VpnProfile: "attached_round"}


def rows(found) -> dict[str, list[dict]]:
    return {model.__name__: list(model.objects.filter(**{lookup: found.pk}).order_by("pk").values())
            for model, lookup in OF_A_ROUND.items()}


def filled(problem, attacker, phase: str, **given) -> Round:
    now = timezone.now()
    found = rounds.opened(problem, phase=phase, ended=now if phase == "ended" else None)
    Round.objects.filter(pk=found.pk).update(traffic={"note": "beside"}, **given)
    player = rounds.playing(found, "attack", bot_name="beside")
    Player.objects.filter(pk=player.pk).update(step="9")
    Player.objects.create(round=found, side="defence", client="human")
    vpn.issue(attacker, "192.0.2.10")
    VpnProfile.objects.filter(user=attacker).update(attached_round=found.pk, attached_slot=9)
    run = BotRun.objects.create(player=player, model="m", status="finished", exit="round_end")
    BotNote.objects.create(run=run, at=now, kind="error", text="beside")
    sent = Action.objects.create(round=found, player=player, kind="case", case_id=SQLMAP, malicious=True, marker="beside",
                                 correlation="marker", source_ip="5.188.10.10", started=now, ended=now,
                                 meta={"path": "/beside"})
    ToolRun.objects.create(action=sent, tool="nmap", started=now, output_path="/x")
    Origin.objects.create(round=found, origin_id="ru", ip="192.0.2.7", label="beside", spent_at=now, spent_by="deny")
    for case in customers.benign_cases(found):
        CustomerRequest.objects.create(round=found, marker=f"beside-{case}", action=case, user="u", origin="kr", method="GET",
                                       path="/", status=200, sent_at=now, benign_case=case)
    for version in (1, 2, 3):
        tested = RuleTest.objects.create(round=found, engine="waf", sha=f"{version}", files={HTTP: "deny 5.188.10.10;\n"})
        for engine in ("waf", "ids"):
            RuleSet.objects.create(round=found, engine=engine, version=version, sha=f"{version}", source="terminal",
                                   files=tested.files, applied_at=now, tested=tested)
        Mistake.objects.create(round=found, side="defence", kind="customer_denied", engine="waf", version=version,
                               sha=f"{version}", at=now)
    for number, engine in enumerate(("waf", "ids")):
        Detection.objects.create(round=found, detection_id=f"beside-{number}", engine=engine, rule="1001", timestamp=now,
                                 src_ip="5.188.10.10", blocked=True, raw={"flow_id": 7})
    AlertCursor.objects.create(round=found, cursor={"at": "beside"})
    AccessCursor.objects.create(allocation=found.allocation, cursor={"at": "beside"})
    KeptRequests.objects.create(round=found, requests=[])
    ObjectiveLoss.objects.create(round=found, key="board-auth-user-admin", name="beside", submitted_at=now, timed_by="answer",
                                 achieved_at=now - timedelta(minutes=1))
    RoundRecord.objects.create(round_number=found.pk, matchup="pvp", attack_user=attacker)
    log.append(found.pk, "command.run", {"command": "beside", "ran_at": now.isoformat()}, player_side="attack")
    log.append(found.pk, "rule.rolled_back", {"engine": "waf", "version": 2, "back_to": 1, "head": 2}, player_side="defence")
    return found


@pytest.fixture
def neighbours(cloud, make_user, monkeypatch, tmp_path):
    def made() -> list[Round]:
        now, problem = timezone.now(), rounds.problem()
        return [filled(problem, make_user(f"beside-{place}"), phase, **given) for place, (phase, given) in enumerate((
            ("starting", {}), ("running", {"reading_since": now}), ("ended", {"end_reason": "ended_by_operator"})))]

    monkeypatch.setenv("CR_VPN_DIR", str(tmp_path / "vpn"))
    return made


def test_a_round_played_from_its_start_to_its_deletion_leaves_every_row_of_the_others_as_it_was(
        cloud, allocation, learner, other, browser, es, neighbours, moved_to):
    box, gateway = cloud.in_slot(allocation.slot).box, cloud.in_slot(allocation.slot).defence.gateway
    beside = neighbours()
    before = [rows(one) for one in beside]
    vpn.issue(other, "192.0.2.10")
    lifecycle.end_round(pvp(allocation, other, learner), "ended_by_operator")

    found = lifecycle.start_round(pvp(allocation, other, learner))
    run = fired(browser, found, other, SQLMAP)
    es.add("s1", alert(run["marker"], timezone.now()))
    browser.post(url(found, "attack/requests/"), {"method": "GET", "path": "/"}, format="json")
    for exit_code in ("", "3"):
        box.answer("/var/lib/cr-runs/", f"cr.exit={exit_code}\ncr.output=\n")
        browser.get(url(found, f"attack/tools/{run['run']}/"))
    box.answer("cr.run=", f"cr.run={run['run']} {timezone.now().timestamp()} 0\n")
    lifecycle.read_on_demand(found, lifecycle.ALERTS_READ)
    customers.fire_pass(found)
    for refused in (found.origins.first().ip, origins.customer_origins(found)[0]["addresses"][0]):
        gateway.edited(HTTP, f"deny {refused};\n", reloaded=True)
        reloads.waf_reloaded(found)
    looted(browser, found, LOOT[:1])
    lifecycle.read_logs(found)
    lifecycle.end_round(found, "forfeit_attack")
    moved_to(lifecycle.judge_at(lifecycle.round_of(found.pk)))
    played = rows(found)
    allocations.close_allocation(allocation)
    retention.drop([allocation.pk])

    assert [rows(one) for one in beside] == before and all(all(one.values()) for one in before)
    assert played["Mistake"] and played["RoundRecord"] and "beside" not in str(played)
    assert not Round.objects.filter(pk=found.pk).exists()


READS = {"attack": ("", "attack/state/", "attack/cases/", "attack/tools/", "events/"),
         "defence": ("defence/state/", "defence/alerts/", "defence/traffic/", "defence/waf/versions/",
                     "defence/waf/versions/2/", "defence/ids/rules/versions/")}


def test_a_round_reads_the_same_when_others_stand_beside_it(
        cloud, allocation, learner, other, browser, es, neighbours):
    found = lifecycle.start_round(pvp(allocation, other, learner))
    marker = fired(browser, found, other, SQLMAP)["marker"]
    es.add("s1", alert(marker, timezone.now()))
    customers.fire_pass(found)
    looted(browser, found, LOOT[:1])

    def read() -> dict:
        lifecycle.read_logs(found)
        cloud.in_slot(allocation.slot).defence.gateway.edited(HTTP, "deny 192.0.2.7;\n", reloaded=True)
        rules.record_terminal_reload(found)
        shown = {"score": lifecycle.score(found), "log": records.log_of(found), "passes": customers.passes(found)}
        for side, user in (("attack", other), ("defence", learner)):
            browser.force_authenticate(user)
            for path in READS[side]:
                answer = browser.get(url(found, path))
                assert answer.status_code == 200, path
                shown[path] = answer.json()
        return shown

    alone = read()
    neighbours()

    assert read() == alone
