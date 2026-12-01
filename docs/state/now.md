# Now

What the cloud runs and what was checked on it, kept short; this is the one
place for the current state. Open work, each item once, is the order list
`~/.cache/fsl-work/user-orders.md` ("user-orders #n" below). Earlier deploys
are the table "Past deploys" in `docs/STATE.md`; rulings are in
`docs/DECISIONS.md`, the rules in force at its top; problems in
`docs/TROUBLESHOOTING.md`; the current design in `docs/ARCHITECTURE.md`;
detail in `git log`.

Updated: 2026-12-01 (UTC+9, about 17:00).

## What the cloud runs

Since 16:17 UTC+9 on 2026-12-01, `dev` with corp's database not waiting on
the disk, Daum's crawler among the board's bots and a round start opening
its slot's connections at once (`docs/DECISIONS.md` 2026-12-01), on
`cr-kali-bake9`, `cr-infra-bake6`, `cr-waf-bake8` and `cr-target-bake5`.
It came up from nothing: `bin/cloud down` (exit 0, 2 min 39 s), then
`bin/cloud up --ref dev` (exit 0, 21 min 46 s), which restored the backup
`down` took, `store-20261201T155159+0900.pgdump`, also in
`~/.cache/fsl-work/backup-safe/`; `arm.sh` after. The platform stack is
`cr-platform`; the pool is three board slots and one corp slot.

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

A corp registration on the fresh corp slot took 0.196 s (round 800, 9 to
19 s before). Daum's crawler fetched `/robots.txt` from 211.249.246.99
(round 801). Round starts, from the start request to `round.started`: 16.4,
19.3, 15.3 and 21.1 s through the API (800 to 802, 805), 18.8 and 18.2 s for corp
pvp rounds (804, 806) and 31.9 s for a board pvp round (803). Spec §17
measurements in `docs/STATE.md` "Open risks". A board pvp check 19 of 19
(round 803); a corp pvp check 21 of 21 on its second run
(round 806; the first, 804, timed out filling the WAF editor).

## Open

Everything open is in the order list. The next two, in order:

1. External learners, user-orders #27.
2. Gate 2, the `release` skill's steps, tracked as user-orders #28: a live
   review round with no score finding and no broken finding, a docs review,
   then the change and its evidence to the user.

Written for a session that reaches the cloud through the user's VPN
(Keystone http://10.0.0.10:5000, platform VM http://192.168.2.247:8000) and
the Internet.
