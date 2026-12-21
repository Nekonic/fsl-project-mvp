from datetime import UTC, datetime
from importlib import import_module

import jsonschema
import pytest
from django.apps import apps
from drf_spectacular.generators import SchemaGenerator
from rest_framework.renderers import JSONRenderer

from training.models import RoundRecord

CURRENT_SHAPE = import_module("training.migrations.0038_kept_scores_in_the_current_shape")
DELETED_KEYS = {"missed", "outcomes"}
RESPONSE_KEYS = {"responded", "response_seconds", "responded_by"}

MISSED = [{"why": "version_after_loss", "at": "2026-12-03T10:02:40+00:00", "ip": None, "version": 3, "by": None}]
KEPT_SINCE_RECORDS_BEGAN = {
    "2026-11-25": {
        "objectives": {
            "lost": [{"key": "board-auth-user-admin", "name": "A", "detected": True, "responded": True,
                      "response_seconds": 3.2, "attributed_marker": None},
                     {"key": "board-db-dump", "name": "B", "detected": False, "responded": True,
                      "response_seconds": 0.0, "attributed_marker": "m-17"}],
            "kept": [{"key": "board-env", "name": "C"}]},
        "outcomes": {"per_case": [{"case": "board-sqli-login", "verdict": "TP", "alerts": 2, "corroborated": True}],
                     "totals": {"tp": 1, "fp": 0, "fn": 0, "tn": 0}, "note": "one_case_one_decision"},
        "free_actions": {"by_origin": [{"ip": "5.188.10.10", "actions": 3, "alerts": 1, "refused": 0}]},
    },
    "2026-12-03": {
        "objectives": {
            "lost": [{"key": "board-auth-user-admin", "name": "A", "detected": True, "responded": True,
                      "response_seconds": 12.4, "attributed_marker": None, "penalty": False, "window_actions": 4,
                      "detected_by": "suricata", "detected_by_rule": "2100498", "window_origins": ["5.188.10.10"],
                      "missed": MISSED, "responded_by": {"kind": "waf_version", "at": "2026-12-03T10:02:31+00:00",
                                                         "ip": None, "by": None, "version": 2}}],
            "kept": [{"key": "board-db-dump", "name": "B"}]},
        "free_actions": {"by_origin": [{"ip": "5.188.10.10", "actions": 5, "alerts": 2, "refused": 1, "cases": 1,
                                        "case_alerts": 1, "case_refused": 0, "spent_at": "2026-12-03T10:03:00+00:00",
                                        "spent_by": "deny"}]},
    },
    "2026-12-15": {
        "objectives": {
            "lost": [{"key": "board-auth-user-admin", "name": "A", "detected": True, "responded": True,
                      "response_seconds": 4, "attributed_marker": None, "penalty": False, "window_actions": 2,
                      "detected_by": "modsecurity", "detected_by_rule": "942100", "window_origins": ["5.188.10.10"],
                      "missed": MISSED,
                      "responded_by": {"kind": "waf_version", "at": "2026-12-15T13:36:38+00:00", "ip": None,
                                       "by": None, "version": 2, "version_at": None},
                      "first_action_at": "2026-12-15T13:36:34+00:00", "fell_at": "2026-12-15T13:36:41+00:00",
                      "submitted_at": "2026-12-15T13:37:00+00:00", "timed_by": "answer"},
                     {"key": "board-db-dump", "name": "B", "detected": False, "responded": False,
                      "response_seconds": None, "attributed_marker": None, "penalty": True, "window_actions": 0,
                      "detected_by": None, "detected_by_rule": None, "window_origins": [], "missed": [],
                      "responded_by": None, "first_action_at": None, "fell_at": None, "submitted_at": None,
                      "timed_by": None}],
            "kept": []},
        "free_actions": {"by_origin": [{"ip": "5.188.10.10", "actions": 5, "alerts": 2, "refused": 1, "cases": 1,
                                        "case_alerts": 1, "case_refused": 0, "requests": 9, "all_alerts": 3,
                                        "alerted_requests": 3, "rule_refused": 1, "denied": 0, "limited": 0,
                                        "spent_at": None, "spent_by": None}]},
    },
    "2026-12-21": {
        "objectives": {
            "lost": [{"key": "board-auth-user-admin", "name": "A", "detected": True, "responded": True,
                      "response_seconds": 4, "attributed_marker": None, "penalty": False, "window_actions": 2,
                      "detected_by": "modsecurity", "detected_by_rule": "942100", "window_origins": ["5.188.10.10"],
                      "responded_by": {"kind": "waf_refused", "at": "2026-12-21T13:36:38+00:00",
                                       "ip": "5.188.10.10", "by": None, "version": None, "version_at": None},
                      "first_action_at": "2026-12-21T13:36:34+00:00", "fell_at": "2026-12-21T13:36:41+00:00",
                      "submitted_at": None, "timed_by": "action"},
                     {"key": "board-db-dump", "name": "B", "detected": True, "responded": True,
                      "response_seconds": 9, "attributed_marker": None, "penalty": False, "window_actions": 1,
                      "detected_by": "suricata", "detected_by_rule": "2100498", "window_origins": ["5.188.10.11"],
                      "responded_by": {"kind": "origin_spent", "at": "2026-12-21T13:36:50+00:00",
                                       "ip": "5.188.10.11", "by": "deny", "version": 3,
                                       "version_at": "2026-12-21T13:36:50+00:00"},
                      "first_action_at": "2026-12-21T13:36:41+00:00", "fell_at": "2026-12-21T13:37:02+00:00",
                      "submitted_at": None, "timed_by": "check"}],
            "kept": [{"key": "board-env", "name": "C"}]},
        "free_actions": {"by_origin": []},
    },
}


