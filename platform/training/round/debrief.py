from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from domain.scoring.correlate import DetectionIndex
from domain.types import ACTION_ORIGIN_REQUEST, ENGINE_WAF, ActionRecord, DetectionRecord
from scoring import score as referee
from telemetry import alerts as alert_feed
from telemetry import events as log
from training.content import bot_catalog
from training.models import Action, Player, Round, RuleSet
from training.round import bot_runs
from training.round import lifecycle

ATTACK, DEFENCE, BOTH = "attack", "defence", "both"
ATTACK_KINDS = ("tool.started", "tool.ended", "command.run", "origin.spent", "origin.switched")
DEFENCE_KINDS = ("rule.tested", "rule.applied", "rule.refused", "case.judged")
SHARED_KINDS = frozenset(name for name, kind in log.KINDS.items()
                         if kind.visible_to == log.BOTH and not name.startswith(("round.", "player.")))
TIMELINE_KINDS = frozenset(ATTACK_KINDS) | frozenset(DEFENCE_KINDS) | SHARED_KINDS
BOTH_SIDES = log.Viewer(sides=log.SIDES)
BENIGN_VERDICTS = ("tn", "fp")
SHOWN_NOTES = frozenset({"text"})
KOREAN = re.compile("[\uac00-\ud7a3]")
LATIN = re.compile("[A-Za-z]")
NOT_PROSE = re.compile(r"`[^`\n]*`|https?://\S+")
LATIN_PER_SYLLABLE = 3
CODE_SPAN = re.compile(r"`([^`\n]+)`")
EMPHASIS = re.compile(r"(?<![A-Za-z0-9/*])(\*\*|__)(?=\S)(.+?)(?<=\S)\1(?![A-Za-z0-9/*])")
HEADING = re.compile(r"(?m)^\s{0,3}#{1,6}\s+")
LEAD_IN_END = (":", "：")
PARAGRAPH_BREAK = re.compile(r"\n\s*\n")
SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+")
WORKING_TALK = re.compile(r"예산|비용|budget|pending|round_score|(?<![가-힣])턴(?![가-힣])", re.IGNORECASE)
ENGLISH_GLOSS = re.compile(r"(?<=[가-힣])\s?\([a-z][a-z \-]*\)")
HANGUL_SPELLINGS = {"디브리핑": "debrief", "디버리핑": "debrief", "워드프레스": "WordPress", "페이로드": "payload",
                    "브루트포스": "brute force", "레이트 리밋": "rate limit", "레이트리밋": "rate limit"}


def when(at: datetime | None) -> str | None:
    return at.isoformat() if at else None


def events_of(found: Round) -> list[dict]:
    return log.every(found.pk, BOTH_SIDES, TIMELINE_KINDS)


def scored_alerts(found: Round, acted: Sequence[ActionRecord], seen: Sequence[DetectionRecord]) -> dict[str, int]:
    kept, detections = referee.up_to_the_end(found, acted, seen)
    index = DetectionIndex.of(detections)
    return {action.marker: len(index.matching(action.as_case())) for action in kept if action.marker}


def action_rows(found: Round, free_alerts: dict[str, int], alerted: dict[str, int],
                requests: Sequence[ActionRecord]) -> list[dict]:
    rows, free = [], defaultdict(list)
    for action in Action.objects.filter(round=found).order_by("started", "id"):
        if action.case_id:
            rows.append({"lane": ATTACK, "kind": "case", "at": when(action.started), "case": action.case_id,
                         "origin": action.source_ip, "alerts": alerted.get(action.marker, 0)})
        else:
            free[action.source_ip or ""].append((action.started, action.ended))
    for request in sorted(requests, key=lambda record: record.started_at):
        free[request.source_ip or ""].append((request.started_at, request.ended_at))
    for origin, actions in free.items():
        actions.sort(key=lambda action: action[0])
        rows.append({"lane": ATTACK, "kind": "free_actions", "at": when(actions[0][0]), "origin": origin or None,
                     "count": len(actions), "until": when(max(action[1] or action[0] for action in actions)),
                     "alerts": free_alerts.get(origin, 0)})
    return rows


def free_alerts_of(score: dict) -> dict[str, int]:
    return {origin["ip"]: origin["alerts"] for origin in score["free_actions"]["by_origin"]}


