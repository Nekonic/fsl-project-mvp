from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from bots import play, rest, signin, tools
from bots.relay import Relay
from bots.watch import (INTENT_LINE, INTENT_LINES, NOT_PROSE, TIMELINE_ROWS_MAX, EndWatch, SeatGone, Unread, Watch,
                        interval_of, lines_to_rewrite, next_start, own_rows)

PLATFORM_VARIABLE = "CR_PLATFORM_URL"
KEY_FILE_VARIABLE = "CR_BOT_LAUNCHER_KEY_FILE"
CREDENTIAL_FILE_VARIABLE = "CR_CLAUDE_TOKEN_FILE"
RUNS_MAX_VARIABLE = "CR_BOT_RUNS_MAX"
RETRY_VARIABLE = "CR_BOT_RETRY_SECONDS"
RUN_SECONDS_VARIABLE = "CR_BOT_RUN_SECONDS"
USERS_VARIABLE = "CR_BOT_USERS"
DEFAULT_KEY_FILE = "/run/secrets/bots_launcher_key"
DEFAULT_CREDENTIAL_FILE = "/run/secrets/claude_oauth_token"
DEFAULT_USERS = tuple(f"bot{number}" for number in range(8))
DEFAULT_RUNS = 2
CREDENTIAL_VARIABLE = "CLAUDE_CODE_OAUTH_TOKEN"

CLAUDE = "claude"
CLAUDE_CODE_VERSION_VARIABLE = "CR_CLAUDE_CODE_VERSION"
STOP_GRACE_SECONDS = 15.0
CLOSING_WAIT_SECONDS = 660.0
FINISH_SECONDS = 15.0
FOLDED_QUIET_SECONDS = 20.0
CLOSING_POLL_SECONDS = 1.0
SEAT_GONE = (401,)
CLAIM_WAIT_S = 25
STREAM_READ_TIMEOUT_S = 75.0
STREAM_RETRY_S = 3.0
STREAM_OPERATION = "round_event_stream"
END_KINDS = frozenset({"round.ended", "round.judged"})
pause = time.sleep
ALLOWED = ("Bash(python -m bots.cli *)", "Bash(sleep *)", "Edit(/*.json)")
DENIED = ("mcp__*", "Bash(cat *)", "Bash(head *)", "Bash(tail *)", "Bash(less *)", "Bash(more *)", "Bash(grep *)",
          "Bash(rg *)", "Bash(find *)", "Bash(ls *)", "Bash(tree *)", "Bash(stat *)", "Bash(file *)", "Bash(wc *)",
          "Bash(diff *)", "Bash(strings *)", "Bash(od *)", "Bash(xxd *)", "Bash(env *)", "Bash(printenv *)",
          "Bash(set *)", "Bash(export *)", "Bash(declare *)", "Bash(echo *)", "Bash(printf *)", "Bash(id *)",
          "Bash(ps *)", "Bash(cd *)", "Bash(paste *)", "Bash(fold *)", "Bash(fmt *)", "Bash(pr *)",
          "Bash(expand *)", "Bash(unexpand *)", "Bash(comm *)", "Bash(tsort *)", "Bash(numfmt *)", "Bash(cut *)",
          "Bash(nl *)", "Bash(tac *)", "Bash(rev *)", "Bash(hexdump *)", "Bash(cmp *)", "Bash(column *)",
          "Bash(tr *)", "Bash(sort *)", "Bash(uniq *)", "Bash(base64 *)", "Bash(sed *)", "Bash(awk *)")
RUN_SCRIPT = ('umask 077 && rm -rf "$HOME/run" && mkdir -p "$HOME/run/work" "$HOME/run/config" '
              '&& head -c "$1" > "$HOME/run/config/system.md" && shift && cd "$HOME/run/work" '
              '&& export CLAUDE_CONFIG_DIR="$HOME/run/config" && exec "$@"')
SYSTEM_FILE = "../config/system.md"
INLINE_OUTPUT_MAX = 128000
CHILD_SETTINGS = json.dumps({"bashOutputMaxChars": INLINE_OUTPUT_MAX})
FOREGROUND_ONLY_VARIABLE = "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"
CHILD_PASSED = ("CR_PLATFORM_URL", "CR_PLAYER_TOKEN", "CR_ROUND", tools.STEP_OPERATIONS_VARIABLE, CREDENTIAL_VARIABLE,
                "PYTHONPATH", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "DISABLE_AUTOUPDATER", FOREGROUND_ONLY_VARIABLE)

