# Now

What the cloud runs and what was checked on it, kept short; this is the one
place for the current state. Open work, each item once, is the order list
`~/.cache/fsl-work/user-orders.md` ("user-orders #n" below). Earlier deploys
are the table "Past deploys" in `docs/STATE.md`; rulings are in
`docs/DECISIONS.md`, the rules in force at its top; problems in
`docs/TROUBLESHOOTING.md`; the current design in `docs/ARCHITECTURE.md`;
detail in `git log`.

Updated: 2026-12-01 (UTC+9, about 20:45).

## What the cloud runs

Since 20:20 UTC+9 on 2026-12-01, `dev` with slot VMs that sync their clocks
to the platform at boot, a bot launcher that takes the closing when the end
was folded into a running turn, the IDS pane's last test read from the
server, imports that land unpublished, and the review round 10 wording
(`docs/DECISIONS.md` 2026-12-01 "Slot VMs sync to the platform clock"), on
`cr-kali-bake9`, `cr-infra-bake6`, `cr-waf-bake8` and `cr-target-bake5`.
`bin/cloud up --replace --ref dev` exit 0 in 26 min after a store backup
(`~/.cache/fsl-work/backup-safe/store-20261201T193718+0900.pgdump`);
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

All 16 slot VMs read `System clock synchronized: yes` against the platform's
`cr-mgmt` address, offsets under 7 ms, and the platform's chrony lists the 16
as clients. Corp rounds 829 and 831 marked `corp-rogue-admin` 탐지 O with the
case's marker. Bot round 830: the end folded into a running turn, and the
closing, 114 turns and $0.042 were on the debrief 75 s after the forfeit. An
IDS test (602) was read back by a new session; problem 20's export imported
unpublished. A board pvp check 19 of 19 (round 828); a corp pvp check 21 of
21 (round 831) on its third run: the first timed out filling the WAF editor,
the second met the corp slot being rebuilt.

## Open

Everything open is in the order list. The next two, in order:

1. External learners, user-orders #27.
2. Gate 2, the `release` skill's steps, tracked as user-orders #28: a live
   review round with no score finding and no broken finding, a docs review,
   then the change and its evidence to the user.

Written for a session that reaches the cloud through the user's VPN
(Keystone http://10.0.0.10:5000, platform VM http://192.168.2.247:8000) and
the Internet.
