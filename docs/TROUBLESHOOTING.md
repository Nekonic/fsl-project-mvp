# Troubleshooting

Problems the range has had, how each was measured, what caused it and what
fixed it. Each case keeps the numbers it was decided on and names the tests of
its day, many of which went later. The rulings are in `docs/DECISIONS.md`; this
file is the path from symptom to fix.

The range these cases ran on changed twice. Until 2026-11-13 each session's
range was four VMs (an OPNsense edge, Kali, the WAF and a wargame host) and a
reset rebuilt Kali and the WAF through Nova; the two reset cases below were
measured there. From 2026-11-13 to 2026-11-18 each session's range was a set
of containers on one range host, `cr-range`, and a reset was `slot.sh reset`
on it; most later cases ran there. Since 2026-11-18 each session's range is
one Heat stack `cr-slot-N` of four VMs (kali, waf, infra, target); until
2026-12-09 a reset deleted the stack and created it again, and since then a
press builds it and a close deletes it (`docs/DECISIONS.md` 2026-12-09). The wargame
host, `pristine.sh`, the range host and `slot.sh` no longer exist. What
carried over: the pristine copy of the targets' volumes (under
`/opt/wargames/pristine/` in the target role image until 2026-12-09; since then
each wargame's own target image keeps its data, `docs/WARGAME-GUIDE.md`), the
one-second healthchecks and `--innodb-rollback-segments=1`.
The walk-round cases (rounds 23 to 28) ran on the lessons (F1-F6) and
scenarios (3.x), removed on 2026-11-21 and 2026-11-19 (`docs/STATE.md`
"Tried and thrown away"); code they name may no longer exist.
Until 2026-12-11 the sensor read the leg between the WAF and the target, so
a request the WAF refused never reached it in the cases before then; since
then it reads the plain leg between the edge and the WAF (`docs/DECISIONS.md`
2026-12-11).

"Range N" below is the session's range with stack number N, the number the
Kibana space `soc-logs-N` and the index `logs-N-*` carry (see the glossary in
`docs/ARCHITECTURE.md`); on the range host, range N was the containers
`sN-*`.

## A range reset took 272-314 s on the new cloud

### Symptom

Closing a session reset its range. On the cloud the
product ran on until 2026-10-20 (an all-in-one host), close to READY took
60-66 s. On the cloud it moved to (`controller`, `com01`, `stg01`, Kolla-Ansible
2025.2), the same code took 272-314 s. The full `bin/verify` opens about 20
sessions, so its acceptance stage grew to 4038 s, past the 60 minutes the
platform keeps a closed session (`CR_RETAIN_CLOSED_MINUTES`).

### How it was measured

Read-only, during a live `bin/verify` (2026-10-24, four resets):

- Nova instance action events for the rebuilt VMs (`openstack server event
  list`), for the rebuild and its timing;
- the platform's ssh commands, sampled once a second on the platform VM
  (`ps -eo args | grep '^ssh '`), for the start and end of every step;
- session open and close times from the store.

| Phase | Seconds |
|---|---|
| close to the rebuild request and the in-place reset start | 4-6 |
| Nova rebuild of the WAF and Kali | 16-19 |
| guest boot to ssh / cloud-init finished | about 45 / 55 |
| WAF and Kali path done after close (beside the wargame host) | about 75 |
| edge in-place reset | 3-5 |
| wargame host `down -v` | 12-17 |
| `up --wait` board | 115-120, 159-165 when the other range starts board too |
| `up --wait` corp | 94-110 |
| sensor, rules, log forwarding | 9-11 |
| end of the chain to the next open | 17-32 |

The WAF and Kali path ran beside the wargame host and finished first. The
wargame host's chain was the whole reset.

### Cause

The code path was the one the previous cloud ran in 60-66 s. On `com01` the
same work ran about four times slower, and it was serial:

- Every reset initialised two empty MySQL data directories, then ran the
  board's `migrate` and `seed` and corp's `wp core install` and plugin setup.
  About 60-65 % of each wargame's `up` was MySQL initialising its datadir and
  about 25 % app setup.
- Each synced write on the wargame host took about 27 ms. The VM disks are qcow2
  overlays on `com01`'s local disk, a ServeRAID M1115 RAID volume. Nova's
  defaults open them with `cache=none` (O_DIRECT), so each `fsync` in the guest
  waits for that volume.
- board then corp started one after the other.
- The wargame healthchecks probed every 10 s, so a wargame that was ready
  waited up to 10 s to be seen.

Ruled out: the image format and the Nova rebuild, the guest boot, the
platform's polling, the edge reset, and the corp readiness fix of 2026-10-22
(the slowness was there before it). `com01`'s CPU virtualisation was checked
too: it is bare metal (`systemd-detect-virt` answers `none`), `virt_type =
kvm`, and the CPU has `vmx`. `hypervisor_type: QEMU` in `openstack hypervisor
show` is what libvirt reports for KVM too.

### Fix

Three changes, in order of size:

1. `start_wargames()` starts every wargame at once, one ssh command each, and
   names each one that failed. Two ranges resetting together: 288 s to 245 s.
2. The four wargame healthchecks probe every second for their first 120 s
   (`start_interval: 1s`, Docker Engine 25 and later).
3. The wargame host's image build starts each wargame once, lets it finish its
   setup, stops it and keeps a copy of every container's volumes under
   `/opt/fsl/pristine/` (`deploy/wargame-host/pristine.sh keep`). Every start
   creates the containers, copies that data into the new empty volumes
   (`pristine.sh restore`) and then starts them. MySQL skips its
   initialisation, the board skips creating its tables and posts, and corp
   skips `wp core install`. 245 s to 117 s.

Copying the same data into every session must not let a learner carry
anything from one session to the next. The board's `seed` sets each seeded
account's password on every start, so the hashes get new salts. corp deletes
`wp-config.php` before the WordPress entrypoint runs, so each start gets new
keys and salts, and it sets the admin password again. Live check: the hashes
of session 1247, submitted to session 1249 as loot, matched no account.

### Result

| | Close to READY, two ranges at once | Full `bin/verify` acceptance |
|---|---|---|
| Before | 288 s | 4038 s |
| Wargames started together | 245 s | 3564 s |
| Pristine data restored | 117 s | 2186 s |

## A range reset still took 86 s

### Symptom

After the fix above, one range alone took 86 s from close to READY
(2026-10-24, session 1274).

### How it was measured

The platform's ssh commands sampled once a second as before, the wargame
containers' `Created`, `StartedAt` and log timestamps (`docker inspect`,
`docker logs -t`), and `systemd-analyze` on the rebuilt Kali and WAF.

| Path | Step | Seconds |
|---|---|---|
| wargame host | close request to the reset start | 8 |
| | `down -v` of board, corp and the sensor, one after the other | 11 |
| | create the containers and restore the pristine data | 5 |
| | MySQL start, of which InnoDB initialisation | 24, 19 |
| | board start: `makemigrations` 3.5, `migrate` 3, `collectstatic` 3, `seed` 5.5, first healthy probe 3 | 18 |
| | estate sensor (Suricata) start, after the wargames | 8 |
| | rules, log forwarding, READY | 6 |
| WAF and Kali, beside it | Nova rebuild and boot; done at | 78 |