def access_refusal(detection: DetectionRecord) -> bool:
    return (detection.engine == ENGINE_WAF and len(detection.rule) == 3 and detection.rule.isdigit()
            and detection.signature.startswith(f"{detection.rule} "))


def alert_group(detection: DetectionRecord, owners: frozenset[str]) -> tuple:
    owner = detection.marker if detection.marker in owners else None
    if access_refusal(detection):
        return owner, detection.engine, detection.rule
    return owner, detection.engine, None if owner else detection.rule or detection.signature


def alert_rows(seen: Sequence[DetectionRecord], owners: frozenset[str] = frozenset()) -> list[dict]:
    grouped: dict[tuple, list[DetectionRecord]] = defaultdict(list)
    for detection in seen:
        grouped[alert_group(detection, owners)].append(detection)
    rows = []
    for (_, engine, _), held in grouped.items():
        first = min(held, key=lambda one: one.timestamp)
        rules = Counter((one.rule, one.signature) for one in held)
        rule, signature = max(rules, key=rules.__getitem__)
        rows.append({"lane": DEFENCE, "kind": "alerts", "at": when(first.timestamp), "engine": engine,
                     "rule": rule, "signature": signature, "count": len(held),
                     "rules": len({one.rule or one.signature for one in held}),
                     "until": when(max(one.timestamp for one in held))})
    return rows


def live_at(found: Round) -> dict[tuple[str, int], datetime]:
    return {(held.engine, held.version): held.took_effect for held in RuleSet.objects.filter(round=found)}


def fired_at(event: dict, fired: dict[str, datetime], end: datetime | None,
             live: dict[tuple[str, int], datetime] | None = None) -> datetime:
    if event["kind"] == "case.judged" and event["body"].get("action") in fired:
        return fired[event["body"]["action"]]
    if event["kind"] == "origin.spent" and event["body"].get("spent_at"):
        return datetime.fromisoformat(event["body"]["spent_at"])
    at = event["at"]
    if event["kind"] == "rule.applied":
        at = (live or {}).get((event["body"].get("engine"), event["body"].get("version")), at)
    return min(at, end) if end else at


def latest_judgements(events: list[dict]) -> list[dict]:
    last = {event["body"].get("action"): event["id"] for event in events if event["kind"] == "case.judged"}
    return [event for event in events if event["kind"] != "case.judged" or last[event["body"].get("action")] == event["id"]]


def event_rows(found: Round) -> list[dict]:
    fired = {record.action_id: record.started_at for record in lifecycle.logged_actions(found)}
    end = found.ended or found.ends_at
    rows, benign = [], {}
    live = live_at(found)
    judged = latest_judgements(events_of(found))
    for event in judged:
        lane = ATTACK if event["kind"] in ATTACK_KINDS else DEFENCE if event["kind"] in DEFENCE_KINDS else None
        if event["kind"] in SHARED_KINDS:
            lane = BOTH
        if lane is None:
            continue
        at = fired_at(event, fired, end, live)
        verdict = event["body"].get("verdict") if event["kind"] == "case.judged" else None
        if verdict not in BENIGN_VERDICTS:
            rows.append({"lane": lane, "kind": event["kind"], "at": when(at), **event["body"]})
            continue
        held = benign.setdefault((event["body"]["case"], verdict), {
            "lane": lane, "kind": event["kind"], "at": when(at), **event["body"], "alerts": 0, "count": 0, "until": when(at)})
        held["count"] += 1
        held["alerts"] += event["body"].get("alerts") or 0
        held["at"], held["until"] = min(held["at"], when(at)), max(held["until"], when(at))
    return rows + list(benign.values())


def plain(text: str) -> str:
    spans = CODE_SPAN.split(text)
    kept = [span if odd else HEADING.sub("", EMPHASIS.sub(r"\2", span)) for odd, span in
            ((index % 2 == 1, span) for index, span in enumerate(spans))]
    return "".join(kept).strip()


def written_in_korean(text: str) -> bool:
    prose = NOT_PROSE.sub("", text)
    syllables = len(KOREAN.findall(prose))
    return syllables > 0 and syllables * LATIN_PER_SYLLABLE >= len(LATIN.findall(prose))