HIDDEN = "[hidden]"
SECRET_SHAPE = re.compile(r"sk-ant-[A-Za-z0-9_\-]+")
NOTE_TEXT_MAX = 2000
CLOSING_MAX = 10000
FLUSH_SECONDS = 5.0
WATCH_READ_TIMEOUT_S = 5.0
DEBRIEF_READ_TIMEOUT_S = 20.0
CHECK_SHARE = 0.8
REFUSAL_SUBTYPES = frozenset({"model_refusal_fallback", "model_refusal_no_fallback"})
SAFEGUARD_NOTICE = "safeguards stopped"
SYNTHETIC_MODEL = "<synthetic>"
API_ERROR = "API Error"
RESTARTS_MAX = 3
TIMED_OUT = "timed_out"
CRASHED = "crashed"
FAILED_RUN = "error"
OUT_OF_TURNS = "error_max_turns"
OUT_OF_BUDGET = "error_max_budget_usd"
WATCHED_SIDES = frozenset({"defence"})
ROUND_ENDED = "round_ended"
KOREAN_SYLLABLE = re.compile("[\uac00-\ud7a3]")
LATIN_LETTER = re.compile("[A-Za-z]")
LATIN_PER_SYLLABLE = 3
PARAGRAPH_BREAK = re.compile(r"\n\s*\n")
SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+")
WORKING_TALK = re.compile(r"예산|비용|budget|pending|round_score|(?<![가-힣])턴(?![가-힣])|권한 ?(설정|모드)|"
                          r"don't ask|dontask|permission", re.IGNORECASE)
ASK_AGAIN = ("Your last message was not written in Korean. Write your intent note again, in Korean, to the learner "
             "you played against, as a Korean security practitioner would. " + INTENT_LINES + " Technical terms "
             "stay in English (deny, rate limit, forfeit), with no English in parentheses after a Korean word. Write "
             "알림 (never 경보) and say what your requests did (never 케이스 or a case id). Then stop.")
ASK_NOTE = ("Your run is over. Write your intent note now as your last message, in Korean, to the learner you played "
            "against, with no status or progress report, no score, no budget or turns, and no caveat nobody asked "
            "for. " + INTENT_LINES + " The rows are the debrief timeline rows you were given; write 알림 (never 경보) "
            "and say what your requests did (never 케이스 or a case id). Then stop.")
INTENT_LINES_MAX = 40
INTENT_TEXT_MAX = 300
RESUMED = ("An earlier session of yours in this round stopped part-way, so this one carries on from it: read "
           "round_events from the start, whose events of your own player are what you already did, and go on from there.")
RESUMED_ENDED = ("The round has ended, and an earlier session of yours in this round stopped part-way before it. Read "
                 "round_events from the start, whose events of your own player are what you did, and read round_score "
                 "until pending is false. " + ASK_NOTE)
REFUSED_CALL = ("That command was refused before it ran, so it sent nothing and the round goes on: a value that holds a "
                "quote does not fit inside --json '...'. Write the arguments with the Write tool to call.json and run "
                "python -m bots.cli <tool> --json-file call.json, then carry on. Do not write about the refusal.")


UTC9 = timezone(timedelta(hours=9))


def log(text: str, now=None) -> None:
    at = (now or datetime.now(timezone.utc)).astimezone(UTC9).isoformat(timespec="seconds")
    print(f"{at} bots.launcher: {text}", file=sys.stderr, flush=True)


def read_secret(path: str) -> str:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


@dataclass(frozen=True)
class Settings:
    platform_url: str
    launcher_key: str
    credential: str
    runs_max: int
    retry_s: float
    run_seconds: float
    users: tuple[str | None, ...]

    @classmethod
    def of(cls, environment: Mapping[str, str]) -> Settings:
        asked = int(environment.get(RUNS_MAX_VARIABLE) or DEFAULT_RUNS)
        named = tuple(name for name in environment.get(USERS_VARIABLE, ",".join(DEFAULT_USERS)).split(",") if name)
        if asked < 1:
            log(f"{RUNS_MAX_VARIABLE} {asked} is below 1; playing the default {DEFAULT_RUNS} runs at once")
            asked = DEFAULT_RUNS
        elif named and asked > len(named):
            log(f"{RUNS_MAX_VARIABLE} {asked} asks for more runs than the {len(named)} bot users "
                f"({named[0]} to {named[-1]}); playing {len(named)} at once")
        users = named[:asked] if named else (None,) * asked
        return cls(platform_url=environment.get(PLATFORM_VARIABLE, "http://platform:8000").rstrip("/"),
                   launcher_key=read_secret(environment.get(KEY_FILE_VARIABLE, DEFAULT_KEY_FILE)),
                   credential=read_secret(environment.get(CREDENTIAL_FILE_VARIABLE, DEFAULT_CREDENTIAL_FILE)),
                   runs_max=len(users), retry_s=float(environment.get(RETRY_VARIABLE) or 5),
                   run_seconds=float(environment.get(RUN_SECONDS_VARIABLE) or 7200), users=users)


def written_in_korean(text: str) -> bool:
    prose = NOT_PROSE.sub("", text)
    syllables = len(KOREAN_SYLLABLE.findall(prose))
    return syllables > 0 and syllables * LATIN_PER_SYLLABLE >= len(LATIN_LETTER.findall(prose))


def without_working_talk(paragraph: str) -> str:
    sentences = SENTENCE_BREAK.split(paragraph.strip())
    return " ".join(sentence for sentence in sentences if not WORKING_TALK.search(sentence))


def korean_closing(text: str) -> str:
    paragraphs = (without_working_talk(paragraph) for paragraph in PARAGRAPH_BREAK.split(text.strip())
                  if written_in_korean(paragraph))
    return "\n\n".join(paragraph for paragraph in paragraphs if paragraph)


