# Now

What the cloud runs and what was checked on it, kept short; this is the one
place for the current state. Open work, each item once, is the order list
`~/.cache/fsl-work/user-orders.md` ("user-orders #n" below). Earlier deploys
are the table "Past deploys" in `docs/STATE.md`; rulings are in
`docs/DECISIONS.md`, the rules in force at its top; problems in
`docs/TROUBLESHOOTING.md`; the current design in `docs/ARCHITECTURE.md`;
detail in `git log`.

Updated: 2026-12-02 (UTC+9, about 04:55).

## What the cloud runs

Since 04:44 UTC+9 on 2026-12-02, `dev` with the site pane passing a
response whole up to 4 MiB (`PASSED_WHOLE_UP_TO` in
`platform/training/round/site.py`). Before, the pane went through the attack
send, which cuts every body at the 256 KiB `BODY_LIMIT`, and corp's Inter
`.woff2` arrived cut. 4 MiB covers the largest static file either target
image serves: corp's `wp-includes/js/dist/block-editor.js`, 2,542,990 bytes
(fonts and images at most 805,360); board's largest is 287,630. The requests
API (`attack_send`) still cuts at 256 KiB. The rest is as the round 12 deploy
left it (`docs/STATE.md`, 2026-12-02 03:15). Same role images as before
(`cr-kali-bake9`, `cr-infra-bake6`, `cr-waf-bake8`, `cr-target-bake5`).
`bin/cloud up --replace --ref dev` exit 0 in 17 min after a store backup
(`~/.cache/fsl-work/backup-safe/store-20261202T042643+0900.pgdump`);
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

1. Corp round 857, the defence player's site pane in Chromium: the three
   theme images decode (`naturalWidth` above 0), Inter's
   `Inter-VariableFont_slnt,wght.woff2` (326,628 bytes) and the two Cardo
   files the page uses report `loaded`, no OTS error. The only failed load
   is `interactivity.min.js`, which the pane's `script-src 'none'` refuses by
   design.
2. `bin/acceptance --only test_attacker_box`: 2 passed (271 s). It runs on
   the platform VM, not from the development host: its range calls go
   through `docker exec cr-platform`. On the VM:
   `cd /opt/cr && CR_PLATFORM_URL=http://192.168.2.247:8000 .venv/bin/python bin/acceptance --only test_attacker_box`
   (the default `http://localhost:8000` does not answer there).

Every allocation opened was closed.

## Open

Everything open is in the order list. The next two, in order:

1. External learners, user-orders #27.
2. Gate 2, the `release` skill's steps, tracked as user-orders #28: a live
   review round with no score finding and no broken finding, a docs review,
   then the change and its evidence to the user.

Written for a session that reaches the cloud through the user's VPN
(Keystone http://10.0.0.10:5000, platform VM http://192.168.2.247:8000) and
the Internet.