Both rebuilt VMs took about 52 s to boot. `systemd-analyze blame` on each:
`snapd.seeded.service` 15-18 s, `snapd.service` 14-16 s, `cloud-config.service`
12 s, `cloud-init-local.service` 8-9 s, `ModemManager.service` 7 s. `snap list`
showed no snap installed.

### Cause

The wargame host chain was still the critical path, and the WAF and Kali path
ended 8 s behind it, so both had to shrink:

- The board ran `makemigrations` and `collectstatic` at every start, work that
  belongs to the image build.
- The sensor waited for the wargames although it does not depend on them.
- The three `down -v` ran one after the other.
- MySQL still spent 19 s in InnoDB initialisation on the restored datadir.
  The copy was clean (no crash recovery: "Applying a batch of 0 redo log
  records", and each binlog ends with a `Stop` event). `strace` of a start on a
  copy of the pristine data counted about 810 synchronous I/O calls in that
  window, one after another, of which 718 were 16 KB reads of the undo
  tablespaces, 359 per file: the headers of its 128 rollback segments per undo
  tablespace (`innodb_rollback_segments`, default 128) and their cached undo
  segments. MySQL logged
  "Time taken to initialize rseg using 2 thread: 2156-2613 ms" on an idle disk.
  During a reset the WAF and Kali are rebuilt on the same `com01` disk, and with
  a writer beside it the same start took 10-19 s (the live run: 19 s).
- The Ubuntu cloud image starts `snapd` and `ModemManager`, which these VMs do
  not use, and the boot waits for `snapd.seeded`.

### Fix

1. The board no longer runs `makemigrations` (its migration is now in the
   repo) and runs `collectstatic` at build; a start runs only `migrate` and `seed`.
2. The sensor starts alongside the wargames, and log forwarding after both.
3. `down -v` of every wargame and the sensor run at once; the clear fails if
   any of them fails.
4. board-db and corp-db start with `--innodb-rollback-segments=1`, so the
   datadir is made with one rollback segment per undo tablespace when the
   pristine copy is taken. The option must stay set: a datadir made with one
   segment gets the other 127 created at a start without it. MySQL 8.4 manual,
   17.6.3.4: "The innodb_rollback_segments variable defines the number of
   rollback segments allocated to each undo tablespace and to the global
   temporary tablespace." With one segment InnoDB still allows 1024 concurrent
   read-write transactions that both insert and update (17.6.6), far above
   what a session sends. Measured on scratch datadirs: 27 undo reads instead of
   645-718, rollback segment initialisation 25 ms instead of 2.2-2.9 s, InnoDB
   initialisation 2.2-4.1 s idle and 3.2-9.3 s with a writer beside it.
5. The Kali, WAF and wargame host images purge `snapd` and `modemmanager` and
   pin them out (`/etc/apt/preferences.d/no-snapd-modemmanager`).

Not done: deleting the 31 spare redo files (`#innodb_redo/#ib_redoN_tmp`) from
the pristine copy shortened the start further on the scratch datadirs, but
the manual does not say the spare files may be removed. A smaller
`innodb_redo_log_capacity` shrinks the copy but keeps 32 files and the same
number of syncs, so it does not shorten the start.

### Result

Measured live on 2026-10-24 after `bin/cloud up --replace` with these
changes (65 min, exit 0; all three VM images rebuilt).

| | Close to READY, one range | Close to READY, two ranges at once |
|---|---|---|
| Before | 86 s | 117 s |
| After | 70 s and 82 s (two runs) | 98 s |

| Step, one range | Before | After |
|---|---|---|
| `down -v` | 11 s | 8 s |
| board start, from MySQL ready to healthy | 18 s | 13 s |
| estate sensor | 8 s after the wargames | beside them |
| Kali, WAF and wargame host boot | about 52 s | about 48 s; `snap` is gone |
| MySQL InnoDB initialisation | 19 s | 18.5 s |

The rollback segment change did not shorten MySQL's start on the range,
though it did on the scratch datadirs. `vmstat 1` on the wargame host during a
reset showed why. The restore wrote about 0.5 GB into the page cache. Its
writeback (50-75 MB/s for a few seconds) and MySQL's synchronous I/O then
shared the disk, with 45-86 % iowait for 14 s. After that both vCPUs were
busy for about 10 s while the board ran `migrate` and `seed` and corp ran
`wp`.

### What is left

- Tried and rejected: a copy-on-write restore (`cp --reflink=always`). The
  wargame host's root is ext4, so the only way on the current VM is an XFS
  file system in a file on the root, attached as a loop device (`mkfs.xfs -m
  reflink=1`, `losetup --direct-io=on`). Measured on range 1's wargame host
  (2026-10-25, scratch MySQL containers with the live images and options,
  both wargames restored at once, caches dropped, five runs each), from the
  restore's start to both servers ready:

  | | idle, median | with a direct-I/O writer beside it, median |
  |---|---|---|
  | `cp` on ext4 (today) | 25.2 s | 33.6 s |
  | `cp --reflink` on the XFS loop | 17.0 s | 29.2 s |
  | `cp` on the XFS loop | 29.3 s | 41.8 s |

  The reflink copy took 0.3-3.6 s against 4.6-16 s, but the loop device made
  every commit slower for the whole session: 200 autocommit inserts took
  16 s instead of 6.4 s (about 81 ms per commit against 32 ms), with or
  without reflink, direct I/O or a preallocated file. Saving 4-8 s per reset
  is not worth commits 2-2.5 times slower while a learner attacks. A real XFS
  block device (a second disk for the wargame host) would avoid the loop, but
  it changes the VM and its commit cost is not measured.
- Tried and reverted: the wargame host on a 4-vCPU flavor (`dba.medium`, 8 GB),
  after the core quota was raised to 24. One range took 79 s and 78 s, two at
  once 99 s, the same as on 2 vCPUs: the CPU-bound 10 s was not on the
  critical path's longest part, MySQL's start waiting on the disk.

## The session map answered 500 (`KeyError: 'x'`) while a range container was down

Symptom, 2026-11-16: a full `bin/verify` had 13 acceptance
errors, every one `GET /api/sessions/<id>/topology/` -> 500 from
`topology._boxed`. The verify before it was green.

Cause: `topology.captions` named a zone only by the containers running on it
(the attacker makes it the Internet, the router the DMZ, the log server the
management network, a database the backend). With `board-db` stopped, its
`board-default` network held only board.com and was captioned `web`; the
layout places one web segment, so the second was never given a position.
The same followed for the router, the attacker or the log server being down.
Reproduced live on range 1 by stopping `s1-board-db` under an open board
session: 500 before the fix, 200 after.

Fix: a zone is captioned by its network first (`internet`,
`estate`, `mgmt`, a `-default` backend) and by its members only after;
`test_a_slot_with_any_one_container_down_still_draws_every_node_in_its_own_subnet`
draws the range with each container stopped in turn.

## Every `status` query in Kibana found nothing

Symptom, 2026-11-17, answer-blind walk round 23: `status : 404`,
`status >= 500` and F6 step 5's `log_source : modsecurity and status : 500`
returned no results while the WAF log held about 1,300 records with response
code 500; the `status` column showed `-` on every row.

Cause: the data view's runtime field `status` ends in
`doc['status']`, the field nginx's refused log writes. Once a document with
that field was indexed, `status` became a mapped field the runtime field of
the same name shadows, so `doc['status']` read the runtime field itself.
Elasticsearch fails the shard on any document without `http.status` or
`transaction.response.http_code` (`script_exception` in
`SearchLookup.forkAndTrackFieldReferences`); 8 of 9 shards failed. Reproduced
read-only against the cloud Elasticsearch: the same script under another
name aggregates 403, 200, 500, 302, 400, 404; under `status` 8 shards fail.

Fix: the last branch reads `params['_source']['status']`; under the name
`status` all 9 shards answer with the same buckets. A new session's data view
takes the field from `deploy/kibana/objects.ndjson`.

## Answer-blind walk round 23: a refused Kali run, a 600 s sqlmap run, slow Discover

### F5 step 4 waited forever on a run the WAF refused in full

Symptom, 2026-11-16: the learner's stock sqlmap run ended with 1,973
responses 403; the step stayed on "checking" for 8 minutes, then said no
request was logged; steps 5-9 were unreachable and the result page had no
attack case for the run. Elasticsearch held 1,973 `modsecurity` records with
the step's `X-Request-ID` and 0 `suricata` records.

Cause: `_kali_run` found a learner's run only in Suricata's `http` events.
Since the sensor sniffs the web segment behind the WAF, a request the WAF
refuses never reaches it.

Fix: `_sent_by` reads the run from both the sensor's `http` events and the
WAF's records carrying the marker (the tool is checked against either's
User-Agent). Live: the same command on range 1 passed the check 27 s after its
last request (15 s of `RUN_SETTLED` included) and the score listed it as a TP.

