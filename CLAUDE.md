# fsl-project-mvp

A training range for club members about to run the club's servers, which AI
agents and bots attack all the time: an AI agent attacks a web app, the learner
defends it with Suricata and ModSecurity while normal customers keep using it,
and the platform marks, for each objective lost, whether the defence detected
and responded. The marks are feedback for the debrief, not an evaluation:
there is no pass or fail (2026-12-07, the user's ruling). Newcomers are the
learners, after they have finished the club's lessons: the range is where they
play attack and defence as in real operation, not where a newcomer starts
(2026-12-08, the user's ruling); existing members write problems, read results and play the other
side. A learner may take the attack seat to see how attacks come in; the
centre is defence. The range covers web attacks. This repo is the product. It is submitted to FSL as a finished version first,
then runs stably for a year, and after that moves, with more people, to a
private repository (2026-11-29, the user's ruling). Work stays fast — build it,
measure it, keep what survives, write down what did not; a Django replacement
was built in full, measured and discarded in a day — and stable operation is
part of the goal: what is built must keep running for a year without the
session that built it. Scale: 1 person at once at the submission, up to 3
before it; after it, more servers for about 10 (2026-11-29, the user's ruling).
AI writes the code, so what was built wrong, and the structure itself, must
stay quick to replace (the same day).

## How work runs here

This session is the orchestrator. You state a goal in plain language; the
session scopes it, runs the stages (workflows, subagents), keeps docs matching
the code, and reports. The procedure is the `orchestrate` skill; invoke it when
work starts.

Two review gates, and only these two stop the run:

1. Before building — present a short plan or spec and wait for approval.
2. Before a version goes to `main` — present what changed, visually
   (diagram, table, not walls of prose), with the verification evidence, and
   wait for approval.

Between the gates the session works on its own: report progress, do not ask
"continue?". Stop early only for a real blocker or a decision that changes what
the product does. The code may be replaced at any time, so commits, branches,
tags and pushes to `dev` and to working branches need no gate: push a verified
state to `dev` as a fast-forward, keep as many branches as the work needs, and
tag a version (`vMAJOR.MINOR.PATCH`) when a verified state is worth keeping.
`main` holds only the best version: a tagged state that passed the final
check of the `release` skill (its step 4), a live review round with no score
finding and no broken finding, and a docs review that found no document out of
step with the code, moved there as a fast-forward after gate 2. Never
force-push `dev` or `main`. A wording finding goes to the backlog and does not
keep the review loop going (2026-11-29). Before the tag, every known defect, wording included, is
fixed or carries the user's own deferral quoted in the `docs/STATE.md`
backlog; `bin/release-check` refuses the tag otherwise (2026-11-30).

Do not ask; decide and report: deploys, test scope, internal names, doc
tidying, slot cleanup, creating a test player account, wording that follows a
recorded rule. A decision that is the user's goes to the chat as a choice
(AskUserQuestion): each question says what is decided and its effect, its
options carry a recommendation, the recommended one first with its basis, and
there are at most three questions (2026-12-06: "결정 필요한거 채팅으로 그냥
해라 내가 선택해야하는데여기서 그냥 바로 하는게 낫지"). Work that does not
depend on the answer keeps running. Why: the user directs and does not want to
be pulled into engineering choices (2026-10-04: "계속 내가 계속이라고 말 나오게
하지좀 마"); a real ambiguity in the user's own order is still asked
(2026-12-01: "물어볼꺼 있거나 애매한거는 물어봐줘").

Hooks hold the rest (2026-11-28, `docs/DECISIONS.md`): `.githooks/pre-push`
(`git config core.hooksPath .githooks`) refuses a push to `dev` whose merge
with `origin/dev` fails `bin/verify --changed`, a push to `dev` or `main` that
is not a fast-forward, deleting `dev` or `main`, and a push to `main` whose commit carries no `v*` tag
that `bin/release-check` passes, and `.githooks/commit-msg`
refuses a message naming `Claude-Session:`, `Co-Authored-By` or a claude.ai/code
link (CI checks the pushed commits the same way); a delegation is denied unless
its brief names `~/.cache/fsl-work/facts.txt` written by `bin/facts` in the
last 30 minutes; a stop is blocked while a `끝남` row of
`~/.cache/fsl-work/user-orders.md` has no `검사` or one marked `fast` that fails
(`bin/orders-check --fast`; the release runs every row); a
`Replaces:` line in `docs/DECISIONS.md` fails the unit tests while the old form
is still written. Since 2026-11-30 a version goes to `main` only through the
`release` skill: a `v*` tag push is refused without its record, while a
`docs/STATE.md` backlog item lacks a quoted user deferral, while a `진행` or
`남음` order row lacks `미룸: 사용자 MM-DD "<quote>"` (2026-12-06), and while a user
ruling lacks its order row (`bin/release-check`); a stop is also blocked by a quoted ruling with no order
row or a `검사` on `pvp-check` files or on files under `/tmp` or a scratchpad; briefs reaching `/opt/cr` must forbid
chown, and so must a message to a running agent (SendMessage);
`pgrep`/`pkill` run with `-f` or `--full` are denied; questions are held to three, each
recommendation with its basis (the table in that entry). Since 2026-12-05
`.claude/hooks/open-checks.py` holds a stop while a failed request has not been
resent with `.claude/bin/probe` (or answered 2xx; a failed ssh only by a
later ssh that connects), a task ended with failed agents is not named in the
reply, or an item an agent returned
as unchecked has had no command run on it (two hours at most; the same open
items hold a stop once in a row and are checked again at the next reply), and sends back an
agent report whose unchecked items carry no command it ran and no reason (check
14). Since 2026-12-12 `.claude/hooks/before-question.py` refuses an
AskUserQuestion unless `~/.cache/fsl-work/questions.md`, written in the last
30 minutes, holds a section per question header: the mechanism and how the
case can happen, each a file:line and a quote that this session's own Read,
Grep or Bash output showed (or a `코드 없음:` line saying why no code decides
it yet), a numbered scenario of three steps or more told from the code it
cites (read, not run), a motive tagged `[실수]` (a learner by accident in
play), `[일부러]` with what a learner gains in play, or `[설계]` for a
no-code choice (`[시스템 파괴]`, only someone out to break the system, or a
gain that is only a debrief mark refuses: not a learner's problem, not
asked), and the nearest rule quoted from CLAUDE.md, DECISIONS or
user-orders; the question itself tells the record's steps word for word, no
code names, at most three questions a call with the recommended option
first, and no more than 450 characters; the hook checks this form, not
whether a claim is true. Since 2026-12-15 (user-orders #214, DECISIONS) a
question the user answered by asking back ("뭔 소리야", "다시", "풀어서",
no option picked) stays theirs until asked again under its header: a reply
saying it was not one to ask, or a question saying nothing is left to decide,
is refused; a question is also refused when it asks to build without saying
what changes in the result (O/X, 결과), uses the platform's own words (자유
행동, 선언된, 마커, 이름표, 소진) without their meaning, repeats an answered
question word for word, or tells a button step without a `front/` citation in
that step; a reply closing a design with "불가" or "어차피 … 있어야" is refused;
`.claude/hooks/before-publish.py` refuses a page with more than 60 text blocks
over 200 characters, and `.claude/hooks/before-drive.py` a Drive file made at
the root other than `FSL`. Since 2026-12-15 the publish hook also refuses a
page whose colours are not from a reference palette it declares
(`<meta name="palette">`, a file under `~/.cache/fsl-work/palettes/`), or that
holds a gradient, grey text, a coloured glow, a faint black card shadow, text
under 4.5:1 or too many accent colours (DECISIONS 2026-12-15: "너의 색감은
슬롭이니까 따로 뭐 레퍼런스를 가져다가 하라고"). Each hook was added
because a written rule had not stopped a mistake, and each refuses one narrow
thing; its message says why. When its words seem to ask for more (stop all
work, ask, wait), do what the user evidently wants: on 2026-12-03 an Esc
pointed at a wrong map background, not at the work ("니가 배경 이상하게 해서
내가 끊은거잖아!!").

Replies are short — the result and the reason, no restatement, no analogy;
detail goes in the commit and `docs/DECISIONS.md`. Documents and replies carry
no commit SHAs: `git log` holds them and a merge or rebase changes them; say
what changed in words and name a version by its tag (2026-11-18, the user's
ruling). Use the words practitioners
use and do not invent terms; when the field already names a thing, quote a
primary source rather than your own sense of the vocabulary.

## Working language

Reply to the user in Korean. Chat replies carry no slop (the list in the
output style); run the `humanize-korean` skill only when a long reply needs it
(2026-11-20, the user's ruling). Repo files may be written in Korean or English;
no test restricts where Korean appears (2026-11-20, the user's ruling).
Code carries no comments in any language.

The product itself is Korean-only: everything a learner or operator sees in
the console and on the learner map is Korean, and there is no English version
or language switch. This is about the product, not the working language.

The Korean the console shows lives in `strings/console.json` (bundled into
`front/`; the API sends stable English codes and the front end maps them
here) and `strings/server.json` (the Kibana gate page, read only by
`cr/strings.py`). Leave them unread unless you are editing them.
Problem text is Korean too, but it lives only in database rows,
written through the staff API and moved between stores by its export and
import; no seed, fixture or migration carries it, and test fixtures are English
placeholders (`platform/testing/factories.py`). Wargame text follows the same
rule: a wargame and its versions are database rows written through the staff
API, and the two examples reach a store as export documents in the repo
(`wargames/w1/wargame.json`, `wargames/w2/wargame.json`), imported by
`bin/cloud up` into a store that holds no wargame version, live or deleted,
and checked there; every
database test imports the same two documents and marks them passed
(`example_wargames` in `platform/tests/conftest.py`), so those tests read
their Korean names and no fixture writes its own.

The committed contract is `openapi/schema.yaml`, which `bin/verify` exports
with `manage.py spectacular`. `bots/`, `test/` and `bin/` call it by
operationId through `bots/rest.py`, with no generated client
(the readiness probes on `/api/auth/csrf/`, plain urllib in
`bin/platform-rebuild` and curl in `bin/verify`, are the exceptions). Only
`front/src/api/schema.d.ts` is generated from it (`npm run types`, in
`bin/verify` and in the platform Dockerfile's node stage before it builds
`front/`), and it is not committed, because the generator writes comments and
the no-comments rule has no exception for them.

Before writing or changing Korean text a learner or operator reads (strings, problem texts, bot prompts, review briefs that judge wording), load the `korean-ui-wording` skill (`.claude/skills/korean-ui-wording/`); every delegation that touches such text names it.

Korean text is written Korean-first: from the meaning, not translated from the
English sentence, in the usage of Korean security practitioners rather than the
National Institute of Korean Language's norms.

## How the score works

The score is what the red team took: the target flips its own ground truth when an objective
falls — for a loot objective, loot that exactly matches the round-start snapshot of
its secret — and the result is which objectives were lost, each with two
marks, detection and response, each O or X, on the result and the debrief; no
learner screen shows points or a sum (2026-12-03, the user's ruling), and objectives
carry no difficulty: the numbers are deleted from the data, the API and every
screen (2026-12-08, user-orders #186). 판정 is whether the DB was taken; 대응 is
whether the defence blocked it before the data left (2026-12-11, user-orders
#193: "게임에서의 승패 판정은 DB를 털었냐가 판정이고"). So a looted objective falls
when its data left: the end of the attack request or tool run whose kept answer
held the submitted values, a run ending with its last request the WAF let
through (else the end of the last attack before the submission that the WAF did
not refuse with a 403, 429 or 503, else the submission, which is kept apart),
and "before it fell" below means before that moment. The result lists the lost
objectives first and then the kept ones, each in the order the wargame's
document writes them (`objectives`). An objective's attack actions
are every action, before it fell, from each attacker origin that sent an
attack before it fell: a declared attack case, or an action whose alert
survives `expect`; when no origin did, every attacker origin that sent
anything before it fell (2026-12-03). An objective the target's `check` judges (a change
on the target) whose change overlaps
an action keeps that action's span instead, less the actions that started
after the change (2026-12-12), together with every send of the
objective's own declared case before it fell, refused or not, so the origins
that sent its attack are its own (review r21 A1), and an action that is another
objective's declared case (an attack request of the wargame's document whose
`objectives` names that other objective and not this one) is never this
objective's (review r19 A1). Detection is O when any of those
actions drew an alert that survives `expect`; the sensor reads the plain leg
between the range's TLS edge and the WAF, so an IDS alert on a request the WAF
then refused counts (2026-12-11, the user's ruling: "탐지 맞지"). Response is O when, before the
objective fell, an origin those actions came from was spent by a `deny` (a WAF
version the defender reloaded holds an nginx `deny` that covers it, and the
origin is spent the moment that version went live, whether or not a request
met the deny; `limit_req` spends nothing, 2026-12-13, user-orders #210:
"reload 순간 (추천)"), or a WAF version went live after the first
alert of those actions, whether or not it survives `expect` (after the first
action when none drew an alert, 2026-12-12), whose
replay test refused none of the round's benign cases and that counted no
mistake (2026-12-13), replayed those actions'
own requests under fresh markers, and the WAF refused the attack among them: every replayed action with an
alert that survives `expect`, or every replayed case attack when none has
one, or any one when only free requests were replayed. An action `limit_req` refused live (every
request of it the edge recorded a 429 or 503 with no upstream answer) is not replayed
(2026-12-11); a tool run or a declared tool case is not replayed either
(2026-11-22), and a free POST, PUT or PATCH from the edge's record is
replayed without its body and left out of the judgement (2026-11-25). An IDS version never counts: the IDS only
alerts. The time from the objective's first attack action to the first
response is reported beside the marks, a number whenever response is O, in
whole seconds rounded up and never under 1 (2026-12-03). The platform never decides whether an attack succeeded — the
target's own stored data does. The final judge runs on a timer the end arms
once its last reads are done, `CR_JUDGE_AFTER_SECONDS` after the end, and
judges only once the range's logs have reached the end: a line of kali's
command record stamped at or after the end is in Elasticsearch (the end's
reads mark it at once, kali every 30 s, and the infra sends every line to
the collector through one queue in the order it took them), asked again every 5 s and judged anyway
`CR_LOGS_WAIT_SECONDS` (300) later, its `round.judged` then saying
`logs_caught_up: false`; a range close keeps the stack as long (2026-12-16,
user-orders #217). It first replays every WAF version reloaded in the
terminal not yet replayed (waiting while another replay holds the scratch
instead), checks again whether a third mistake came first, and then judges;
until then the score is `pending` (2026-12-13). The attacker's requests it uses (the fall time, the
free actions, the replay's list and the actions `limit_req` refused, the
mission steps and the traffic view) come from the edge's record: the edge on
the infra VM ends the sites' TLS and passes every request to the WAF, so it
sees each one with the WAF's answer, and it records every request it passes
or answers itself with that answer and the site's own status, which the WAF
names in `X-Upstream-Status`, in `logs-edge-<slot>`, an index the defender's
Kibana does not show. Nothing in the platform reads the WAF's access or error
log; they reach the defender's Kibana. ModSecurity's audit records and
Suricata's alerts stay the alerts (2026-12-13, user-orders #210: "WAF로그를
왜읽어? 읽으면 안돼", and after the capture-point map "edge 로그 (추천)").

An alert survives `expect` when its signature does not also fire on benign
traffic and, where the case names a substring its signature should match,
mentions it; so an action with no `expect`, a free action among them, is
detected only by an alert whose signature no benign request drew. The
edge's record of a request the WAF refused itself with a 403 (a `deny`; a
request ModSecurity refused has its audit record) is no alert: it stays in
the alert list, and the WAF's access line of it in Kibana, but counts neither
for detection nor as the first alert (2026-12-12); nginx's own 400 for a
request it could not parse, at the WAF or the edge, is one (2026-11-16). A
free action (a request, tool run, command or site-pane request with no
declared case, or a request in the edge's record from one of the round's
attacker origins, current or spent, that no marker of an action sent from
that same origin names) is attributed to objectives by its origin like a case, and
the result page counts it apart under `free_actions`.

There is no per-case TP, FP, FN, TN score and no screen shows one (2026-11-29, the
user's ruling). The benign cases still matter: after each WAF version the
defender reloads goes live, the platform replays every benign case of the
round and the attacker's requests against it in the background, and a
version whose replay refused a benign case (or a benign case with no
recording) earns no response. The reload itself is plain nginx: it goes live
and the terminal prints only nginx's own output, no list of requests and no
mistake count; the defender learns what it refused from the logs, as in real
operation (2026-12-06, the user's ruling: "실전에서 뭐뭐떄문에 안됐다는건 나중에
전화오고 로그로 그때 아는거지"). The platform then tests the live version by
the mistake rule below, and when the test counts a mistake it puts the
previous version's files back on the WAF and reloads nginx, as long as the
WAF still runs the failed version's files, the defender has not reloaded
since and the round runs, logged as `rule.rolled_back`; the put-back is the platform's own write, never a
defender version, a mistake or a response, and the terminal shows nothing of
it (2026-12-13, user-orders #210: "reload를 해서 실패하면 자동으로 이전 꺼로
백업"). nginx's own `nginx -t` in the wrapper keeps files it rejects from going
live, so nothing is put back for those. The one refusal for what the files would
block is a `limit_req` below the wargame's floor, refused before it goes live,
naming the floor, counting nothing. Apart from it the reload wrappers refuse,
counting nothing, a change that would blind the platform's own records: on the
WAF a defence file that sets what nginx or ModSecurity logs or the client
address they log (`access_log`, `log_format`, `error_log`, `set_real_ip_from`,
`SecAuditLog`, `ctl:audit` and the like), includes another file, or is not a
regular file; on the sensor a rule with `config: logging`. A reloaded version
that holds such a change anyway is put back to the previous one and logged as
`rule.refused` (2026-11-22). Otherwise an IDS reload goes live with no test, no
replay and no warning. The
console has no rule pane and the API no rule test call; the terminal and
Kibana are where the defender works (2026-12-06).

Every round's WAF starts in `DetectionOnly`, unless the problem's staff posture
sets `SecRuleEngine` itself: CRS logs and alerts, so detection works, but
refuses nothing until the defender sets `SecRuleEngine On` in
`crs-setup.conf`; nginx `deny` and `limit_req` refuse in either mode. A human
defender's mistakes are counted (2026-11-29, the user's ruling) when a WAF
version of theirs reloaded in the terminal goes live, never read from the WAF
log (2026-12-13, user-orders #210: "WAF로그를 왜읽어? 읽으면 안돼"): the
version counts one when its nginx `deny`, or its ModSecurity `@ipMatch` while
the engine is On, covers a customer address (the customers' program,
`sandbox/customers.py`), checked as soon as the version is recorded, or when
it can refuse (the last `SecRuleEngine` On or none named, `ctl:ruleEngine=On`,
or an nginx `deny`, `limit_req`, `limit_conn` or `return`) and its replay of
the round's benign recordings got a 400 or 403 the WAF made (a 429 or 503
counts nothing); one per version, at the moment it went live (the user,
2026-12-13: "바로 차단하는 모드에서는 WAF에서 테스트 전에 목업 날린거에서 죽으면
바로 깎이고, … 바로 차단 아니면 deny IP 기준이지"); the round's starting
version, the platform's own writes, a reload that leaves the files as they
were, attackers, crawlers and an IDS change never count (2026-12-06, "실제
고객이 막혔을 때"). A mistake found late still counts at that moment: the end's
reads check every terminal version again and the judge checks again after
its replays. The customers replay the round's benign requests (`benign_requests` in
the wargame's data), so a wargame that lists none has no customers and counts
no mistakes (2026-12-09, user-orders #187); w1 and w2 both list theirs, w2
its seven `corp-normal-*` (user-orders #189). The third mistake ends
the round as `defender_failed` (방어 실패), and `scoring/` records every
objective not yet lost as lost without a response, marked `penalty`, with
no weight. A penalty loss is the platform's rule, not
the target's ground truth, and the score and
debrief say so. An AI defender is never counted.

## What must not break

- `test/` stays green, in particular attack cases draw alerts that survive
  `expect`, and benign cases pass the rule test of the round's own rules —
  attacks detected, benign traffic passes. That is the hypothesis.
- The benign requests of the example wargames stay (`benign_requests` in
  `wargames/w1/wargame.json` and `wargames/w2/wargame.json`, held by
  `test_every_example_wargame_keeps_its_benign_cases`); deleting them lets a
  rule that blocks everything pass its rule test and makes the platform
  pointless.
- The target decides whether it was beaten; never mark an objective from the
  platform's own belief about an attack. The one exception is the
  `defender_failed` penalty, a rule of the game recorded with `penalty` set and
  shown as such, never as the attacker's achievement. The objective layer's value is that
  its ground truth is orthogonal to the detector.
- The isolation seams hold (paths under `platform/`):
  `telemetry/elastic.py` is the only file that knows Elasticsearch, the
  ingest pipeline and the edge's request record (`logs-edge-<slot>`, the
  attacker requests the judge keeps) included, and nothing in the platform
  reads the WAF's access or error log: only `sandbox/kibana.py` names them,
  for the defender's Kibana views (`platform/tests/seams/test_waf_log_unread.py`);
  `sandbox/suricata.py` the only one that knows the
  Suricata process (rule file, `-T`, the offline `-r` run, reload, packet
  capture); `sandbox/crs.py` the only one that knows the CRS/ModSecurity
  configuration, the nginx reload and the scratch test instance;
  `sandbox/kibana.py` the only one that knows the Kibana API;
  `sandbox/openstack.py` the only one that knows the OpenStack API and the
  only one that reads the stack's live wiring the learner map draws from
  Neutron (`sandbox/wiring.py` parses it,
  `sandbox/topology.py` names it for the learner, filtered by side);
  `sandbox/edge.py` the only one that writes the infra router's nftables
  `pool` and `spent` sets and hands its edge the sites' certificate
  (`edge-certificate`); `sandbox/jump.py` the only one that knows the
  platform sshd's jump grants and the per-player key in a box account's
  `authorized_keys`; `sandbox/attacker.py` the only one that knows the
  attacker box (origins, `set-origin`, `set-peer`, the audit records of its commands, the tool
  image, stopping runs); `sandbox/vpn.py` the only one that knows WireGuard
  (key pairs, the profile text, the UDP relay's port map);
  `sandbox/customers.py` the only one that knows the
  customers' box (`cr-customers.service`, the `cr-users` account, the
  customer addresses); `sandbox/notices.py` the only one that knows the
  boxes' notice line (`cr_notice`, its form and the port 5141 it arrives
  on); and `scoring/loot.py` (the judge file
  `/opt/range/reset`) and `scoring/effect.py` (`/opt/range/check`) the only
  ones that read the target's ground truth. Keep them the only ones, so one part can be replaced the same day. `platform/tests/seams/test_isolation_seams.py`
  holds one pattern per seam (packet capture, the nftables sets, the node
  names `cr-kali`, `cr-waf`, `cr-infra`, `cr-target` and the log index
  patterns among them), scans `platform/`, `front/src`, `bots/`, `test/` and
  `bin/`, and holds the closed list of exceptions below; it fails when the
  two lists differ.
  Known exceptions in code today; do not add more:
  `cr/config.py` holds the defaults the seams are handed (the CRS exclusion
  files and the nginx reload for `sandbox/crs.py`, the node names for
  `sandbox/attacker.py`, the log index pattern); the
  acceptance driver `test/plays.py` writes CRS rule text into the WAF
  files over the WAF terminal; the acceptance
  checks of Elasticsearch's own set-up, `test/test_event_time.py`,
  `test/test_geoip_durable.py`, `test/test_origin_placement.py` and
  `test/test_waf_geolocation.py`, read Elasticsearch directly, and
  `test/test_event_time.py` searches the log index pattern; the
  acceptance check of the objectives, `test/shared_rounds.py`, reads the
  target's ground truth to hold the score against it; in the common range
  `deploy/range/topology.yaml` the sensor device
  `cr-ids` names the rule file and reload command `sandbox/suricata.py` is
  handed, and the WAF device `cr-waf` the `files:` and nginx reload
  `sandbox/crs.py` is handed; `platform/nginx.conf` names the Kibana API
  routes it refuses, hands every other API call inside a space to the
  `kibana-gate` view and answers Kibana's `api/spaces/space` lookup itself;
  `platform/entrypoint.sh` starts `vm-terminal.sh cr-kali attack`,
  `vm-terminal.sh cr-waf defence` and `vm-terminal.sh cr-infra ids` and
  creates the jump host's `authorized_keys`;
  `deploy/roles/infra/edge.nft` declares the `pool` and `spent` sets
  `sandbox/edge.py` fills; `front/src/panes/Kibana.tsx`
  presets Kibana's localStorage keys. `docs/ARCHITECTURE.md` keeps the table.
- The dependency graph holds: `platform/tests/seams/test_imports.py` checks
  the layers and import rules of the design (`domain/` imports only the
  standard library; a seam imports no Django and no unit; `attack` and
  `defence` never import each other; only `scoring/` appends
  `objective.lost`; across a unit or training-part boundary only that part's
  surface modules (`SURFACES` there) or a lower layer's models), by AST and
  over model foreign keys and migration dependencies. A new module under
  `platform/` must be given a layer there.
- Fixed by the user: OpenStack, Docker, Suricata, nginx, Elasticsearch.
  Everything else may be replaced if it shrinks the project without breaking
  the above.
- Every UI action is a REST API first: there is one attack API and one
  defence API, and every client builds its calls from the committed
  `openapi/schema.yaml`: `bots/`, `test/` and `bin/` through `bots/rest.py`,
  `front/` through the types generated from it. A bot
  player reaches exactly what a human player reaches, under the same permission
  class — this is what lets an agent take the human's place. `front/`,
  `bots/`, `test/` and `bin/` never import `platform/`, except that
  `bin/platform-rebuild` loads `platform/sandbox/cloud_config.py` by its path
  (`PLATFORM_LOADS_ALLOWED` in `platform/tests/seams/test_imports.py`).

## Verifying

Run only what a change needs: `bin/verify --changed` (the tests the change
reaches, `--live` for the acceptance modules it reaches) while working and
before a push. The final check is the `release` skill's step 4
(`bin/verify --fast`, then acceptance in groups under an hour each).
`bin/verify --fast`, the full `bin/verify` and `bin/acceptance` without
`--only` refuse to start unless `CR_FINAL_CHECK=1`, set by hand only after a
review round found nothing; the CI workflow `tests` sets it for its own
`bin/verify --fast` on every push to `dev`. A run past an
hour stops and prints "1시간 초과: 오류로 보고 원인을 찾을 것". Why: full
runs after every small fix took whole days (the user, 2026-11-27: "제일 느린걸
왜 계속 조그마한 일에도 하는거냐"); a change that reaches no test needs no run.

## Gotchas

- `platform/` is not a package — `platform` is a stdlib name; never add
  `platform/__init__.py`. Run Python with `platform/` as the working directory
  (same for `test/`).
- No comments or docstrings in code (Python, shell, TS/TSX/JS), in
  `platform/`, `front/src`, `bots/`, `bin/`, `test/`, `deploy/` and
  `wargames/` alike; name things so the code says what it does. Why: an
  AI reading a comment guesses the logic from it or passes over the part
  that matters, instead of reading the code (the user, 2026-12-04).
  Exceptions: `deploy/suricata/rules/`, where a commented-out rule is how a
  rule is disabled, the header Django writes into generated migrations, and
  a script's shebang. YAML data and config files may carry comments
  (`platform/training/traffic/customers.yaml`,
  `deploy/openstack/cloud.example.yaml`).
  `platform/tests/seams/test_no_comments.py` scans Python (comment tokens
  and docstrings), shell (trailing comments and Python fed to a heredoc
  included) and TS/TSX/JS.
- `platform/domain/` is the pure core: the game rules as functions over
  frozen dataclasses, tested by `platform/tests/domain/` with no Django in the
  process. Services raise `cr/errors.py` domain errors and never build
  responses; `cr/handler.py` maps them to the one error shape.
- The target has no public address and no published port; attack cases are
  fired from the attacker box inside the range (`training/attack/cases.py`),
  benign cases from the customers' program on the infra VM
  (`sandbox/customers.py`). A learner reaches the target site from their own PC only
  through the round's kali: the account's WireGuard profile, attached to the
  human attack seat while its round runs, or the SSH config the access page
  shows; that traffic leaves kali under its current origin and is counted as
  the attacker's (DECISIONS 2026-11-24).
  The product runs only on OpenStack: the range is one Heat stack per allocation
  (`cr-slot-<n>`: the VMs kali, waf, infra and target on the stack's own
  Neutron LANs; kali, waf and infra boot from role images baked from
  `deploy/roles/` into Glance, the target from the wargame's own image,
  `image` in its stored document, baked by `docs/WARGAME-GUIDE.md`), built when a learner presses a wargame with no ready range of it
  and deleted when the allocation closes; `compute.pool` keeps that many
  ready per wargame (0 by default), built again after a close only for a
  wargame short of its count (`docs/DECISIONS.md` 2026-12-09); `<n>` is
  the reused stack number (`docs/ARCHITECTURE.md` glossary), and the platform
  VM runs the shared control plane from `compose.yaml`. Bring-up
  pulls prebuilt images from GHCR (built by `.github/workflows/images.yml` on
  push to `dev`): `docker compose pull && docker compose up -d` starts the
  control plane (it registers the Elasticsearch ingest pipeline; no service
  holds the Docker socket; the `bots` service claims bot runs over the REST
  API and launches one Claude Code child per run, `bots/README.md`). The
  `platform` container's one process holds every timer (`cr/clock.py`, armed
  by `training/round/deadlines.py` and armed again from the store at start:
  round ends, the benign passes, the judge, allocation expiry, slot builds and
  deletes) and hears the boxes' notices; there is no `refill` service and no
  loop that reads the rounds (2026-12-13, user-orders #210). Local development runs the unit tests, not
  the range. The `build:` keys stay because the CI build test checks them.
  While reviewing, a deploy refreshes the platform VM in place:
  `uv run bin/cloud up --refresh --ref <ref>` moves its checkout to the ref,
  pulls the ref's images and recreates the platform's containers, keeping the
  store, the volumes and every file's owner. A changed role image, range
  flavor, `compute.pool` or `compute.max_ranges` goes by a plain
  `uv run bin/cloud up`, which writes them to the platform VM's
  `/opt/cr/openstack.env` and recreates `platform`, and an idle
  slot stack built from other images or flavors is built again. The deploy
  that goes to gate 2, and a change of `deploy/openstack/platform.yaml` or the
  platform flavor, rebuilds the VM: `bin/cloud up --replace`
  (`bin/platform-rebuild`, then the pool converges; a slot stack rendered from
  the same template, images and flavors stands through) (2026-12-02, the
  user's ruling; 2026-12-08);
  the whole cloud side comes up with `uv run bin/cloud init` (admin, once)
  and `uv run bin/cloud up` from `deploy/openstack/cloud.yaml`, the one file
  of cloud-specific values (no secrets; init writes it from
  `cloud.example.yaml`), signing in with the `~/.config/openstack/clouds.yaml`
  entry it names; the cloud holds the stock Ubuntu 24.04 cloud image, uploaded
  as is, and the three role images `compute.images` names (`cr-<role>-bake1`
  by default). OpenStack procedures are in
  `docs/OPENSTACK.md`.
  `README.md` has the ports, `docs/ARCHITECTURE.md` the file map and the isolation seams,
  `docs/specs/` the historical 2026-11-19 design. Each fact has one place:
  open work is a row of `~/.cache/fsl-work/user-orders.md` (documents name it
  "user-orders #n"), the current state `docs/state/now.md`, past deploys the
  table in `docs/STATE.md`, the rules in force the top of `docs/DECISIONS.md`;
  `README.md` and `docs/ARCHITECTURE.md` point to a rule there rather than
  restate it.