def without_nulls_kept_apart(shape):
    if isinstance(shape, list):
        return [without_nulls_kept_apart(inner) for inner in shape]
    if not isinstance(shape, dict):
        return shape
    plain = {name: without_nulls_kept_apart(inner) for name, inner in shape.items() if name != "nullable"}
    if "$ref" in plain:
        plain["$ref"] = plain["$ref"].replace("#/components/schemas/", "#/$defs/")
    return {"anyOf": [plain, {"type": "null"}]} if shape.get("nullable") else plain


@pytest.fixture(scope="module")
def record_shown():
    components = SchemaGenerator().get_schema(request=None, public=True)["components"]["schemas"]
    return jsonschema.Draft202012Validator({"$defs": without_nulls_kept_apart(components),
                                            "$ref": "#/$defs/RecordShown"})


def leaves(error):
    if not error.context and "is not of type 'null'" not in error.message:
        yield f"{'/'.join(map(str, error.absolute_path))}: {error.message[:140]}"
    for inner in error.context or ():
        yield from leaves(inner)


def keys_in(answer) -> set[str]:
    if isinstance(answer, dict):
        return set(answer).union(*(keys_in(inner) for inner in answer.values()))
    if isinstance(answer, list):
        return set().union(*(keys_in(inner) for inner in answer))
    return set()


def kept(pk: int, score, user, debrief=None) -> RoundRecord:
    return RoundRecord.objects.create(
        pk=pk, round_number=pk, wargame_id="w1", matchup="def_vs_bot", defence_user=user, steps={"attack": "2"},
        started=datetime(2026, 12, 4, 13, 30, tzinfo=UTC), ended=datetime(2026, 12, 4, 13, 40, 5, tzinfo=UTC),
        end_reason="time_limit", score=score, debrief={} if debrief is None else debrief,
        bot={"attack": {"exit": "closed", "status": "finished", "cost_usd": 0.42, "turns": 17, "refusals": 0,
                        "model": "claude-haiku-5-5"}})


@pytest.mark.parametrize("era", sorted(KEPT_SINCE_RECORDS_BEGAN))
def test_a_record_kept_in_any_shape_since_records_began_answers_the_record_contract_once_its_score_is_current(
        as_learner, learner, record_shown, era):
    kept(4300, KEPT_SINCE_RECORDS_BEGAN[era], learner)

    CURRENT_SHAPE.kept_scores_in_the_current_shape(apps, None)
    answered = as_learner.get("/api/records/4300/")

    assert answered.status_code == 200, answered.content
    assert sorted({line for wrong in record_shown.iter_errors(answered.json()) for line in leaves(wrong)}) == []
    assert keys_in(answered.json()["score"]) & DELETED_KEYS == set()
    assert keys_in(answered.json()["score"]) & RESPONSE_KEYS == set(), "user-orders #257: 대응 제거해버려"
    assert keys_in(RoundRecord.objects.get(pk=4300).score) & RESPONSE_KEYS == keys_in(
        KEPT_SINCE_RECORDS_BEGAN[era]) & RESPONSE_KEYS, "user-orders #257: the kept values stay in the database"


def test_a_kept_score_in_the_current_shape_drops_what_was_deleted_and_fills_only_what_was_always_so():
    oldest = CURRENT_SHAPE.in_the_current_shape(KEPT_SINCE_RECORDS_BEGAN["2026-11-25"])
    replayed = CURRENT_SHAPE.in_the_current_shape(KEPT_SINCE_RECORDS_BEGAN["2026-12-03"])

    assert oldest == {
        "objectives": {
            "lost": [{"key": "board-auth-user-admin", "name": "A", "detected": True, "responded": True,
                      "response_seconds": 4, "attributed_marker": None, "penalty": False},
                     {"key": "board-db-dump", "name": "B", "detected": False, "responded": True,
                      "response_seconds": 1, "attributed_marker": "m-17", "penalty": False}],
            "kept": [{"key": "board-env", "name": "C"}]},
        "free_actions": {"by_origin": [{"ip": "5.188.10.10", "actions": 3, "alerts": 1, "refused": 0,
                                        "all_alerts": 1}]},
    }
    [lost] = replayed["objectives"]["lost"]
    assert (lost["response_seconds"], lost["responded_by"]["kind"], "missed" in lost) == (13, "waf_version", False)
    assert replayed["free_actions"]["by_origin"][0]["all_alerts"] == 3
    assert CURRENT_SHAPE.in_the_current_shape(KEPT_SINCE_RECORDS_BEGAN["2026-12-21"]) == \
        KEPT_SINCE_RECORDS_BEGAN["2026-12-21"]


