# Now

What the cloud runs and what was checked on it, kept short; this is the one
place for the current state. Open work, each item once, is the order list
`~/.cache/fsl-work/user-orders.md` ("user-orders #n" below). Earlier deploys
are the table "Past deploys" in `docs/STATE.md`; rulings are in
`docs/DECISIONS.md`, the rules in force at its top; problems in
`docs/TROUBLESHOOTING.md`; the current design in `docs/ARCHITECTURE.md`;
detail in `git log`.

Updated: 2026-12-02 (UTC+9, about 04:20).

## What the cloud runs

Since 03:32 UTC+9 on 2026-12-02, `dev` with the review round 12 fixes: the
site pane carries bodies as bytes end to end, the 출발지 IP별 요청 table reads
once more after the settle window, one rule test that both refuses a benign
case and denies a customer names both (and still counts once), the IDS pane
sends the learner to reload only after a passed test, Suricata errors one per
line, a round reads as 끝내는 중 from the end request (migration
`0008_round_ending_since`), and the defence bot is told that request counts
name no attacker. Same role images as before (`cr-kali-bake9`,
`cr-infra-bake6`, `cr-waf-bake8`, `cr-target-bake5`).
`bin/cloud up --replace --ref dev` exit 0 in 17 min after a store backup
(`~/.cache/fsl-work/backup-safe/store-20261202T030844+0900.pgdump`);
`arm.sh` after. The platform stack is `cr-platform`; the pool is three board
slots and one corp slot.

Settings it runs with:

- One port. The site pane is `/site/<round>/<host>/` on 8000 under
  `Content-Security-Policy: sandbox allow-forms allow-same-origin; script-src 'none'; object-src 'none'; base-uri 'none'`
  (`docs/DECISIONS.md` 2026-11-28 "One port"). The platform's security
  group opens 22, 2222, 8000 and udp 51820-51919; the user forwards 8000,
  2222 and udp 51820-51919. Going down to TCP 8000 and UDP 51820 comes with
  the external opening, user-orders #27.
- The pvp time limit is 15 minutes and the judge waits 30 s, the code
  defaults: the VM sets neither `CR_PVP_TIME_LIMIT_SECONDS` nor
  `CR_JUDGE_AFTER_SECONDS`. Round reads run in the background
  (`CR_READ_IN_BACKGROUND: "1"` in `compose.yaml`).
- Sign-up needs an email and is accepted only from `CR_SIGNUP_FROM`
  internal ranges (`docs/DECISIONS.md` 2026-11-29 "Sign-up only from inside").
- The terminals run with `TZ='<+09>-9'`, so `date` shows `+09`.
- The guardrails (`docs/DECISIONS.md` 2026-11-28 "Six checks" and 2026-11-30
  "Seven more checks"). Each clone turns the hooks on once:
  `git config core.hooksPath .githooks`.

`main` holds the old product until gate 2 (user-orders #28).

## Checked on it

Each round 12 finding, once, on the deployed platform:

1. Site pane, corp round 849: three theme images decode (`naturalWidth`
   1500/1200/1200, bytes equal to `Content-Length`); round 850: the Cardo
   `.woff2` files arrive whole with their `wOF2` header. Inter's variable font
   still arrives cut at 262,144 bytes (the 256 KiB `BODY_LIMIT`), so that one
   font fails to load.
2. Board round 847: after 40 attacker requests the table read again 8.0 and
   23.8 s after the last one (settle 15 s) and showed 5.188.10.10 at 40, the
   API's count, with no 새로 고침. Customer rows keep growing between reads.
3. Board round 848: one WAF test (`SecRuleEngine On`, a rule refusing a
   benign comment, `deny` of a customer) recorded kinds `benign_refused` and
   `customer_denied`, counted once (left 1/3), and 남은 기회 names both.
4. Round 848: after IDS test 631 alerted on nine benign cases the pane shows
   `ids.not_running.failed`; round 847: the same after a refused rule (628).
5. Round 847: test 628's three Suricata errors are three lines.
6. Defence bot (step 1, corp round 849, attacker browsing only): no address
   named, no customer address, no API word, no test claimed; the closing says
   it changed and tested nothing.
7. Rounds 847 and 848: a reload 1 and 2.5 s after 끝내기 확인 shows the ending
   notice and no 끝내기 button; the round ended 7 to 9 s later.

Live acceptance, `bin/acceptance --only` on the modules nearest the change:
`test_pvp`, `test_bot_rounds` and `test_block_everything` 7 passed;
`test_attacker_box` did not start from the development host (its scorer runs
`docker exec cr-platform`, which is on the platform VM). Every allocation
opened was closed.

## Open

Everything open is in the order list. The next two, in order:

1. External learners, user-orders #27.
2. Gate 2, the `release` skill's steps, tracked as user-orders #28: a live
   review round with no score finding and no broken finding, a docs review,
   then the change and its evidence to the user.

Written for a session that reaches the cloud through the user's VPN
(Keystone http://10.0.0.10:5000, platform VM http://192.168.2.247:8000) and
the Internet.