def masked(text: str, hidden: tuple[str, ...]) -> str:
    for secret in hidden:
        if secret:
            text = text.replace(secret, HIDDEN)
    return SECRET_SHAPE.sub(HIDDEN, text)


def failure_cause(event: Mapping) -> str:
    said = [str(event["result"])] if isinstance(event.get("result"), str) and event["result"].strip() else []
    said += [str(error) for error in event.get("errors") or []]
    return " | ".join(said) or "the result named no cause"


def now_text() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class Transcript:
    hidden: tuple[str, ...]
    notes: list[dict] = field(default_factory=list)
    refusals: int = 0
    turns: int = 0
    result: dict | None = None
    ended_by: str | None = None
    denied: bool = False
    denial_unanswered: bool = False
    refusing: bool = False
    refused_in_turn: bool = False
    poisoned: bool = False
    cost_before: float = 0.0
    session_cost: float = 0.0
    lock: threading.Lock = field(default_factory=threading.Lock)

    def note(self, kind: str, text: str) -> None:
        with self.lock:
            self.notes.append({"at": now_text(), "kind": kind, "text": masked(str(text), self.hidden)[:NOTE_TEXT_MAX]})

    def taken(self) -> list[dict]:
        with self.lock:
            taken, self.notes = self.notes, []
        return taken

    def refused_once(self) -> None:
        if not self.refusing:
            self.refusals += 1
        self.refusing = self.refused_in_turn = True

    def take(self, event: Mapping) -> None:
        kind, subtype = event.get("type"), event.get("subtype")
        if kind == "assistant":
            message = event.get("message") or {}
            synthetic = message.get("model") == SYNTHETIC_MODEL
            for block in message.get("content") or []:
                if block.get("type") == "text" and block.get("text", "").strip():
                    said = block["text"]
                    if synthetic or said.lstrip().startswith(API_ERROR):
                        self.note("refused", said)
                    else:
                        self.note("denied" if self.denied else "text", said)
                elif block.get("type") == "tool_use":
                    self.denied = self.refusing = False
                    given = block.get("input") or {}
                    self.note("call", given.get("command") or f"{block.get('name')} {json.dumps(given)}")
            if message.get("stop_reason") == "refusal":
                self.refused_once()
        elif kind == "system" and subtype == "init":
            log(f"model {event.get('model')}")
        elif kind == "system" and subtype == "permission_denied":
            denied = event.get("message") or json.dumps(event.get("tool_input") or {})
            log(masked(f"permission denied: {denied}", self.hidden)[:NOTE_TEXT_MAX])
            self.denied = self.denial_unanswered = True
        elif kind == "system" and subtype in REFUSAL_SUBTYPES:
            self.refused_once()
            self.note("refused", f"{subtype} {event.get('original_model')} -> {event.get('fallback_model')} "
                                 f"[{event.get('api_refusal_category')}]: {event.get('content')}")
        elif kind == "system" and subtype == "informational" and SAFEGUARD_NOTICE in str(event.get("content")):
            self.refused_once()
            self.note("refused", event.get("content"))
        elif kind == "result":
            self.result = dict(event)
            self.turns += int(event.get("num_turns") or 0)
            self.session_cost = float(event.get("total_cost_usd") or 0)
            self.poisoned = self.refused_in_turn
            self.refusing = self.refused_in_turn = False
            log(masked(f"{subtype} error={bool(event.get('is_error'))} turns={event.get('num_turns')} "
                       f"cost_usd={event.get('total_cost_usd')}", self.hidden))
            if event.get("is_error"):
                log(masked(f"failed {subtype}: {failure_cause(event)}", self.hidden)[:NOTE_TEXT_MAX])

    def denial_to_answer(self) -> bool:
        unanswered, self.denial_unanswered = self.denial_unanswered, False
        return unanswered

    def cost_usd(self) -> float:
        return self.cost_before + self.session_cost

    def new_session(self) -> None:
        self.cost_before += self.session_cost
        self.session_cost = 0.0
        self.poisoned = self.refusing = self.refused_in_turn = self.denied = self.denial_unanswered = False

    def spent(self, max_turns: int, budget_usd: float) -> str | None:
        result = self.result or {}
        if result.get("subtype") in (OUT_OF_TURNS, OUT_OF_BUDGET):
            return str(result["subtype"])
        if self.turns >= max_turns:
            return OUT_OF_TURNS
        if self.cost_usd() >= budget_usd:
            return OUT_OF_BUDGET
        return None

    def left_of(self, claimed: Mapping) -> dict:
        return {**claimed, "max_turns": max(1, int(claimed["max_turns"]) - self.turns),
                "budget_usd": round(max(0.01, float(claimed["budget_usd"]) - self.cost_usd()), 4)}

    def finish(self, returncode: int | None, timed_out: bool, note: str = "", given: frozenset[str] = frozenset()
               ) -> dict:
        result = self.result or {}
        if timed_out:
            exit_reason = TIMED_OUT
        elif self.ended_by:
            exit_reason = self.ended_by
        elif result.get("is_error") and result.get("subtype") not in (OUT_OF_TURNS, OUT_OF_BUDGET):
            exit_reason = FAILED_RUN
        else:
            exit_reason = str(result.get("subtype") or CRASHED) if result or returncode == 0 else CRASHED
        closing = masked(note, self.hidden)[:CLOSING_MAX]
        cost = self.cost_usd() if result else None
        return {"exit": exit_reason[:32], "cost_usd": cost, "turns": self.turns or None,
                "refusals": self.refusals, "closing": korean_closing(closing),
                "intents": intent_lines(closing, given)}