### 3.3's tamper run hit the 600 s tool timeout

Symptom: the variant attack ended "run failed" after 600 s, the final check
could not judge it, and the timer sat at 0:00 for about 13 minutes.

Cause: the final check's own attack (`board-sqli-orderby-sqlmap-random-agent`)
fired on the same Kali while the tamper run was going; both wrote to
`~/.local/share/sqlmap/output/board.com/session.sqlite`, and the second's
`--flush-session` removed the first's. The tamper run's records: 1,440 in its
first minute, then 20 a minute (one every 3 s) until the timeout. Alone it
takes 51 s; two runs at once with one session file on range 8 broke the first
(`disk I/O error`, `no such table: storage`).

Fix (the directory named in `attacker.py`): a
fired sqlmap case writes to `/tmp/sqlmap-runs/<case id>`
(`attacker.SQLMAP_RUNS`, handed through `harness.fire` to `redteam/tools.py`). The same overlap with separate directories: 52 s and
51 s, each run complete. Live, 3.3 with the final check pressed at 3:45 as in
the walk: the tamper run 53.5 s overlapped by the window's run 48.0 s, both
`held`, the window judged 5.2 s after it ended (failed as undetected, no rule
was written).

### Discover asked for 7,575 fields; a record took 4-8 s to be searchable

Measured on range 1: a WAF record reaches the collector 0.4 s after its
request (file, log server, UDP 5140), is searchable in Elasticsearch 4-8 s
after it (six samples), and Discover took 4.9 s for a `log_source :
"modsecurity"` query and 10-13 s for its first load. The minute the walk saw
was not reproduced: Kibana showed the new record 7 s and 21 s after the
request before the fix.

Cause: the template filebeat loaded was built from its whole `fields.yml`,
every module's fields included (netflow 1,324, zeek 616, ...): 7,575 mapped
fields, of which the documents carry 171. Discover asks for `fields: *` on 500
rows; that query took 2.4 s against 0.16 s without it. Filebeat's template also
sets a 5 s refresh.

Fix: the collector filters `fields.yml` to the `ecs`, `beat`, `cloud`,
`docker`, `host`, `kubernetes`, `process` and `log` groups before it starts
(`compose.yaml`, written to `fields-lean.yml`) and loads that template over the old one, with a 1 s refresh. The same
6,000 documents reindexed under both templates map each of their 171 fields
the same; 1,821 fields; the Discover-shaped query 2.4 s -> 0.7-0.9 s. Live
after the change and a rollover of each `logs-N-sensors`: searchable 3.3-5.0 s
after the request (four samples, about 2 s of it the SSH hop of the
measurement), Discover showed the record 4.8-7.8 s after it (three runs), the
same query 2.5 s, first load 7.9-8.9 s. A data stream that already exists
keeps the old mapping until it rolls over.

### What is left (measured, not changed)

- The F6 dump is about 1,150 requests at 13 a second, 4 min 41 s: sqlmap runs
  one request at a time and each takes about 40 ms through the WAF; the lesson
  command is left as taught.
- A final check lasts the scenario's `window_minutes` (3 or 4) by design; the
  windows of 3.1, 3.2 and 3.4 were judged 1.0-1.4 s after they ended.
- Closing a session took 11.4 s (F5 lesson) and 20.7 s (3.3 scenario).
- A Kali step's check reads every record of the window and took 0.7-9 s per
  press during a 2,000-request run. Resolved: a poll now reads
  the last 25 s (walk round 27 below).

## Answer-blind walk round 24: a slow Kali check, two customer counts, 4xx from the board

### A finished sqlmap run took about 20 s to pass its check

Symptom, 2026-11-17: after sqlmap's `[*] ending @` line the F5 check passed
18.8 and 19.3 s later, and a press in between was counted as a wrong try
(the result counted three passes after a wrong try for lesson 2).

How it was measured: the same command from a browser on session 2494, polled
every 2 s: the terminal showed the end 66.9 s after Enter and the step passed
at 89.0 s, 22 s later, without a press.

Cause: the server records a run only when its newest request is
`RUN_SETTLED` (15 s) old, because sqlmap's time-based tests leave gaps of
several seconds; the console polled every 5 s. Every non-passing press of a
Kali check added to the step's `tries`.

Fix: once the terminal shows the step's end line the console checks at once
and then every second with `ended: true`, and the server waits
`RUN_ENDED_SETTLED` (3 s) for such a check; a Kali check that has no recorded
run yet is never a wrong try.

### The console's report said 729 customer requests, the result page 737

Session 2490 (3.1): the final check was judged at 20:14:02, the customers were
stopped at 20:14:13, and 7 requests were sent after the judgment. The report
the console read at the judgment counted what had been pulled by then; the
result page read later counted everything. Fix: the debrief
counted requests sent before the end of the last final check. That debrief went
with its engine on 2026-11-19 (`docs/STATE.md`, "Tried and thrown away").

### "4xx-5xx responses not from the WAF" in 3.2 and 3.3