@pytest.mark.parametrize("stored", [None, [], "score", 7, {}, {"objectives": []}, {"objectives": {"lost": "x"}},
                                    {"objectives": {"lost": [None, "x"]}}, {"free_actions": {"by_origin": None}},
                                    {"free_actions": []}, {"free_actions": {"by_origin": ["x", {"alerts": "2"}]}}])
def test_a_kept_score_of_no_known_shape_is_left_as_it_was(stored):
    assert CURRENT_SHAPE.in_the_current_shape(stored) == stored


def test_putting_the_kept_scores_in_the_current_shape_twice_changes_nothing_the_first_time_did_not(learner):
    for pk, era in enumerate(sorted(KEPT_SINCE_RECORDS_BEGAN), start=4400):
        kept(pk, KEPT_SINCE_RECORDS_BEGAN[era], learner, debrief={"score": KEPT_SINCE_RECORDS_BEGAN[era],
                                                                  "timeline": [{"kind": "objective.lost"}]})
    kept(4410, None, learner)
    kept(4411, ["x"], learner, debrief="kept as text")

    CURRENT_SHAPE.kept_scores_in_the_current_shape(apps, None)
    once = {row.pk: (row.score, row.debrief) for row in RoundRecord.objects.all()}
    CURRENT_SHAPE.kept_scores_in_the_current_shape(apps, None)
    twice = {row.pk: (row.score, row.debrief) for row in RoundRecord.objects.all()}

    assert once == twice
    assert once[4410] == (None, {}) and once[4411] == (["x"], "kept as text")
    assert all(score == debrief["score"] and debrief["timeline"] == [{"kind": "objective.lost"}]
               for pk, (score, debrief) in once.items() if pk < 4410)
    assert not keys_in([score for score, _ in once.values()]) & DELETED_KEYS


def test_a_record_already_in_the_current_shape_is_not_written(learner, django_assert_num_queries):
    kept(4500, KEPT_SINCE_RECORDS_BEGAN["2026-12-21"], learner)

    with django_assert_num_queries(1):
        CURRENT_SHAPE.kept_scores_in_the_current_shape(apps, None)


def without_response(lost):
    return [{name: value for name, value in one.items() if name not in RESPONSE_KEYS} for one in lost]


def test_a_record_in_the_current_shape_reads_back_byte_for_byte_as_it_was_kept(as_learner, learner):
    current = {era: CURRENT_SHAPE.in_the_current_shape(score) for era, score in KEPT_SINCE_RECORDS_BEGAN.items()}
    stored = {"objectives": {"lost": without_response([*current["2026-11-25"]["objectives"]["lost"][:1],
                                                       *current["2026-12-15"]["objectives"]["lost"][:1],
                                                       *current["2026-12-21"]["objectives"]["lost"]]),
                             "kept": current["2026-12-21"]["objectives"]["kept"]},
              "free_actions": current["2026-12-03"]["free_actions"]}
    record = kept(4242, stored, learner)
    record.refresh_from_db()

    answered = as_learner.get("/api/records/4242/")

    assert record.score == stored
    assert answered.status_code == 200, answered.content
    assert answered.content == JSONRenderer().render({
        "record": 4242, "round_number": 4242, "wargame": "w1", "problem": None, "problem_title": None,
        "matchup": "def_vs_bot", "attack_player": None, "defence_player": learner.username,
        "steps": {"attack": "2"}, "started": "2026-12-04T13:30:00Z", "ended": "2026-12-04T13:40:05Z",
        "end_reason": "time_limit", "ended_by": "", "ended_by_role": "", "incomplete": False,
        "score": record.score, "bot": record.bot})


def test_a_response_time_kept_as_a_whole_number_float_is_written_as_an_integer(learner):
    [today, _] = KEPT_SINCE_RECORDS_BEGAN["2026-12-21"]["objectives"]["lost"]
    kept(4600, {"objectives": {"lost": [{**today, "response_seconds": 4.0}], "kept": []},
                "free_actions": {"by_origin": []}}, learner)

    CURRENT_SHAPE.kept_scores_in_the_current_shape(apps, None)

    [lost] = RoundRecord.objects.get(pk=4600).score["objectives"]["lost"]
    assert (type(lost["response_seconds"]), lost["response_seconds"]) == (int, 4)