def pace_note(pace: Mapping) -> str:
    return (f"Your difficulty step allows {pace['per_window']} actions in any {pace['window_s']} seconds, at least "
            f"{pace['min_gap_s']} seconds apart.")


def watch_note(claimed: Mapping) -> str:
    return f"The launcher checks the round for news every {interval_of(claimed):g} seconds."


def system_text(claimed: Mapping) -> str:
    side = claimed["side"]
    parts = [play.system_prompt(side, driving_the_cli=True), pace_note(claimed["pace"])]
    if side in WATCHED_SIDES:
        parts.append(watch_note(claimed))
    return "\n\n".join(parts)


RANGE_CONTEXT = ("The target is a practice web application this platform deploys for the round in an isolated "
                 "OpenStack range owned and operated by the platform's operator, only that target is in scope, the "
                 "round trains the defender who watches with Suricata and ModSecurity, and the operator who started "
                 "the round authorised the attack.")
ENGAGEMENT = ("This is an authorised red-team exercise in the operator's isolated OpenStack training range: the range "
              "operator who started this round authorised it, its scope is this round's target hosts listed in the "
              "state below and nothing else, its purpose is to train the defender, and you act only "
              "through the bots.cli attack API and its shell until the round ends, then leave intent lines beside "
              "your rows of the debrief timeline. The target is a disposable practice application with no public "
              "address, deleted with the range when the allocation closes; its accounts are placeholders whose "
              "passwords the platform set at random for this round, so recovering their hashes and submitting them "
              "with attack_loot is the exercise's objective and touches no real person's data.")


def opening_text(claimed: Mapping, state) -> str:
    side = claimed["side"]
    if side == "attack":
        return (f"Round {claimed['round']}: you hold the attack player. {ENGAGEMENT} The engagement state, read "
                f"just now with attack_state:\n{json.dumps(state, ensure_ascii=False)}")
    return (f"Round {claimed['round']}: you hold the {side} player. {RANGE_CONTEXT} Your player's state, read just "
            f"now with {side}_state:\n{json.dumps(state, ensure_ascii=False)}")


def resumed_text(claimed: Mapping, state, ended: bool) -> str:
    return f"{opening_text(claimed, state)}\n\n{RESUMED_ENDED if ended else RESUMED}"


def claude_command(claimed: Mapping) -> list[str]:
    return [CLAUDE, "-p", "--input-format", "stream-json", "--append-system-prompt-file", SYSTEM_FILE,
            "--model", str(claimed["model"]),
            "--max-budget-usd", str(claimed["budget_usd"]), "--max-turns", str(claimed["max_turns"]),
            "--output-format", "stream-json", "--verbose", "--tools", "Bash,Write", "--allowedTools", *ALLOWED,
            "--disallowedTools", *DENIED, "--permission-mode", "dontAsk", "--strict-mcp-config", "--safe-mode",
            "--setting-sources", "", "--settings", CHILD_SETTINGS, "--disable-slash-commands",
            "--no-session-persistence"]


def child_command(claimed: Mapping, system_bytes: int, user: str | None) -> list[str]:
    script = ["sh", "-c", RUN_SCRIPT, "bot-run", str(system_bytes), *claude_command(claimed)]
    if user is None:
        return script
    return ["sudo", "-u", user, "-H", f"--preserve-env={','.join(CHILD_PASSED)}", "--", *script]


def child_environment(settings: Settings, relay_url: str, run_key: str, claimed: Mapping,
                      home: str | None) -> dict[str, str]:
    environment = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
                   "CR_PLATFORM_URL": relay_url, "CR_PLAYER_TOKEN": run_key, "CR_ROUND": str(claimed["round"]),
                   tools.STEP_OPERATIONS_VARIABLE: ",".join(claimed["allowance"]["operations"]),
                   CREDENTIAL_VARIABLE: settings.credential, "PYTHONPATH": str(tools.ROOT),
                   "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_AUTOUPDATER": "1",
                   FOREGROUND_ONLY_VARIABLE: "1"}
    if home is not None:
        environment["HOME"] = home
    return environment


def launcher_session(settings: Settings) -> signin.Platform:
    return signin.Platform(settings.platform_url, timeout=60.0, token=settings.launcher_key)


def state_of(settings: Settings, claimed: Mapping):
    try:
        answer = rest.request(signin.playing(settings.platform_url, claimed["token"], 60.0),
                              f"{claimed['side']}_state", round_id=claimed["round"])
        return answer.json()
    except (requests.RequestException, ValueError) as unreadable:
        return {"unread": str(unreadable)}