def in_practitioners_words(text: str) -> str:
    for spelled, term in HANGUL_SPELLINGS.items():
        text = text.replace(spelled, term)
    return ENGLISH_GLOSS.sub("", text)


def without_working_talk(paragraph: str) -> str:
    sentences = SENTENCE_BREAK.split(paragraph.strip())
    return " ".join(sentence for sentence in sentences if not WORKING_TALK.search(sentence))


def korean_paragraphs(text: str) -> str:
    kept = (without_working_talk(paragraph) for paragraph in PARAGRAPH_BREAK.split(text)
            if written_in_korean(paragraph) and not paragraph.strip().endswith(LEAD_IN_END))
    return "\n\n".join(paragraph for paragraph in kept if paragraph)


def shown_closing(text: str) -> str:
    return in_practitioners_words(korean_paragraphs(plain(text)))


def shown_note(kind: str, text: str) -> str | None:
    if kind not in SHOWN_NOTES:
        return None
    return shown_closing(text) or None


def note_rows(found: Round) -> list[dict]:
    rows = [{"lane": note.run.player.side, "kind": "bot_note", "at": when(note.at), "note": note.kind,
             "text": shown_note(note.kind, note.text), "closing": shown_closing(note.run.closing)}
            for note in bot_runs.notes_of(found)]
    return [{key: value for key, value in row.items() if key != "closing"} for row in rows
            if row["text"] and row["text"] != row["closing"]]


def cleaned(composed: dict[str, Any]) -> dict[str, Any]:
    written = [str(bot.get("closing") or "") for bot in composed.get("bots") or []]
    bots = [{**bot, "closing": shown_closing(closing)} for bot, closing in zip(composed.get("bots") or [], written)]
    closings = {shown_closing(closing) for closing in written if shown_closing(closing)}
    timeline = []
    for row in composed.get("timeline") or []:
        if row.get("kind") != "bot_note":
            timeline.append(row)
        elif (text := shown_note(str(row.get("note")), str(row.get("text") or ""))) is not None and text not in closings:
            timeline.append({**row, "text": text})
    return {**composed, "timeline": timeline, **({"bots": bots} if "bots" in composed else {})}


def bot_lines(found: Round) -> list[dict]:
    lines = []
    for run in bot_runs.runs_of(found):
        lines.append({"side": run.player.side, "step": run.player.step, "model": run.model, "status": run.status,
                      "exit": run.exit, "cost_usd": run.cost_usd, "turns": run.turns, "refusals": run.refusals,
                      "closing": shown_closing(run.closing), "finished": when(run.finished),
                      "left_of_round_s": bot_runs.left_of_round(run, found)})
    return lines


def card_of(found: Round) -> dict[str, Any] | None:
    attacker = Player.objects.filter(round=found, side=ATTACK).exclude(card="").first()
    card = bot_catalog.card(attacker.card) if attacker else None
    return None if card is None else {**card.shown(), "notice": bot_catalog.notice()}


def objective_marks(score: dict) -> list[dict]:
    return [{"key": one["key"], "name": one["name"], "detected": one["detected"], "responded": one["responded"],
             "response_seconds": one["response_seconds"]} for one in score["objectives"]["lost"]]


def compose(found: Round) -> dict[str, Any]:
    seen = alert_feed.detections(found)
    acted = tuple(lifecycle.actions(found))
    requests = [one for one in acted if one.kind == ACTION_ORIGIN_REQUEST]
    score = lifecycle.shown_score(found, lifecycle.score_over(found, acted, seen))
    titles = lifecycle.case_titles(found)
    owners = frozenset(one.marker for one in acted if one.kind != ACTION_ORIGIN_REQUEST and one.marker)
    timeline = (action_rows(found, free_alerts_of(score), scored_alerts(found, acted, seen), requests)
                + alert_rows(seen, owners)
                + event_rows(found) + note_rows(found))
    timeline = [{**row, "title": titles.get(row["case"], row["case"])} if row.get("case") else row for row in timeline]
    timeline.sort(key=lambda row: row["at"] or "")
    return {
        "round": found.pk, "matchup": found.matchup, "pending": lifecycle.pending(found),
        "steps": {player.side: player.step for player in Player.objects.filter(round=found) if player.step},
        "card": card_of(found), "bots": bot_lines(found), "objectives": objective_marks(score),
        "timeline": timeline, "score": score,
    }
