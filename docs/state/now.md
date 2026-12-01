# Now

What the cloud runs and what was checked on it, kept short; this is the one
place for the current state. Open work, each item once, is the order list
`~/.cache/fsl-work/user-orders.md` ("user-orders #n" below). Earlier deploys
are the table "Past deploys" in `docs/STATE.md`; rulings are in
`docs/DECISIONS.md`, the rules in force at its top; problems in
`docs/TROUBLESHOOTING.md`; the current design in `docs/ARCHITECTURE.md`;
detail in `git log`.

Updated: 2026-12-01 (UTC+9, about 14:00).

## What the cloud runs

Since 13:02 UTC+9 on 2026-12-01, `dev` with the command record telling
kali's boots apart and deciding each row only once every record that could
change it has arrived (`docs/DECISIONS.md` 2026-12-01), on `cr-kali-bake9`,
`cr-infra-bake6`, `cr-waf-bake8` and `cr-target-bake4` (no bake for it). One
replace (exit 0, 16 min 27 s, every slot stack stood through), store backups
`store-20261201T122434+0900.pgdump` and `store-20261201T124734+0900.pgdump`
in `~/.cache/fsl-work/backup-safe/`, `arm.sh` after. The platform stack is
`cr-platform` or `cr-platform-b`, whichever the last replace made; the pool is
three board slots and one corp slot.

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

Round 797 (2026-12-01): `curl`, `sudo -i` and `id -u` in the root shell are
three rows; `( id -u )` gives its `id -u` and `bash -c 'id -u'` both rows;
no start-up line of a shell that marks its prompt; `zsh` is a row with a
`commands.unmarked` note at its start, and everything it ran is recorded;
`exec sh` is a row `sh` with its note, then `id -u` and `hostname` typed in
`sh` are rows; the ssh command line over the jump is its own session with
its note. A board pvp check 19 of 19 (round 798) and a corp pvp check 21 of
21 (round 799), each on its first run.

## Open

Everything open is in the order list. The next two, in order:

1. External learners, user-orders #27.
2. Gate 2, the `release` skill's steps, tracked as user-orders #28: a live
   review round with no score finding and no broken finding, a docs review,
   then the change and its evidence to the user.

Written for a session that reaches the cloud through the user's VPN
(Keystone http://10.0.0.10:5000, platform VM http://192.168.2.247:8000) and
the Internet.