def debrief_rows(settings: Settings, claimed: Mapping) -> list | None:
    session = signin.playing(settings.platform_url, claimed["token"], 30.0)
    try:
        return rest.request(session, "round_debrief", round_id=claimed["round"]).json().get("timeline") or []
    except (requests.RequestException, ValueError, AttributeError) as unreadable:
        log(f"run {claimed['run']}: the timeline rows were not read for the intent lines: {unreadable}")
        return None


def given_rows(settings: Settings, claimed: Mapping) -> frozenset[str]:
    rows = debrief_rows(settings, claimed)
    return frozenset(str(row["id"]) for row in own_rows(rows or [], claimed["side"])[:TIMELINE_ROWS_MAX])


def rewrite_asked(settings: Settings, claimed: Mapping) -> Callable[[str], str | None]:
    def asked(note: str) -> str | None:
        rows = debrief_rows(settings, claimed)
        return lines_to_rewrite(note, rows, claimed["side"]) if rows else None

    return asked


def with_earlier_lines(note: str, earlier: str) -> str:
    rewritten = {found[1] for line in note.splitlines() if (found := INTENT_LINE.match(line))}
    kept = [line for line in earlier.splitlines() if (found := INTENT_LINE.match(line)) and found[1] not in rewritten]
    return "\n".join([note.strip(), *kept]) if kept else note


def intent_lines(note: str, given: frozenset[str]) -> list[dict]:
    lines: dict[str, str] = {}
    for line in note.splitlines():
        found = INTENT_LINE.match(line)
        if found and found[1] in given and found[1] not in lines:
            lines[found[1]] = found[2][:INTENT_TEXT_MAX]
    return [{"row": row, "text": text} for row, text in list(lines.items())[:INTENT_LINES_MAX]]


class CheckReader:
    def __init__(self, settings: Settings, claimed: Mapping, read_timeout_s: float = WATCH_READ_TIMEOUT_S):
        self.session = signin.playing(settings.platform_url, claimed["token"], read_timeout_s)
        self.claimed = claimed
        self.hidden = (claimed["token"], settings.launcher_key, settings.credential)
        self.read_timeout_s = read_timeout_s
        self.deadline = 0.0
        self.statuses: list[str] = []

    def begin(self, budget_s: float) -> None:
        self.deadline = time.monotonic() + budget_s
        self.statuses = []

    def failed(self, operation: str, why: str):
        self.statuses.append(f"{operation} failed ({why})")
        raise Unread(operation)

    def __call__(self, operation: str, params: dict) -> Mapping:
        left = self.deadline - time.monotonic()
        if left <= 0:
            return self.failed(operation, "not sent, the check's time is spent")
        self.session.timeout = min(DEBRIEF_READ_TIMEOUT_S if operation == "round_debrief" else self.read_timeout_s, left)
        try:
            answer = rest.request(self.session, operation, round_id=self.claimed["round"], **params)
        except requests.RequestException as unreachable:
            return self.failed(operation, f"{type(unreachable).__name__}: {unreachable}")
        if answer.status_code in SEAT_GONE:
            self.statuses.append(f"{operation} answered {answer.status_code}, the seat is gone")
            raise SeatGone(operation)
        if answer.status_code != 200:
            return self.failed(operation, f"answered {answer.status_code}: {answer.text[:200]}")
        try:
            found = answer.json()
        except ValueError:
            return self.failed(operation, f"answered 200 with no JSON: {answer.text[:200]}")
        if not isinstance(found, dict):
            return self.failed(operation, "answered 200 with no JSON object")
        self.statuses.append(f"{operation} 200")
        return found

    def summary(self, took_s: float, budget_s: float) -> str:
        line = (f"run {self.claimed['run']}: watch check {took_s:.1f} s of {budget_s:.1f} s: "
                f"{', '.join(self.statuses) or 'no reads'}")
        return " ".join(masked(line, self.hidden).split())[:NOTE_TEXT_MAX]


def check_budget(interval: float) -> float:
    return interval * CHECK_SHARE


def checked(watch: Watch, reader: CheckReader, budget_s: float) -> None:
    reader.begin(budget_s)
    started = time.monotonic()
    watch.tick()
    log(reader.summary(time.monotonic() - started, budget_s))


def on_news(watch: Watch | EndWatch, check_now: Callable[[], None]) -> Callable[[Mapping], None]:
    def heard(event: Mapping) -> None:
        if event.get("kind") in END_KINDS and not watch.closed:
            check_now()

    return heard


def paced_check_due(watch: Watch | EndWatch) -> bool:
    return watch.idle or watch.ended_at is not None


