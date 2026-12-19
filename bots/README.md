# Bots

A bot is one player of a round, attack or defence, and reaches exactly what a human player reaches: the same
attack or defence API, under the same player permission, and the same shell. Every API call is built from the
committed `openapi/schema.yaml` at run time; there is no generated client. The player side is model-agnostic:
only the launcher names a program, Claude Code, and the model of each difficulty step comes from the platform.

| File | What it is |
|---|---|
| `tools.py` | Turns the operations a side may call into JSON Schema tool specs, from the committed schema, plus `shell` |
| `rest.py` | Sends one operation by its `operationId`: method, path and query from the schema, the body as JSON |
| `calls.py` | Checks a tool call against its spec, makes it and reports `{operation, ok, status, body, headers?}` |
| `shell.py` | Runs one `shell` command over the player's terminal SSH grant |
| `cli.py` | The command line: tool specs, prompts, one call, or a provider playing as the player |
| `play.py` | The turn loop a provider plays in |
| `provider.py` | The provider interface: `turn(system, tools, transcript) -> Turn(text, calls)` |
| `prompts/` | `attacker.md` (the engagement brief), `defender.md` (rules of play) and `claude_code.md` (the CLI) |
| `signin.py` | Signed-in and playing sessions (`requests`), shared with `test/` and `bin/` |
| `launcher.py` | The `bots` compose service: claims bot runs, starts one relay and one Claude Code child per run, reports notes and the finish |
| `watch.py` | The defence run's watch: what is new since the last feed, and the feed text |
| `relay.py` | The per-run relay the child calls instead of the platform: holds the player token, applies the step's pace and allowance |
| `pace.py` | Which calls count as actions and how long the next one waits |
| `Dockerfile` | The `bots` image: Python, `openssh-client`, the Claude Code CLI, `bots/` and `openapi/schema.yaml` only |

## A player

Staff create a round with an externally driven bot player (`POST /api/allocations/<allocation>/rounds/` with
`{bot: {name}}` for the side) and receive the player token once. A seat made with `{bot: {step}}` returns no token: the
platform queues a bot run at round start and the launcher claims it (`bot_run_claim`, tag `bots`), which issues the
token. A learner's lobby makes only `{bot: {step}}` seats, choosing the step from the problem's `bot_steps`. The token reaches its side's routes and the round's `GET /`,
`events/`, `topology/` and, after the end, `score/`. After `round.ended` it stays valid read-only for 15
minutes, so the bot can read the end and the score.

The CLI reads the token from `CR_PLAYER_TOKEN`, the platform from `CR_PLATFORM_URL` (or `--base-url` when that is
unset; while it is set `--base-url` is refused, so a bot child stays on its relay) and the round from `CR_ROUND` (or
`--round`).

```
python -m bots.cli tools --side attack
python -m bots.cli prompt --side attack
echo '{"name": "attack_state", "arguments": {}}' | python -m bots.cli call --side attack
python -m bots.cli attack_fire_case --json '{"case": "board-sqli-search"}'
python -m bots.cli shell --side defence --json '{"command": "sudo nginx -t"}'
python -m bots.cli attack_send --json-file call.json
python -m bots.cli run --side defence --provider mypackage.mymodule:make_provider
```

