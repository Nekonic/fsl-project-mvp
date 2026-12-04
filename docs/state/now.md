# Now

What the cloud runs and what was checked on it, kept short; this is the one
place for the current state. Open work, each item once, is the order list
`~/.cache/fsl-work/user-orders.md` ("user-orders #n" below). Earlier deploys
are the table "Past deploys" in `docs/STATE.md`; rulings are in
`docs/DECISIONS.md`, the rules in force at its top; problems in
`docs/TROUBLESHOOTING.md`; the current design in `docs/ARCHITECTURE.md`;
detail in `git log`.

Updated: 2026-12-02 (UTC+9, about 11:40).

## What the cloud runs

Since 10:17 UTC+9 on 2026-12-02, `dev` with the review round 14 fixes: an
ended round's WAF and IDS panes read the round's own last applied version,
not the slot's live files; each debrief tool line names its tool and its
case or run; a ModSecurity block logged in the second a blocking WAF version
went live counts with that version; the bot child runs with background tasks
off and the relay holds a call whose pace turn is at most 60 s away, a
session refused for good is restarted (at most 3 times) so the bot still
leaves a closing, one safeguard stop counts once, and the debrief column
reads 모델 거절; the next round link carries both players' account names;
a range where an objective fell offers its return instead of a next round;
a range being returned says so; the pcap note and the step labels are
rewritten. Problems 17 and 20 say a mistake is not counted again only for
the same content (staff API, revisions 8 and 9). Same role images as before
(`cr-kali-bake9`, `cr-infra-bake6`, `cr-waf-bake8`, `cr-target-bake5`).
`bin/cloud up --replace --ref dev` exit 0 in 17.5 min after a store backup
(`~/.cache/fsl-work/backup-safe/store-20261202T095810+0900.pgdump`);
`arm.sh` after. The platform stack is `cr-platform`; the pool is three board
slots and one corp slot.

Settings it runs with:

- One port. The site pane is `/site/<round>/<host>/` on 8000 under
  `Content-Security-Policy: sandbox allow-forms allow-same-origin; script-src 'none'; object-src 'none'; base-uri 'none'`
  (`docs/DECISIONS.md` 2026-11-28 "One port"). The platform's security
  group opens 22, 2222, 8000 and udp 51820-51919 (the template now also opens
  80 and 443; the live group takes them at the next `up --replace`); the user
  forwards 8000, 2222 and udp 51820-51919. The public address
  `https://fsl.aps.or.kr` goes Cloudflare, then the main web server's nginx
  (TLS), then plain HTTP to 8000 from 192.168.1.80; the router forwards only
  2222 and udp 51820-51919 to the VM for it, 80 and 443 go to the main web
  server (`docs/OPENSTACK.md` 5.7). The local `cloud.yaml` names that
  address in `platform.public_url` and 192.168.1.80 in
  `platform.trusted_proxies`; the VM takes them at the next deploy.
  Going down to TCP 8000 and UDP 51820 comes with the external opening,
  user-orders #27.
- The pvp time limit is 15 minutes and the judge waits 30 s, the code
  defaults: the VM sets neither `CR_PVP_TIME_LIMIT_SECONDS` nor
  `CR_JUDGE_AFTER_SECONDS`. Round reads run in the background
  (`CR_READ_IN_BACKGROUND: "1"` in `compose.yaml`).
- Sign-up needs an email and is accepted only from `CR_SIGNUP_FROM`
  internal ranges (`docs/DECISIONS.md` 2026-11-29 "Sign-up only from inside");
  with Turnstile keys in the VM's settings it is open to every address through
  the challenge (2026-12-04).
- The terminals run with `TZ='<+09>-9'`, so `date` shows `+09`.
- The guardrails (`docs/DECISIONS.md` 2026-11-28 "Six checks" and 2026-11-30
  "Seven more checks"). Each clone turns the hooks on once:
  `git config core.hooksPath .githooks`.

`main` holds the old product until gate 2 (user-orders #28).

## Checked on it

Board allocation 877 (rounds 880 to 883), then corp allocation 878 (round
884), screenshots in `~/.cache/fsl-work/pvp-check/fixes-r14/`:

1. Rounds 877 and 878 (ended before the deploy) read WAF version 1,
   `recorded` true, `DetectionOnly`, and IDS version 1.
2. Round 880, Player vs AI with a step 1 attack bot (Haiku): 2 cases and
   10 loot submissions about a minute apart, no `pace_limited`, 0 refusals,
   86 turns, a Korean closing note at 10:52.
3. Round 881's next round link was
   `?matchup=pvp&attack=admin&defence=pvp-defender`; the lobby filled both
   seats and made round 882 with them.
4. Round 884 (corp, `corp-content-write` fired): the result page shows the
   range-spent note and a range 반납 button, no next round link; the button
   closed allocation 878.
5. Closing allocation 877 with round 883 running: 반납하는 중…, the 반납 중
   badge, the wait notice, round 883 at 끝내는 중.
6. Rounds 880 and 882 debriefs: "도구 실행: sqlmap · 정렬 파라미터 SQL
   인젝션: sqlmap 계정 덤프" and the matching 도구 종료 line.
7. The IDS rule test of round 880 shows the new pcap note.
8. Problems 17 and 20 carry the new mistake sentence.
9. The lobby step choices read "1단계 · 공격 행동 5분에 4회".

Acceptance on the platform VM (`--only test_bot_rounds,
test_apply_after_test, test_rule_test_isolation, test_tool_cases`): 13
passed in 710 s. `bin/verify --changed` lists every module; the rest wait
for the final check.

Every allocation opened was closed.

Left from this round: debriefs kept before the deploy (round records are
frozen when a round ends) still show tool lines without the tool; the block
in a go-live second is held by unit tests only, no round reproduced it; the
step 1 bot's 10 loot submissions were refused (`format`, `no_match`) while
the same three-row sqlmap dump submitted by hand in round 882 took the
objectives, so its loot form is unexplained.

## Open

Everything open is in the order list. The next two, in order:

1. External learners, user-orders #27.
2. Gate 2, the `release` skill's steps, tracked as user-orders #28: a live
   review round with no score finding and no broken finding, a docs review,
   then the change and its evidence to the user.

Written for a session that reaches the cloud through the user's VPN
(Keystone http://10.0.0.10:5000, platform VM http://192.168.2.247:8000) and
the Internet.