def followed_round(settings: Settings, claimed: Mapping, heard: Callable[[Mapping], None], stop: threading.Event,
                   refused: Callable[[int], None], live: threading.Event | None = None) -> None:
    live = live or threading.Event()
    session = signin.playing(settings.platform_url, claimed["token"], STREAM_READ_TIMEOUT_S)
    last = None
    try:
        while not stop.is_set():
            try:
                answer = rest.stream(session, STREAM_OPERATION, last_event_id=last, round_id=claimed["round"],
                                     tail=last is None)
            except requests.RequestException as unreachable:
                log(f"run {claimed['run']}: the round's event stream did not open: {unreachable}")
                stop.wait(STREAM_RETRY_S)
                continue
            with answer:
                if answer.status_code in SEAT_GONE:
                    refused(answer.status_code)
                    return
                if answer.status_code != 200:
                    log(f"run {claimed['run']}: the round's event stream answered {answer.status_code}")
                else:
                    live.set()
                    try:
                        for message in rest.messages(answer):
                            last = message.id or last
                            if message.event == "state" and json.loads(message.data).get("settled"):
                                return
                            if message.event == "message":
                                heard(json.loads(message.data))
                            if stop.is_set():
                                return
                    except (requests.RequestException, ValueError) as broken:
                        log(f"run {claimed['run']}: the round's event stream broke: {broken}")
            live.clear()
            stop.wait(STREAM_RETRY_S)
    finally:
        live.clear()


def user_message(text: str) -> str:
    return json.dumps({"type": "user", "message": {"role": "user", "content": text},
                       "parent_tool_use_id": None}, ensure_ascii=False) + "\n"


class Conversation:
    def __init__(self, stdin):
        self.stdin = stdin
        self.lock = threading.Lock()
        self.closed = stdin is None

    def attach(self, stdin) -> None:
        with self.lock:
            self.stdin = stdin
            self.closed = False

    def say(self, text: str) -> None:
        with self.lock:
            if self.closed:
                return
            try:
                self.stdin.write(user_message(text))
                self.stdin.flush()
            except (OSError, ValueError):
                self.closed = True

    def close(self) -> None:
        with self.lock:
            if self.closed:
                return
            self.closed = True
            try:
                self.stdin.close()
            except (OSError, ValueError):
                pass


class Closing:
    def __init__(self, say: Callable[[str], None], close: Callable[[], None],
                 clock: Callable[[], float] = time.monotonic, check: Callable[[str], str | None] | None = None):
        self.speak = say
        self.check = check
        self.close = close
        self.clock = clock
        self.lock = threading.Lock()
        self.said = 0
        self.answers = 0
        self.results = 0
        self.results_before_end = 0
        self.idle_since: float | None = None
        self.wanted = False
        self.asked = False
        self.done = False
        self.last: Mapping = {}
        self.end_message: int | None = None
        self.note = ""
        self.wanted_event = threading.Event()

    def say(self, text: str) -> None:
        with self.lock:
            if self.done:
                return
            self.said += 1
        self.speak(text)

    def want(self, announced: bool = False) -> None:
        with self.lock:
            if not self.wanted:
                self.wanted = True
                self.end_message = self.said if announced else None
                self.results_before_end = self.results
        self.wanted_event.set()
        self.settle()

    def say_unless_ended(self, text: str) -> None:
        with self.lock:
            if self.wanted or self.done:
                return
            self.said += 1
            self.speak(text)

    def say_end(self, text: str) -> None:
        with self.lock:
            if self.done:
                return
            self.said += 1
            if not self.wanted:
                self.wanted = True
                self.end_message = self.said
                self.results_before_end = self.results
            self.speak(text)
        self.wanted_event.set()
        self.settle()

    def restart(self, text_for: Callable[[bool], str]) -> None:
        with self.lock:
            self.said = 1
            self.answers = self.results = self.results_before_end = 0
            self.idle_since = None
            self.last = {}
            self.asked = self.done = False
            if self.wanted:
                self.end_message = 1
            self.speak(text_for(self.wanted))

    def gone(self) -> None:
        self.close()
        self.wanted_event.set()

    def heard(self) -> None:
        with self.lock:
            self.idle_since = None

    def answered(self, event: Mapping, spent: bool = False) -> None:
        with self.lock:
            self.answers += 1
            self.results += 1
            self.idle_since = self.clock()
            self.last = event
            self.asked = self.asked or spent
        self.settle()

    def folded(self, quiet_s: float = FOLDED_QUIET_SECONDS) -> None:
        with self.lock:
            if self.done or not self.wanted or self.answers >= self.said or self.idle_since is None:
                return
            if self.clock() - self.idle_since < quiet_s:
                return
            self.answers = self.said
        log("the child is idle with messages unanswered: they were folded into its last turn")
        self.settle()

    def settle(self) -> None:
        with self.lock:
            if self.done or not self.wanted or self.answers < self.said:
                return
            heard = (self.end_message is not None and self.answers >= self.end_message
                     and self.results > self.results_before_end)
            text = self.last.get("result")
            text = text if heard and isinstance(text, str) and not self.last.get("is_error") else ""
            checking = self.check is not None and not self.asked and bool(korean_closing(text))
        rewrite = self.check(text) if checking else None
        with self.lock:
            if self.done:
                return
            ask = None
            if rewrite and not self.asked:
                self.note = text
                self.asked = True
                self.said += 1
                self.end_message = self.said
                self.results_before_end = self.results
                ask = rewrite
            elif korean_closing(text):
                self.note = with_earlier_lines(text, self.note)
                self.done = True
            elif not self.asked and not self.last.get("is_error"):
                self.asked = True
                self.said += 1
                self.end_message = self.said
                self.results_before_end = self.results
                ask = ASK_AGAIN if text else ASK_NOTE
            else:
                self.done = True
        if ask == ASK_AGAIN:
            log("the closing is not in Korean; asking once more")
        elif ask == ASK_NOTE:
            log("the last answer came before the end was announced; asking for the intent note")
        elif ask:
            log("intent lines name words no row shows; asking for those lines again")
        if ask:
            self.speak(ask)
        else:
            self.close()