The rows (platform DB): 3.2, two `POST /posts/<n>/comments/` and 3.3, one
`POST /accounts/login/`, all customer u01, status 403, `refused_by: app` (the
board's CSRF refusal). u01 signs in and comments; the generator ran several
flows of one customer at once on one cookie jar, and Django rotates the CSRF
token at sign-in ("For security reasons, CSRF tokens are rotated each time a
user logs in", Django 5.2 reference, "Cross Site Request Forgery
protection", "Why might a user encounter a CSRF validation failure after
logging in?"), so a form token fetched by one flow went stale when another
flow of the same customer signed in. Fix: a customer's flows take turns
(`Customers.turns`); a test board that rotates the token at sign-in refused
none of 30 posts with the fix and some without it.

## A corp case record timed out at 60 s in the full verify

### Symptom

The full `bin/verify`, the first run on the rebuilt platform VM:
acceptance 91 passed, 0 failed, 3 errors, 1 skipped. All three errors are the
setup of `test/test_corp_authz.py`: `POST /api/sessions/2655/cases/` (the
option-flip window, 09:42:37 UTC) read nothing for 60 s
(`requests.exceptions.ReadTimeout`). No earlier kept verify log has this
timeout.

### How it was measured

`POST cases/` records the case, then observes the objectives:
`effect.read_changes` ran `mysqlbinlog` over every binary log of the range's
corp-db and parsed the decoded text in Python, and only then dropped changes
before the session start. On range 2 after the run, inside `cr-platform`
(2 vCPUs), idle: 17,345,172 bytes, read 0.8-5.0 s, parse 2.9 s, 22 changes.
Most of it is the target's set-up at the range host's boot (`binlog.000002`,
2,997,096 bytes). The corp fixture runs two sessions side by side, and each
fires `cases/` twice and then `POST objectives/`, `GET objectives/` and
`GET score/` together, each with the same read and parse, beside eleven other
acceptance processes; the red console polls the same read every 10 s.

### Cause

Every observation re-read and re-parsed the whole binary log, so its cost
grew with the range host's age, not with the session, and under the
acceptance load one record went past the client's 60 s.

### Fix

Fix: `mysqlbinlog --start-datetime` from a minute before the session start, in
UTC (`TZ=UTC`: `mysqlbinlog` reads the value in its own local time zone; with
`TZ=Asia/Seoul` the same value read the whole log, with `America/New_York`
none of it). The Python filter by session start stays. Same range, same
window: 91,277 bytes, read 0.28 s, parse 0.004 s, the same 22 changes.

## Answer-blind walk round 27: a late Kali pass, slow answers, F5's first note

### F6's sqlmap steps passed 20-30 s after sqlmap exited

Symptom, 2026-11-17: in F6 step 2 (`dump`) sqlmap printed `[*] ending @
22:47:14`; 20 s later the step still showed the still-running line and it passed
20-30 s after the exit. F5's Kali steps passed within 6 s. Step 8 (`replay`)
behaved like step 2.

Cause, from the code: the still-running line (`lesson.kali.running`) is the
console's own line, shown until it reads the step's end line after the
command in the Kali terminal; only then does it check with `ended: true` and
the server wait `RUN_ENDED_SETTLED` (3 s). Without it the server waited for
`RUN_SETTLED` (15 s) of quiet after the run's last request, then the next 5 s
poll, then the passing check's own work: 20-25 s and more. Step 8's point
names no terminal, so it never sends `ended`. Why the console missed step 2's
end line was not reproduced here; F6's command is about 240 characters and
F5's about 120, and the command line is matched as one logical terminal line.

Measured in `test_lesson_steps.py`, first second after the run's last request
at which a poll passes, terminal end not reported: 15 s before, 3 s after
when the Kali box shows no sqlmap on a terminal; 15 s while it still does.

Fix: a check without `ended` asks the Kali box (`attacker.typed_tool_running`,
`ps -eo tty=,args=`) whether the step's tool still runs on a terminal; once
it does not, 3 s of quiet is enough. A tool the platform fired has no
terminal and does not count; a box that does not answer keeps the 15 s rule.

### Each Kali poll read the whole run; the pass ingested the whole session

Measured in the same file: late in a 5-minute run a poll read records from
the step's start, a 6 min 10 s window, every 5 s; the passing check then
ingested the session from its start. Now a poll reads `RUN_SETTLED` plus the
5 s slack on each side (25 s) and the whole run only once that is quiet, and
the passing check and the replay check ingest from the run's first request.
Round 23 measured 0.7-9 s per press during a 2,000-request run, which this
read was.

### Answer submissions took 3.9-5.7 s now and then

Symptom: 6 of about 35 submissions in F5 and F6 waited over 2.5 s on
the checking line (F5 step 2 3.9 s, step 7 5.7 s); the rest were quick.

Profiled locally with `platform/` as the working directory: the check for F5
step 2 (`error`) does no Elasticsearch, Kibana or range call and took 1-7 ms;
step 7 (`scanner`) reads the run's WAF detections from the platform database
and took 0.12 s with 8,000 such rows held. Neither explains seconds.

What every request paid, by the code then (history: the check was removed
on 2026-11-21, see `docs/THREAT-MODEL.md`): `api.reachability` ran on every
request and caches the range's addresses for 30 s. The first request after
that rebuilt the list by reading each range's shape from the cloud API
(networks, servers, the carried segments' subnets, and the range's compose
document) one range after another, and every request arriving meanwhile waited
on the same lock. A refresh of R seconds every 30 s delays about R/30 of all
requests by up to R; 6 of 35 over 2.5 s fits R of 5-6 s. The live refresh
time was not measured here (no sign-in to the live platform from this
change), so this is the likely cause, not a proven one.

Fix then: the ranges were read at once (`ThreadPoolExecutor`, one worker per range).
Measured in `test_judge_reachability.py` with 8 stub ranges of 0.2 s each:
1.63 s before, 0.21 s after.

Not changed: a moved-to lesson sends its benign seed case on the learner's
first hint, skip or pass there, inside that request (`_seed_once_worked`,
one harness fire from Kali), and the platform database is
SQLite with no journal mode set in `cr/settings.py` (a rollback journal by
default), where a write waits for the reads running at the time. Since
2026-11-25 the store is PostgreSQL whenever `CR_DB_HOST` is set, as on the
range; SQLite is left for the unit tests (`docs/ARCHITECTURE.md`).

### F5's first answer counted as a wrong try

Symptom: a fresh F5 opens with the developer tools closed, and its first note
did not say to open them; a request sent before they open is not listed, so
a learner who answered the right sort value got `lesson.check.wrong.dev`,
which counted as a try, and the result page showed the step failed, then
passed.

Fix: the note opens the developer tools before the sort request
and says why, and the row-not-selected reply records no try, as the
address-side reply already did (`UNTRIED_REASONS` in `api/views.py`).

## Answer-blind walk round 28: `not status : 404` kept the 404 rows

### F3 step 4's query excluded nothing in `logs-1-*` and `logs-8-*`

Symptom, 2026-11-18: `url : *word* and not status : 404` still listed the
404 rows on ranges 1 and 8; `status : 404` matched nothing there. F5 and F6's
`status : 500` searches can fail the same way. Range 2 answered correctly.

Cause, confirmed read-only on the cloud stack: nginx's refused log writes
`status` at the top level of its JSON. The first refused record in a range's
data stream made Elasticsearch map a top-level `status` as `long` (ranges 1
and 8 had one such record each, the path-traversal case's
`GET /static/..%2F..%2F..%2F..%2Fetc/passwd` answered 400, sent on
2026-11-17 during `bin/verify` runs; range 2 had none).
Kibana 8.15's `DataView.getRuntimeMappings` (in
`@kbn/data-views-plugin/common/data_views/data_view.js`) leaves out every
runtime field whose name is a mapped field ("do not include fields that are
mapped"), so the data view's runtime `status` was no longer sent and KQL
queried the mapped field, which only the refused records carry. Against
Elasticsearch directly, `term status: 404` counted 0 on range 1 without the
runtime field and 3 (all Suricata) with it; `status: 500` counted 0 and 160.
The round 23 fix (`params['_source']['status']`) only mattered while the
runtime field was still sent; it never made the mapped field go away.

Fix: Filebeat's `nginx` branch renames `status` to `http.status`, the field
Suricata's HTTP records already use, so no record maps a top-level `status`
and the runtime field reads `doc['http.status']` for both. `ingest/elastic.py`
reads the refused record's status from `http.status`, and the runtime script
drops its `_source` branch. `test_filebeat.py` checks that no field the
refused log ships, after the collector's renames, has the name of a runtime
field in the session data view.

Existing data: a data stream keeps the mappings its backing index was made
with, so ranges 1 and 8 kept the top-level `status` until that data stream is
deleted. `bin/cloud up --replace` deletes the platform stack and creates a
new VM; Elasticsearch's data lives in the `esdata` Docker volume on that VM's
disk and only the platform store is backed up and restored, so after a
replace every data stream starts empty under the new collector config. A
`bin/cloud up` that resumes a standing VM keeps the old data streams; delete
`logs-1-sensors` and `logs-8-sensors` there by hand if they hold the mapping.

### The Kibana gate's refusal was English

Symptom: a Kibana call the gate refuses showed its reason in English on
Kibana's error page ("... is not a call Discover makes"), while the space
refusal and `/kibana-refused/` are Korean.

Fix: the gate answers with `kibana.refused.call` from the string table and
writes the English reason to the platform log (`api/views.py`
`kibana_gate`). A Kibana that does not answer gets 502 with
`kibana.unanswered`, the connection error going to the log. A non-GET to
`api/spaces/space`, which nginx answered with its own English 403 page, now
goes to the gate (`error_page 403 = @kibana-gate` in `platform/nginx.conf`)
and gets the same Korean refusal.

## The pvp demo period, 2026-11-27 and 2026-11-28

### A migration refused with "pending trigger events"

Symptom: the first replace from `demo` came up at training 0003; on
PostgreSQL the migration that dropped the bot-vs-bot rounds refused
("pending trigger events").

Cause: the delete of those rounds and the ALTER TABLE ran in one migration,
which PostgreSQL refuses; SQLite, which the unit tests use, does not.

Fix: the delete moved to a migration of its own, scoring 0002
(`0002_bot_vs_bot_rounds_removed.py`), run before training 0004. A store test
migrates a PostgreSQL store holding a running bot-vs-bot round and a detection
from 0003.

### Sign-out traded home and sign-in until 429

Symptom: after 로그아웃 the browser sent 249 to 394 requests in 10 s,
measured on the deployed platform, and sign-out did not seem to finish.

Cause: the server ended the session, but the console kept the signed-in user
in memory. The sign-in page saw it and went home, home's reads answered 401,
the 401 sent it back to sign-in, and the two pages traded places until the
rate limit answered 429.

Fix: sign-out, and a 401 from any call, clear the session the console holds;
every page unmounts, which stops its polls, heartbeats and event follower,
and the browser lands on the sign-in page once (`docs/DECISIONS.md`
2026-11-27 "Sign-out ends everything at once").

### The Kali terminal reloaded itself while ttyd's page loaded

Symptom: the Kali terminal pane showed '연결하는 중', then '연결하지
못했습니다'. ttyd's log showed a WebSocket opened and closed by the client
each second and a new process each time.

Cause: ttyd's page carries its 700 KB script inline in `<body>`. The
console's `shellStateOf` read `body.textContent` before xterm existed, found
numbers like `574` and took the page for a 5xx gateway page. It reloaded the
iframe every 2 s and gave up after five reloads.

Fix: a page with a `<script>` is never taken for a gateway refusal; a front
end test holds it (`docs/DECISIONS.md` 2026-11-28 "pvp demo check").

## Answer-blind walk round 28: early rule checks, late passes, a slow verdict and open

### F4 step 7 judged a correct rule wrong a second after the search

Symptom, 2026-11-18: with a correct rule, the check-my-rule-alerts button pressed about
1 s after the search answered `lesson.xss.fail.write.silent` (check the
`content`); 3 s later it passed, and the result page showed the step as
failed, then passed.

Cause, from the code: `_rule_fired` ingested and, finding no alert for the
learner's sid, judged at once: `silent` when the sensor's `http` event was
already searchable, `unrecorded` when it was not, both counted as a wrong
try. Round 23 measured a record searchable 3.3-5.0 s after its request, so a
check a second after the search could not see the alert yet.

Fix: while the newest matching request is younger than `ALERT_ARRIVES`
(10 s), a check with no alert answers `lesson.check.alert_pending`, records
no try (`UNTRIED_REASONS`), and the console checks again every 2 s in the
same way; only after the 10 s does a missing alert fail the rule. F4's last
step (`replay`, `sent` attack) judged its attack search the same way and now
answers the same. Tests:
`test_a_check_pressed_before_the_alert_could_be_collected_waits_for_it_and_is_no_wrong_try`,
`test_a_replay_checked_before_the_attack_s_alert_could_be_collected_waits_for_it_and_is_no_wrong_try`.

### F6 step 8 passed 11.7 s after sqlmap exited

Symptom: the replay line reporting the attack request blocked appeared about 11.7 s after sqlmap exited;
step 2 passes in 7.3 s.

Cause, from the code: step 8 (`replay`) has no terminal end line, so the
console polled it every 5 s. A poll less than 3 s after the run's last
request answered "settling" without asking the Kali box, so the pass waited
for the next 5 s poll. The passing check then read the run from
Elasticsearch three times: `_run_seen`, the ingest when the run is recorded,
and a second ingest in `_kali_replayed`.

Fix: a check whose tool has left the Kali terminal (`ps`) or whose end line
was seen answers `kali.ending` while the 3 s of quiet run out, and the
console then checks every second; the replay passes the run's `settling`
state through and a press meanwhile is no wrong try; `_kali_replayed`
ingests again only when the run's 949110 is not in the session yet.
Measured in `test_lesson_steps.py` over each phase of the 5 s poll, worst
second after the last request at which the replay passes: 7 before, 4 after
(plus the check's own work); ingests of the run in the passing check: 2 ->
1. Test:
`test_the_f6_replay_passes_within_a_few_seconds_of_sqlmap_s_exit_whenever_the_console_s_poll_falls`.

### F6 step 7 passed before nginx reloaded

Symptom: the step passed the moment nano saved the exclusion file, before
`nginx -t` and `nginx -s reload` ran; a file nginx refuses passed as well.

Cause: `_waf_changed` read only the file.

Fix: the step's note already says nano's exit runs the config test and the
reload, so the check now needs both: the exception gone from the file and an
nginx worker started after the file was last written
(`crs.reloaded_since_written` compares the file's `date -r` time with the
start of the master's children from `/proc/<pid>/stat`). A failed `nginx -t`
stops the `&&` before the reload, so no new worker starts. Meanwhile the
check answers `lesson.miss.fail.narrow.reload` (`loud`). Test:
`test_narrowing_passes_once_the_declared_exception_is_gone_from_the_waf_s_file_and_nginx_reloaded_it`.

### 3.2 said the final check was running 18 s after 0:00

One observation (3.1 about 5 s, 3.3 about 3 s, 3.4 about 6 s). The window's
own attack in 3.2 runs about 50 s from the window's midpoint, so it had
settled long before the end; the judgment was not waiting on it.

What the verdict waits on after the time is up, by the code: the engine's
next tick (`CR_SCENARIO_TICK`, 2 s); in that tick, when the 15 s observation
is due, `_observe` ran before the judgment: a customers refresh (a range
call), `_ingest` of the last 180 s (one 5,000-document page, with a sqlmap
run in it), and every 20 s a WAF read; then `judge_window` with its own
customers refresh and WAF snapshot; then the console's next 5 s poll. A due
observation, the judgment and a full poll interval together fit 18 s; which
part was slow on the live range was not measured here.

Fix: the tick judges a finished window before a due observation, and once
the window's time is up the console reads the status every second and the
button says `scenario.done.judging` (judging the result). Test:
`test_a_window_whose_time_is_up_is_judged_before_the_engine_s_slower_observation_of_the_range`.

### Start to an open console took 14-18.6 s

What the open did after choosing the session's range, by the code, one after
another: aim the attacker (a cloud read of the range's shape and a proxy write), the
WAF posture (`crs.apply`: read, list workers, write, `nginx -t` and reload,
poll for new workers), the sensor's rule file when the posture has its own
(write, `reload-rules`), the baseline (the board's accounts), then the
lesson's seed case (one curl from Kali); the Kibana space was already set up
beside these. Before the session row, the readiness check read the ground
truth and the sensor rules one after the other.

Fix: the attacker, the baseline, the WAF and the sensor run side by side;
the seed waits for the WAF, the sensor and the attacker, so it still sees
the lesson's posture; the readiness reads run side by side. Nothing the
range reset does was skipped; the range is set up the same way. Measured in
`test_lesson_api.py` with every range call costing one 0.2 s round trip, a
guided open with its own sensor rules: 10.3-10.4 rounds before, 6.3 after
(10 calls; the WAF's 5 calls and the seed are the chain left). The live
cost of each call and the console's own load after the 201 (Kibana iframe,
first reads) were not measured here. Test:
`test_a_guided_open_sets_up_the_waf_the_sensor_the_attacker_and_the_ground_truth_side_by_side`.

## Answer-blind walk round 28: F5's ring, the comment body in 3.4

### F5's first note pointed one way and the ring another

Symptom: F5 step 1's note says to open the developer tools first, but the
ring sat on the sort control. The note also said a request sent before the
developer tools open is not listed; the walker saw a `?sort=` request sent
before opening them in the Network panel.

Cause: the step declared the sort control as its first locator. The console
keeps every site request from page load (`api/site.py`, `kept`), and opening
the panel reads them from the start and keeps the current page's rows
(`devPoll`, `devTake` in `blue_dev_script.html`), so a request sent before the
panel opens is listed. The round-27 entry above repeated that claim.

Fix: the step rings the developer tools toggle until they are open, then the
sort control, then the Payload tab, as F4's first step does
(`dev: toggle, until: dev_open`); the false sentence is dropped.

### 3.4: the comment body was nowhere a learner could read

Symptom: 3.4 asks for an IDS rule on the URL-encoded comment body, but the
alert's JSON in Kibana carries no body, so the learner could only guess the
payload from the WAF rule names.

Cause: `SecAuditLogParts ABIJDEFHZ` is a ModSecurity v2 list. In v3 the
request body is part C, and D, I and K are not implemented (Reference Manual
v3.x, `SecAuditLogParts`; `transaction.cc` writes `request.body` only for
part C), so the audit record had no body. The session view hides
`transaction.*` as well, and Suricata's eve output logs no bodies.

Fix: `SecAuditLogParts ABCEFHJZ` (since 2026-12-07 `ABCFHJZ`, with no response body, DECISIONS 2026-12-07); the session view adds `request_body`, the
body as sent, read from `transaction.request.body`, with the rest of
`transaction.*` still hidden; 3.4's second hint sends the learner to that
field. A test comment the learner posts from the website pane carries the
browse marker, not a customer request's, so the final check does not count
it as a customer false positive.

## A Kali VM booted without cloud-init

### Symptom

2026-11-18, on the Heat range: a slot's Kali booted, logged root in on
ttyS0, started ssh and `web-proxy.service`, and ran no cloud-init unit, so
its control port never took the platform's key or `/etc/slot.env` and the
platform reported `cr-kali is SETTING_UP` until the stack was rebuilt (the
reset waits 1800 s). Seen on `cr-slot-2`'s Kali created 04:04:53Z, and on
the Kalis of `cr-slot-2` (stack created 04:47:52Z) and `cr-slot-3`
(05:31:42Z) at once, both stuck until rebuilt at about 11:20Z: two of four
stacks. A rebuild of the same server from the same image booted fine, so
the fault is in the boot, not the image.

### How it was measured

The Nova console logs of one stuck Kali (the one created 04:04:53Z; its
clock was set to 04:05:17Z at boot) and three READY ones from `cr-kali-bake1`, and on a READY Kali `/run/cloud-init/ds-identify.log`,
`/run/cloud-init/cloud-init-generator.log` and the unit files.

| | stuck | READY |
|---|---|---|
| systemd's generators, switch-root to unit loading | 17.87 s to 37.57 s | 8.01 s to 9.67 s |
| `systemd-sslh-generator` | `'/usr/lib/systemd/system-generators/systemd-sslh-generator' terminated by signal ABRT.` at 20.62 s | no such line |
| cloud-init lines on the console | 0 | 121; `Datasource DataSourceConfigDrive [net,ver=2][source=/dev/sr0]` |
| config drive | `sr0` probed at 6.15 s in the initrd | `sr0` probed at 4.88 s |

On a READY Kali `cloud-init.target` is `enabled-runtime`: the only link that
pulls it in is `/run/systemd/generator.early/multi-user.target.wants/cloud-init.target`,
which `cloud-init-generator` writes after `ds-identify` returns 0 (its log:
`ds-identify rc=0`, `enabled via /run/systemd/generator.early/...`). The
unit file says so: "cloud-init.target is enabled by cloud-init-generator".
`ds-identify` itself found `ConfigDrive` (`ISO9660_DEVS=/dev/sr0=config-2`)
and would have found `OpenStack` by DMI (`DMI_PRODUCT_NAME=OpenStack Nova`)
without the drive, so a datasource miss does not explain a boot with no
cloud-init unit.

### Cause

systemd runs the generators in parallel and stops waiting for the rest
when one dies by a signal. In systemd's `src/shared/exec-util.c`
(`do_execute`, main branch read 2026-11-18) the parallel wait loop is
`r = pidref_wait_for_terminate_and_check(t, pidref, WAIT_LOG); if (r < 0)
return r;`, and `src/basic/process-util.c` returns `-EPROTO` with
`'%s' terminated by signal %s.` for a child killed or dumped by a signal,
which `EXEC_DIR_IGNORE_ERRORS` does not cover; each generator is forked
with `FORK_DEATHSIG_SIGTERM`, so the ones still running get SIGTERM when
their parent returns. The stuck boot printed that very line for
`systemd-sslh-generator`, on a boot about twice as slow as a READY one,
which leaves `cloud-init-generator` (`ds-identify` took 0.6 s on a fast
boot) still running when sslh's generator died; it never wrote its link.
`systemd-sslh-generator` belongs to the `sslh` package, which
`kali-linux-headless` depends on; the Kali has no `/etc/sslh/` and
`sslh.service` is disabled. Why it aborts after printing "Configuration
directory '/etc/sslh/' does not exist! No units generated." is
**[unverified]**; that the stuck Kalis of 04:47:52Z and 05:31:42Z died the
same way is **[unverified]** (their consoles were not kept).

### Fix

`deploy/roles/kali/install.sh` (`cloud_init_on_every_boot`) masks sslh's
generator with a link to `/dev/null` in `/etc/systemd/system-generators/`
(systemd.generator(7): "A symlink to /dev/null or an empty file can be used
to mask a generator"), and links `cloud-init.target` into
`/etc/systemd/system/multi-user.target.wants/`, so cloud-init runs even if
another generator dies and takes `cloud-init-generator` with it. This needs
a new Kali bake (`docs/OPENSTACK.md` §3.6) under a new name, `cr-kali-bake2`,
and `compute.images.kali: cr-kali-bake2` in `cloud.yaml`; the stacks still
on `cr-kali-bake1` keep the race until they are replaced.

## The platform lost its OpenStack password after a `chown -R` of `/opt/cr`

### Symptom

On 2026-11-29, after a session ran `chown -R` on `/opt/cr` on the platform VM,
the platform could no longer read its OpenStack password.

### Cause

The platform container runs as uid 10001 and reads its secret files under
`/opt/cr` (`openstack-password`, `claude-oauth-token` and `bots-launcher-key`
owned by 10001 with mode 600, `store-password` owned by 10001:999 with mode
640). The VM's user data creates them so (`deploy/openstack/platform.yaml`,
after its one `chown -R ubuntu:ubuntu /opt/cr` of the fresh clone). A later
`chown -R` hands them to another owner, and the container can no longer read
them.

### Fix

Never run `chown -R` on `/opt/cr`, and never change the owner or mode of its
secret files. When a file under `/opt/cr` needs another owner, change that one
file. If it already happened, put each secret file back to the owner and mode
above, or rebuild the platform VM (`bin/cloud up --replace`).

## A replace's give-back got a 504 from Nova

### Symptom

On 2026-12-08 (UTC+9), `uv run bin/cloud up --replace` made the new stack
`cr-platform` beside the serving `cr-platform-b`, detached the old VM's
`cr-platform.mgmt` port at 18:53:58 and moved the floating IP to the new
port at 18:54:12. The hand-over's first step, the ssh that waits for the new
VM's cloud-init and checks `cr-platform.service`, started at 18:54:26 and
failed at 19:01:37. The command then moved the floating IP back (19:01:41),
found the port detached and ran `openstack server add port` for the old
server at 19:01:48, which ended at 19:07:02 with `HttpException: 504 ...
/os-interface, 504 Gateway Time-out`. The command exited there: the old
VM's `platform` and `refill` stayed stopped, the new stack stayed, and the
hand-over's own error was never printed. A minute later Nova's event list
(`openstack server event list <old server>`) showed a `stop` on the old
server, which was `SHUTOFF` from then on.

### Cause

`give_back` in `bin/platform-rebuild` ran its steps in a row with no
handler, so the exception of the port attach skipped the rest (start the
services, delete the new stack) and replaced the exception it was called
for. Why Nova's attach ran past the API's timeout and why the server was
stopped a minute later is **[unverified]**; the attach went through later
when tried again by hand.

### Fix

The failure path prints the first failure (type and message) before it
does anything, then runs every give-back step even when one fails: the
floating IP back; the port attached again, up to three tries 30 s apart,
counted as attached once `openstack port show <port> -c device_id` names the
old server; the old server started when it is `SHUTOFF`, and waited for
until it answers ssh; its two services started, or `docker compose up -d`
when the server had to be started; the new stack deleted. It ends with one
error naming the first failure and each failed step with the command to run
by hand (`docs/OPENSTACK.md` §5.3, step 5).

### Recovery by hand

When a replace stops this way, with `<old>` the serving stack's server,
`<port>` the `cr-platform.mgmt` port and `<new stack>` the stack the replace
made:

```bash
openstack server show <old> -f value -c status          # SHUTOFF: start it
openstack server start <old>
openstack port show <port> -f value -c device_id        # empty: attach it again
openstack server add port <old> <port>
ssh ubuntu@<platform address> 'cd /opt/cr && sudo docker compose up -d'
curl -s -o /dev/null -w '%{http_code}\n' http://<platform address>:8000/api/auth/csrf/   # 200
openstack stack delete --yes --wait <new stack>
```

Check that the floating IP is on the old stack's port (`openstack floating
ip show <address> -c port_id`) before deleting the new stack; until the new
stack is gone, `up` refuses because both stack names stand.

## The round end, the version record and the judge, timed on 2026-12-14

Measured from round events after user-orders #210 moved round ends and the
platform's follow-ups onto timers and box notices (rounds 1764-1782, w1).

- A WAF reload in the terminal to its version record: `live_at` to
  `rule.applied` took 0.22-0.37 s over 12 reloads (rounds 1764-1770).
- The third mistake to `round.ended`: 5.54 s in round 1770 (mistake
  00:05:45.92, `round.ending` 00:05:51.31, `round.ended` 00:05:51.47).
  Meanwhile the platform put back the failed version 5; its
  `rule.rolled_back` was logged at 00:05:51.57, after the end. The other
  put-backs of rounds 1765 and 1770 took 3.6-5.6 s. Whether the end waited
  for the put-back was not checked.
- A round with no requests to `round.judged`: round 1766, ended by its time
  limit, logged `round.ending` 1.13 s after `ends_at` 23:49:03.86,
  `round.ended` 0.39 s later and `round.judged` 30.50 s after that
  (`CR_JUDGE_AFTER_SECONDS`, default 30). Round 1767, ended by a forfeit, was
  judged 29.95 s after `round.ended`.
- Ten consoles on waitress's 48 threads: ten staff sessions opened round
  1782's event stream; all answered 200 within 1.37 s and the platform's
  connections on port 8001 went from 1 to 11, holding 10 threads. Meanwhile
  20 `auth_csrf` calls had a median of 13.4 ms (14.9 ms before) and a maximum
  of 81.9 ms (51.5 ms before), `round_read` took 51 ms (median 49 ms before)
  and the defence alert read 188 ms.
- In the same runs 2 of kali's 487 EXECVE records arrived cut after `argc=2`,
  so a login shell's `id -u` showed as a command `'' ''`. `sandbox/attacker.py`
  drops a record that lost its arguments when its program is a login start
  program. The cause is kali's audisp-syslog, below.

## The infra sent lines out of order after a collector outage (2026-12-16)

Before user-orders #217 the judge ran 30 s after the end, whatever had
reached Elasticsearch. Since #216 the infra's rsyslog kept one queue per kind
of line, and after the collector came back each queue emptied on its own
retry time. With Ubuntu 24.04's rsyslogd 8.2312 on the development VM and a
fake collector stopped for 20 s, the old setting sent eight WAF lines ahead of
Suricata and edge lines it had received before them; one queue for every line
sends them in the order received. #217 moved the infra to one queue
(`cr-infra-bake15`) and made the judge wait until a line of kali's command
record stamped at or after the end is in Elasticsearch.

Live on round 1850 (w1, 2026-12-16): with `cr-collector` stopped, the attack
at 18:23:17Z took 3 objectives and the round ended at 18:23:23.5Z; the end's
read left its kali line 0.5 s later. The collector stayed down 90 s, the
score read `pending`, and `round.judged` came at 18:25:05.0Z with
`logs_caught_up: true`, 10.5 s after the collector started again (101.5 s
after the end, 71.5 s past the old judge time). All 3 objectives were
detected by WAF 942100.

## A range was ready before its target's clock followed the platform (2026-12-16)

In acceptance on 2026-12-16 `test_corp_authz` failed on round 1873: the
target logged `corp-rogue-admin` lost at 19:27:52.563Z (its commit time), but
the sign-up request that made the admin left at 19:27:53.63Z and its IDS
alert is stamped 19:27:53.56Z. The target ran over 1 s behind the platform
and the infra, so the sign-up fell after the loss, left the objective's
attack actions, and only the nonce GET before it stayed: detection X. The
judge ran on time (`logs_caught_up: true`). The range was deleted before its
clock could be read; the same kind as user-orders #65 (2026-12-01).

Cause, traced on a new w2 range (allocation 1879, slot 1, 21:25-21:28Z): the
first `runcmd` restarted `systemd-timesyncd` and the next command wrote
`/var/lib/cr/ready` (`booted` and `site_booted` in `sandbox/stack_plan.py`);
nothing checked the clock. No VM had chrony, and `timesyncd.conf.d` held only
`60-cr.conf`. Until cloud-init's last stage the VMs ran on the compute node's
clock: the target 0.343 s and the infra 0.509 s behind the platform. The
target's `systemd-timesyncd` began syncing at 21:27:55.73Z and the target
marked itself ready 1.1 s later at 21:27:56.83Z. `systemd-timesyncd` steps
only an offset of 0.4 s or more and slews a smaller one, so at ready the
target was still about 0.3 s behind (0.071 s at 21:28:08Z, 0.016 s at
21:28:23Z); a lost first NTP query leaves the VM unsynced until the next try.
Once synced, all 4 VMs stayed within 19 ms of the platform from 21:28:39Z to
21:42:49Z, the target farthest. The two w2 targets of the failed run read
`NTPSynchronized=no` with server `ntp.ubuntu.com` at 21:18:48Z and followed
the platform only from 21:20:05Z and 21:20:14Z, when cloud-init's last stage
restarted `systemd-timesyncd`; their rounds started at 21:20:25Z and
21:20:29Z.

Fix (user-orders #218, DECISIONS 2026-12-16 "A range VM is ready only once
its clock follows the platform"): every VM runs `/usr/local/sbin/cr-clock-synced`
as the last condition before `ready`. It passes once `systemd-timesyncd`
follows the platform's `cr-mgmt` address, is synchronized, and an NTP query
sent straight to the platform measures an offset within `CLOCK_SKEW`
(100 ms). It checks every second, restarts `systemd-timesyncd` every 10 s
while unsynced, and marks the VM `failed` after 180 s, with the reason in
`/var/lib/cr/clock`.

Live after the fix, a new w2 range (allocation 1880, slot 1) was ready in
151 s (22:12:36-22:15:07Z). `/var/lib/cr/clock`: kali `-0.096 s` (first sync
22:14:04Z, ready 22:14:14Z after 10 s), waf `-0.001 s`, infra `-0.000 s`,
target `-0.000 s` (first sync 22:15:01.56Z, ready 22:15:02.98Z). Asked
straight against the platform's chrony at 22:16:17Z: kali -1.9 ms, waf
-0.8 ms, infra -0.8 ms, target -0.8 ms, all 4 following 10.31.0.12 (the
platform's `cr-mgmt`) with `NTPSynchronized=yes`.

## Kali's command record lost records audisp-syslog cut in two (2026-12-20)

user-orders #241. A record is not cut at an argument: it is cut at a byte, and
both halves are then dropped or kept on kali itself.

1. **audisp-syslog splits a record into two syslog messages.** Kali's auditd
   is 1:4.2.1-1.3 (`dpkg -l auditd libauplugin1`; `apt-cache policy auditd`
   offers nothing newer from `kali-last-snapshot`). Its `auplugin_fgets`
   compacts its 16 KiB buffer only when the buffer is already full on entry; a
   read that fills the tail mid-line hands out the start of the line as a whole
   record and the rest as the next one. Upstream fixed it in v4.2.2 ("Fix
   auplugin_fgets partial-line boundary handling", 2026-09-26); Debian forky
   (its Release of 2026-12-20 02:15 UTC) and sid have 1:4.2.2-1, and
   kali-rolling (its InRelease of 2026-12-18 12:06 UTC) still 1:4.2.1-1.3. Built locally from Debian's
   4.2.1-1.3 source with audisp-syslog's loop, 8000 records written to a pipe
   came out as 8029, 29 of them cut; the 4.2.2 file gave 8000 and none.
2. **kali's rsyslog filter drops what was cut.** `command-shipper.conf` sends a
   line only if it holds `type=EXECVE`, or `type=SYSCALL` with one of the keys.
   A `SYSCALL` cut before its `key=` and the tail of any cut record (no
   `type=` at all) stay on kali. So a cut `SYSCALL` loses the whole command,
   and a cut `EXECVE` keeps `argc=` and loses the arguments after the cut.
   Nothing after kali cuts: the infra relay, Filebeat (`max_message_size:
   4MiB`), the `kali_audit` processors and the parser pass the line whole.

Measured on one w1 range (allocation 2010, slot 1), the `kali` account running
`/bin/echo alpha beta gamma delta epsilon r241-` (`argc=7`) 400 times, 0.05 s apart:
`/var/log/audit/audit.log` held all 400 `EXECVE` records whole; audisp-syslog's
journal held 9394 records, of which at least 49 were cut (34 `SYSCALL`, 11
`PROCTITLE`, 2 `PATH`, 2 `USER_START`; a record cut inside its own header,
such as the 4 `SYSCA` lines, is not counted), and 63 lines with no `type=`;
the 1689 `EOE` records the journal holds are not in audit.log. In `commands-1` all 400
`EXECVE` documents were whole and 3 had no `SYSCALL`; `attacker.shipped` gave
397 of the 400 commands. For one of them, serial `1797736223.000:235`,
audit.log has the whole `SYSCALL` (`comm="echo" ... key="commands"`), the
journal has it ending at `comm="` and a separate line starting `echo"
exe="/usr/bin/echo" ... key="commands"`, and Elasticsearch has only its
`EXECVE`. In the store's `commands-*` since 2026-12-15, 56 of 2589 heartbeat
events have an `EXECVE` with no `SYSCALL` (serial 145 nine times and 187 seven
times, which suggests the same place in each boot's record stream; not checked), one `EXECVE` is cut at
`a0="/bi` and one at `msg=audit(17`; none of the 580 other commands lost its
`SYSCALL`.

The fix reads auditd's own log instead: rsyslog's `imfile` takes
`/var/log/audit/audit.log` under the tag `audisp-syslog`, so the shipper's
filter, the infra relay and Filebeat stay as they are, and the syslog plugin is
set `active = no`. Applied by hand on the same kali (plugin off, `kill -HUP`
auditd, rsyslog restarted) the same 400 commands (numbered this time) gave 400 whole `SYSCALL` and
`EXECVE` pairs in `commands-1` and 400 commands from `attacker.shipped`; the
enrichment separator arrived as `#035`, which `ENRICHMENT` splits; a heartbeat
was stamped 5-9 ms after its exec and ingested 0.07-1.1 s later; after `kill
-USR1` rotated the log, 5 more commands arrived. The change is in
`deploy/roles/kali/` since `cr-kali-bake16` (the range's since 2026-12-20
17:11 UTC+9): on its first slot 50 of 50 commands kept their `SYSCALL`, and
over five ranges 146 `EXECVE` records arrived, none without it.