`call` and the one-line form print one JSON answer. A refusal the platform made is printed with its status and
the exit code is 0. `round_events` adds `screen_time` to each event: the time the debrief's timeline shows for it
(`spent_at`, `ran_at`, `since` or a `rule.applied`'s `live_at` when the event has one, else `at`), in UTC+9 as
HH:MM:SS, the only times the brief lets a bot write. A refusal made before anything was sent (`"local": true`: unknown tool, an argument the
spec does not take, a value of the wrong type or outside its enum) exits 2, an unreachable platform exits 3.

## The shell

Each side has a `shell` tool beside its API tools, offered only while the schema has that side's terminal
operation; the defence also has `ids_shell`, over `defence_ids_terminal`, on the Suricata sensor's host. It
is the shell a human player gets: the first call asks `attack_terminal`, `defence_waf_terminal` or
`defence_ids_terminal` for the SSH grant (a key for the platform's jump host and the box behind it), and each
command then runs as `ssh -o ProxyCommand="ssh -W %h:%p jump@<jump>" <account>@<box> <command>`, the learner
account on the attacker box or `analyst` on the WAF or the sensor's host. The answer is `{operation, ok, exit_code, stdout, stderr}`, or `timed_out` when
the command outlasts `timeout` (default 120 seconds). Each command is a new login, so `cd` and variables do
not carry over.

The grant is kept for the run (`run`), and dropped when ssh itself fails (exit 255) so the next command asks
for a new one. `call` and the one-line form are one process each, so each of them asks for the grant again and
gets back the one already issued while the box's address is unchanged. The bot needs `ssh` on its path and a route to the jump host; without `ssh`
the answer is local, with the code `ssh_unavailable`.

On the WAF, `analyst` can write the WAF files and run `sudo nginx -t`, `sudo nginx -T` and
`sudo systemctl reload nginx`. A reload goes live as nginx reloads it and prints only nginx's own output; the one
refusal for what the files would block is a `limit_req` below the round's floor, and a file that changes the
platform's logging, includes another file or is not a regular file is refused too. It is recorded as the next WAF
version as soon as the WAF's `waf-reload` notice reaches the platform, like a human's reload in the terminal. The
platform then replays the round's benign cases and the attacker's requests against that version in the background,
for the response mark, and shows nothing of it. A human defender's mistake is a WAF version of theirs whose `deny`
covers a customer's address, or that can refuse and whose replay refused a benign request; the platform puts that
version back to the one before it. An AI defender is never counted and nothing of its is put back.

On the sensor's host, `analyst` can write the rule file the topology names, read the eve log and run the rule
check, the rule reload, packet capture on the capture interface and `suricata -r` on its own capture under sudo
(`sudo -l` lists them); the IDS rules have no write API. The reload refuses rules that carry `config: logging`,
goes live otherwise with no other output; a reload is recorded as the next IDS version as soon as the sensor's
`ids-reload` notice reaches the platform.

## Plugging in a model

`run` takes `--provider package.module:factory`. The factory takes no arguments and returns an object with
`turn(system, tools, transcript) -> bots.provider.Turn`. `tools` is the side's tool spec list
(`{name, description, input_schema}`), and `transcript` is a list of plain entries:

- `{"role": "user", "text"}`: the opening, which carries the player's state;
- `{"role": "assistant", "text", "calls": [{"id", "name", "arguments"}]}`: what the provider answered;
- `{"role": "tool", "call_id", "name", "result"}`: the answer of each call.

The provider turns these into its model's own message format. A `Turn` with no calls ends the run; so does
`--turns`. Each entry is printed as one JSON line as it happens.

## Origins

The attacker plays from a set of source addresses (origins). An origin is spent when a WAF version the defender
reloads holds an nginx `deny` that covers it, at the moment that version goes live. A CRS rule's 403, a
ModSecurity IP rule and a limit_req spend nothing. A rate limit below twice the busiest benign customer's
per-origin rate is refused at the reload.

Every successful attack answer carries `remaining: {origin: {id, label, ip}, left, total, spent, origin_spent}`,
and every attack answer, errors included, the headers `X-Origin` and `X-Origins-Left`. A spent origin stays
worn: the box keeps the address and nginx answers it with the 403 of a `deny` or the 503 of a `limit_req` (another
status only when the defender sets `limit_req_status`), and `origin_spent` is true. Only
the player moves: `attack_choose_origin` (`{"ip": ...}`) wears the unspent origin named, `attack_next_origin`
the next unspent one after the worn one, and either stops the tool runs. A spent origin left behind is dropped
at the infra edge, open connections included; an unspent one left behind stays unspent and choosable. The bot
calls one of them itself after `origin.spent` for the address it wears, and may leave an unspent origin early
the same way. A spend is written when the defender's reload is recorded, at the moment that version went live.
When `left` is 0 every attack write answers `409 origins_spent` and the round ends.

## The attack baseline and what is scored

The attack bot's baseline is firing the declared cases with `attack_fire_case`. The score is the objectives the
attacker took, each marked for detection and response. Free actions (`attack_send`, tool runs, and shell traffic,
which the platform reads from the edge's record of every request) are attributed by source address and time
and appear under `free_actions` in the score. Objectives are lost
only when the target's own data says so: when `attack_state.takes_loot` is true some are values taken from the target and
submitted with `attack_loot`, and an objective the target judges by a change to its data falls when the change is made,
with nothing to submit (`attack_loot` answers `409 loot_not_taken` on a round that takes no loot). `attack_loot`'s description names the three shapes the target accepts (`{"<username>": "<hash>"}`,
`[["<username>", "<hash>"]]`, `[{"username", "hash"}]`, each hash copied whole); a single `{username, hash}`
object or dump text matches nothing (round 880: eight such submissions refused).

## The launcher

A seat made with `{bot: {step}}` is played by the `bots` compose service (`python -m bots.launcher`). It calls
`bot_run_claim` with the launcher key (`/run/secrets/bots_launcher_key`) and `wait_s` 25: the platform holds the call
until a run is queued (`bot_runs.queue` tells the waiting claims once the round's start is committed) or the 25 s pass,
then answers `204`, and the launcher asks again at once. Only a claim that failed waits `CR_BOT_RETRY_SECONDS` (5)
before the next, and with every seat busy the launcher waits for a run to end, not for a timer. A claim answers with the
round, the side, a
fresh player token, the step's model, budget, turn cap, pace and allowance, and, for defence, the watch interval (`watch_s`). Per run it
starts a relay on `127.0.0.1` and Claude Code behind it. The child gets the relay's address as `CR_PLATFORM_URL` and a
random run key as `CR_PLAYER_TOKEN`; only the relay holds the player token and swaps it in, so a call that goes
around the relay reaches the platform with the run key and is refused. The relay forwards everything else unchanged.
A call past the step's pace is held until its turn when that is at most 60 s away (`HOLD_MAX_S`, under Claude Code's
120 s command limit) and then sent, so a bot acts at its step's rate without waiting on its own; a call whose turn is
further off answers `429` with the code `pace_limited` and `params.retry_after_s`. An operation or a declared case the
step does not give answers `403` with the code `not_at_this_step`; the relay names the operation from the path decoded
once, as waitress hands it to Django, so `attack%2Fterminal/` is the terminal grant. Neither refusal reaches the platform. An
action is every call that is not a `GET`, and the three terminal grants; forfeit and the allocation heartbeat are never held back.
`bots.cli tools` hides the operations the step does not give (`CR_BOT_OPERATIONS`).

Claude Code runs in print mode with stream-json input: the launcher writes the system text, then the opening as
one user message. Each run follows the round's event stream (`GET /api/rounds/<r>/events/stream/`, through `bots/rest.py` with the
player token, from its newest event and again after the last event id when it reconnects): `round.ended` or
`round.judged` there runs a watch check at once, a `401` runs one too (the token is revoked), and the stream ends
once the round is settled. The paced checks below read nothing while the model is mid-turn, unless the stream is
down, when they read as before. An attack run stays open until the round ends too: at the same interval (30 s when
the step names none), while the model is between turns, the launcher reads `attack_state`; when a turn has ended
while the phase is `running` it sends one message saying the round still runs and to carry on, and when the phase
is `ended` it sends a last message asking for the intent note after `round_score` stops being `pending`. That last message, for either side, carries the
debrief's timeline rows of the bot's own actions (at most 60, read by the launcher; for attack its runs, requests,
commands, hand switches of origin, runs it stopped itself and refused loot (never a run the platform stopped), for defence its applies and refusals; never an
objective, the round's end, an alert line or the other side's row), each with its `id`, `screen_time`
(and `until`) cut to the second in UTC+9 as the timeline shows them and a run's `title`, with the case id and alert
counts left out. The intent note is no free text: it is one line per row the bot acted in, `<row id>: <item>`, a
short Korean item ending in ~함, ~음 or ~됨 on what the bot meant that action to do, never what came of it, naming no
time, count, counted word or status code (the row's denied address and version may be named). A defence
run stays open until the round ends: every `watch_s` seconds of its step (75, 30 and 10 at steps 1 to 3), while
the model is between turns, the launcher reads `defence_state`, `defence_alerts` and `defence_traffic` with the
player token and its own cursors and, when there is a new alert, a refusal, a source address not fed before or a
change of phase, sends one more user message listing them (at most 20 alerts and 20 addresses, with how many
more). Each check is timed from the start of the one before, so the cadence holds; it has 80% of the interval
for its reads, each read at most 5 s and no longer than what is left, and a read past that time is not sent.
A read that fails or is not sent ends that check without moving the cursors, so the next check reads the same
alerts again. Every check writes one line to the launcher log (`run <n>: watch check <s> s of <budget> s:` then
each read with `200` or `failed (<why>)`, secrets masked). A turn's end does not end the run. When the phase is `ended` it sends a last message saying to read
`round_score` and closes stdin, even when that check's alert or traffic read fails; when `defence_state` answers `401` (the run's token is revoked) it closes stdin at once. `defence_traffic`'s `next` names one timestamp, so it stays short however busy the round; the read hands the edge's record of the requests only up to 15 s before now, so a line Elasticsearch indexes late is still counted once. The run also ends when the step's turns (counted across messages) or budget are
spent (`error_max_turns`, `error_max_budget_usd`).

Claude Code has Bash and Write as its only tools. Bash is allowed only `python -m bots.cli` and
`sleep`, with `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1`: Claude Code 2.1.331 refuses a foreground `sleep` of 25 s or
more while it offers background commands, which a bot cannot read (rounds 877 and 878 had `sleep 28` to `sleep 45`
refused and polled `round_events` instead); Write only `.json` files at the top of its working directory (`Edit(/*.json)`), so arguments holding a quote reach
the CLI through `--json-file` and never through the shell's quoting (a raw `'` inside a single-quoted `--json`
leaves the command unparsed, and Claude Code refuses it). The brief tells the bot to put every value it writes
itself (a request, a payload, a shell command, loot) through `call.json`, and `--json '...'` only for values it
copies. After a permission denial, the text the bot writes before its next tool call is reported as a `denied`
note, which the debrief never shows, and when that turn ends the launcher tells the bot the call sent nothing and to
send it again through `call.json`. It runs with the read-only commands that could reach a
file or the environment denied, in `--safe-mode` with no setting sources,
from an empty working directory and a configuration directory of its own. One setting is passed on the command
line: `bashOutputMaxChars` 128000, so an answer such as `defence_waf_version` (about 42 KB) comes back inline; past
Claude Code's default of 30,000 characters it is saved to a file the child cannot read, since every file-reading
command is denied. So no CLAUDE.md, auto-memory, hooks,
skills or MCP servers reach it, and it never sees a checkout. The image holds `bots/` and `openapi/schema.yaml` only;
no cases, `expect` strings, target source or WAF roles are in it. The launcher runs as `launcher` and alone reads
the secrets; each child runs as one of `bot0`..`bot7`, its own uid with its own home, so one bot cannot read another
run's key. The Claude Code credential is `/run/secrets/claude_oauth_token`, passed to the child as
`CLAUDE_CODE_OAUTH_TOKEN`; with no credential or no key the launcher claims nothing. The bot's text, its calls,
the text it writes right after a permission denial, relay refusals and each safeguard stop (Claude Code's
"safeguards stopped the response" notice, a `model_refusal_fallback` with the model it fell back to, and the
`API Error` text Claude Code writes in the model's place, which is never shown as the bot's text) are
reported as notes (`bot_run_report`) with the player token, the run key,
the credential and any `sk-ant-` string masked, and the closing text, cost, turns and refusal count with
`bot_run_finish`. The refusal count is one per safeguard stop: the notice, the refusal event and the stopped message
of one stop count once. A stop leaves the session refused for good, since every later message carries the stopped
turn: with no fallback each message is refused (run 117 in round 877: seven messages in a row, each refused in two
turns), and when the session carries on the model declines every later message itself (run 152 in round 970:
45 notes asking the operator for a decision). So when a turn with a stop ends, in error or not, the launcher closes
that child and starts a fresh Claude Code session with the
turns and budget left, at most three times a run, whose opening is the engagement state and says to read
`round_events` from the start for what the bot already did, or, once the round has ended, asks for the intent note.
After the third restart a session that is stopped again is closed and gets no more messages, so the round runs to
its end with no word from that bot.
The model Claude Code started on, each result line and a failed child's error text go to the
launcher's log only, never to the run's notes. A child whose result says `is_error` (a revoked OAuth
token, say) finishes as exit `error`, no closing text, and the platform marks the run `failed`. The closing must be
Korean prose, judged per paragraph: a paragraph with fewer than one Hangul syllable per three Latin letters (code
spans and URLs left out) is dropped, and so is a sentence of the bot's own working talk (budget, turns, cost,
`pending`). Only an answer to the launcher's end message (or to its ask that follows) is the closing: a status or
progress note the bot ended a turn with before that never is. When the run is over with no such answer, the launcher
asks once for the intent note (a run whose turns or budget are spent, or whose token answers 401, gets no ask: its
input is closed); when nothing Korean is left of the
answer, it asks once more for the intent note in Korean before closing its input, and a closing still not Korean is
sent empty. Before `bot_run_finish` the launcher reads the debrief again and sends as `intents` only the lines that
name one of the row ids it handed the bot, the first line per row (at most 40); the raw closing is kept in the store
and for `writing`. The debrief shows each line beside its row (`timeline[].intents`, `{side, text}`, one per side),
and drops a line that is not Korean, is longer than 80 characters, names a Latin word no row shows, holds
a digit other than the row's denied address or its version number, a counted word (세 번째, 세 계정, 전체) or a result word (확보, 탈취, 덤프함, 잡음, 막힘), sits on a row that
is not one of that bot's own actions, says on an apply or refusal row that the step was started (시작함), or is the bot's working talk; it never shows the closing as text, and a bot text
note made of such lines is not shown as a note. A bot that writes no closing
in time is stopped as at `CR_BOT_RUN_SECONDS` below, its exit the round's end: the launcher counts from the watch check
that first read the round ended (before any retry of the debrief read), or from the 401 or the spent turns that ended
the run, and stops the bot 660 s (`CLOSING_WAIT`) less the watch interval, the 15 s a stop may take and 15 s for the
finish after that, so the finish lands within `CLOSING_WAIT` of the round's end (555 s for a 75 s watch, 600 s for the
attack's 30 s). The bot's own
notes (text, calls, refusals) are shown to staff only; a learner's debrief and record carry none of them. The debrief applies the same paragraph test
to each bot text note, removes a lowercase English gloss in parentheses after a Korean word and
writes the known Hangul spellings of English terms (디브리핑, 워드프레스, ...) in English. A run still going when its
round ends takes the round's end reason as its exit (`forfeit_attack`, `time_limit`, ...); until the launcher reports that run's finish (at most 660 s,
`CLOSING_WAIT`) its debrief line has `writing: true`, the debrief says the bot is still writing, and the debrief and
record pages read again when the round's event stream tells the run's status (`player.bot_run`, at the claim, a stop and the finish, and once more when `CLOSING_WAIT` runs out with no closing, from a timer the round's end arms, so a launcher that died does not leave the debrief writing) until the closing lands (round 901 opened with no closing for 90 s); the stream stays open until the round is judged and no run is still writing. A run that outlasts `CR_BOT_RUN_SECONDS` (two hours) is stopped as `timed_out`: SIGTERM, which
`sudo` passes on, then after 15 s SIGKILL to every process of the run's `botN` uid; a launcher that
restarts marks the runs it held `launcher_restarted`. `CR_BOT_RUNS_MAX` runs at once: 2 in `compose.yaml`, and on the cloud `platform.bot_runs` of `cloud.yaml`, which a rebuild and `up --refresh` write into `/opt/cr/.env`. Each run at once plays as one of the image's eight bot users (`bot0` to `bot7`), so 8 is the most: `cloud.yaml` refuses more, and the launcher logs a value above its users (it plays as many as it has) or below 1 (it plays the default 2). The platform reads the same `CR_BOT_RUNS_MAX` with the same bounds and refuses a round's start with `409 bot_runs_full`, starting nothing, while the runs queued or running for running rounds, the runs still writing their closing and the bot seats of other rounds being started already fill it together with the new round's bot seats.

Every approved account may open a round with a launched bot, while the bots run on one person's Claude Code login.

The service reaches the platform as `http://platform:8000`, so the platform's `DJANGO_ALLOWED_HOSTS` names
`platform` (the platform stack writes it); without it every claim answers `400` and no bot starts.

## Errors

Every refusal is `{errors: [{path, code, line?, params?}]}`. Codes a bot meets:

| Code | Status | Meaning |
|---|---|---|
| `not_signed_in` | 401 | no or unknown player token |
| `not_a_player` | 403 | the token is not a player of this side of this round |
| `invalid`, `required`, `max_length`, `invalid_choice`, ... | 400 | a field error at `path` |
| `unknown_case`, `unknown_tool`, `unknown_run`, `unknown_origin` | 404 | no such declared case, tool, tool run or origin |
| `round_not_started` | 409 | the round is not running yet |
| `round_closed` | 409 | the round has ended; reads still work for 15 minutes |
| `round_running` | 409 | the score is read only after the end |
| `origins_spent` | 409 | every attack origin is spent |
| `origin_blocked` | 409 | the origin chosen is spent |
| `attacker_unavailable`, `tool_unavailable`, `range_unavailable` | 503 | the attacker box or the range is not answering |
| `sensor_unavailable`, `waf_unavailable`, `elastic_unavailable` | 503 | a sensor, the WAF or the alert store is not answering |