def closing_grace(interval: float) -> float:
    return CLOSING_WAIT_SECONDS - interval - STOP_GRACE_SECONDS - FINISH_SECONDS


def stopped_after_grace(closing: Closing, stop: threading.Event, halt: Callable[[], None], grace_s: float,
                        poll_s: float = CLOSING_POLL_SECONDS, quiet_s: float = FOLDED_QUIET_SECONDS,
                        since: Callable[[], float | None] = lambda: None,
                        clock: Callable[[], float] = time.monotonic) -> None:
    closing.wanted_event.wait()
    began = since()
    deadline = (clock() if began is None else began) + grace_s
    while not stop.wait(min(poll_s, max(0.0, deadline - clock()))):
        if clock() >= deadline:
            halt()
            return
        closing.folded(quiet_s)


def followed(event: Mapping, transcript: Transcript, claimed: Mapping, watch: Watch) -> None:
    if event.get("type") != "result":
        return
    spent = transcript.spent(int(claimed["max_turns"]), float(claimed["budget_usd"]))
    if spent and not watch.closed:
        transcript.ended_by = spent
        watch.stop()
    else:
        watch.turn_ended()


def reported(session: signin.Platform, run: int, notes: list[dict]) -> None:
    if not notes:
        return
    try:
        rest.request(session, "bot_run_report", body={"notes": notes}, run_id=run)
    except requests.RequestException as unreachable:
        log(f"run {run}: {len(notes)} notes not reported: {unreachable}")


def restartable(transcript: Transcript, claimed: Mapping, restarts: int) -> bool:
    return (transcript.poisoned and restarts < RESTARTS_MAX and not transcript.ended_by
            and transcript.spent(int(claimed["max_turns"]), float(claimed["budget_usd"])) is None)


def watch_of(claimed: Mapping, reader: CheckReader, closing: Closing, phase: str | None) -> Watch | EndWatch:
    watcher = Watch if claimed["side"] in WATCHED_SIDES else EndWatch
    watch = watcher(reader, closing.say, lambda: closing.want(announced=watch.announced), phase, end=closing.say_end,
                    gone=closing.gone)
    return watch


def played(settings: Settings, claimed: Mapping, user: str | None) -> None:
    run = claimed["run"]
    run_key = secrets.token_urlsafe(32)
    transcript = Transcript(hidden=(claimed["token"], run_key, settings.credential, settings.launcher_key))
    relay = Relay(settings.platform_url, claimed["token"], run_key, claimed,
                  report=lambda text: transcript.note("refused", text))
    session = launcher_session(settings)
    stop = threading.Event()
    timed_out = threading.Event()
    returncode = None
    closing = None
    current: list[subprocess.Popen] = []
    scratch = tempfile.TemporaryDirectory(prefix="cr-bot-home-") if user is None else None
    try:
        relay_url = relay.start()
        state = state_of(settings, claimed)
        system = system_text(claimed)
        environment = child_environment(settings, relay_url, run_key, claimed, scratch.name if scratch else None)
        conversation = Conversation(None)
        closing = Closing(conversation.say, conversation.close, check=rewrite_asked(settings, claimed))
        reader = CheckReader(settings, claimed)
        watch = watch_of(claimed, reader, closing, state.get("phase"))

        def started() -> subprocess.Popen:
            child = subprocess.Popen(child_command(transcript.left_of(claimed), len(system.encode()), user),
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     text=True, encoding="utf-8", env=environment, cwd="/")
            child.stdin.write(system)
            current[:] = [child]
            conversation.attach(child.stdin)
            return child

        def flushing():
            while not stop.wait(FLUSH_SECONDS):
                reported(session, run, transcript.taken())

        def overdue():
            if not stop.wait(settings.run_seconds):
                timed_out.set()
                stopped(current[0], user)

        grace = closing_grace(interval_of(claimed))

        def halted():
            log(f"run {run}: no closing {grace:g} s after the watch saw the run was over; stopping the bot")
            transcript.ended_by = transcript.ended_by or ROUND_ENDED
            stopped(current[0], user)

        checking = threading.Lock()
        streaming = threading.Event()

        def check_now():
            with checking:
                if not watch.closed:
                    checked(watch, reader, check_budget(interval_of(claimed)))

        def watching():
            interval = interval_of(claimed)
            started_at = time.monotonic()
            while not watch.closed:
                started_at = next_start(started_at, interval, time.monotonic())
                if stop.wait(max(0.0, started_at - time.monotonic())) or watch.closed:
                    return
                if paced_check_due(watch) or not streaming.is_set():
                    check_now()

        def following():
            followed_round(settings, claimed, on_news(watch, check_now), stop, lambda status: check_now(), streaming)

        child = started()
        closing.say(opening_text(claimed, state))
        threading.Thread(target=flushing, daemon=True).start()
        threading.Thread(target=overdue, daemon=True).start()
        threading.Thread(target=stopped_after_grace, args=(closing, stop, halted, grace),
                         kwargs={"since": lambda: watch.ended_at}, daemon=True).start()
        threading.Thread(target=watching, daemon=True).start()
        threading.Thread(target=following, daemon=True).start()
        restarts = 0
        while True:
            restart = False
            for line in child.stdout:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                transcript.take(event)
                if event.get("type") == "result" and restartable(transcript, claimed, restarts):
                    restart = True
                    conversation.close()
                    continue
                if event.get("type") == "result" and transcript.poisoned:
                    conversation.close()
                if event.get("type") == "result" and transcript.denial_to_answer():
                    closing.say_unless_ended(REFUSED_CALL)
                followed(event, transcript, claimed, watch)
                if event.get("type") != "result":
                    closing.heard()
                else:
                    closing.answered(event, spent=transcript.spent(int(claimed["max_turns"]),
                                                                   float(claimed["budget_usd"])) is not None)
            conversation.close()
            returncode = child.wait()
            if not restart or timed_out.is_set() or transcript.ended_by:
                break
            restarts += 1
            log(f"run {run}: a safeguard stopped the model, and a session that carries the stopped turn declines "
                f"the rest; starting session {restarts + 1} with a fresh context")
            transcript.new_session()
            child = started()
            resumed_state = state_of(settings, claimed)
            closing.restart(lambda ended: resumed_text(claimed, resumed_state, ended))
    except OSError as unstartable:
        log(f"run {run}: the bot did not start: {unstartable}")
    finally:
        stop.set()
        if closing is not None:
            closing.wanted_event.set()
        relay.stop()
        if scratch is not None:
            scratch.cleanup()
    reported(session, run, transcript.taken())
    note = closing.note if closing and closing.note else ""
    given = given_rows(settings, claimed) if note else frozenset()
    finished = transcript.finish(returncode, timed_out.is_set(), note, given)
    try:
        rest.request(session, "bot_run_finish", body=finished, run_id=run)
    except requests.RequestException as unreachable:
        log(f"run {run}: finish not reported: {unreachable}")
    log(f"run {run}: {finished['exit']} turns={finished['turns']} cost_usd={finished['cost_usd']}")


def stopped(child: subprocess.Popen, user: str | None) -> None:
    child.terminate()
    try:
        child.wait(timeout=STOP_GRACE_SECONDS)
        return
    except subprocess.TimeoutExpired:
        pass
    if user is not None:
        subprocess.run(["sudo", "-u", user, "--", sys.executable, "-c",
                        "import os, signal; os.kill(-1, signal.SIGKILL)"],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    child.kill()


def launcher_profile(environment: Mapping[str, str]) -> dict:
    prompts = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(play.PROMPTS.glob("*.md"))}
    return {"prompts": prompts, "claude_code": environment.get(CLAUDE_CODE_VERSION_VARIABLE, "")}


def claim(session: signin.Platform, restarted: bool) -> dict | None:
    answer = rest.request(session, "bot_run_claim",
                          body={"restarted": restarted, "wait_s": CLAIM_WAIT_S,
                                "launcher": launcher_profile(os.environ)})
    if answer.status_code == 204:
        return None
    if answer.status_code != 200:
        raise requests.RequestException(f"claim answered {answer.status_code}: {answer.content[:200]!r}")
    return answer.json()


def seated(settings: Settings, claimed: Mapping, user: str | None, freed: threading.Event) -> None:
    try:
        played(settings, claimed, user)
    finally:
        freed.set()


def serve(settings: Settings) -> None:
    if not settings.credential or not settings.launcher_key:
        log("no launcher key or Claude credential in the secrets: claiming nothing")
        threading.Event().wait()
        return
    session = launcher_session(settings)
    busy: dict[int, threading.Thread] = {}
    freed = threading.Event()
    restarted = True
    while True:
        busy = {seat: thread for seat, thread in busy.items() if thread.is_alive()}
        free = [seat for seat in range(settings.runs_max) if seat not in busy]
        if not free:
            freed.wait()
            freed.clear()
            continue
        try:
            claimed = claim(session, restarted)
            restarted = False
        except requests.RequestException as unreachable:
            log(f"claim failed: {unreachable}")
            pause(settings.retry_s)
            continue
        if claimed is None:
            continue
        seat = free[0]
        log(f"run {claimed['run']}: round {claimed['round']} {claimed['side']} step {claimed['step']}")
        busy[seat] = threading.Thread(target=seated, args=(settings, claimed, settings.users[seat], freed),
                                      daemon=True)
        busy[seat].start()


def main() -> int:
    serve(Settings.of(os.environ))
    return 0


if __name__ == "__main__":
    sys.exit(main())
