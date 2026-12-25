# Troubleshooting

Problems the range has had, how each was measured, what caused it and what
fixed it. Each case keeps the numbers it was decided on and names the tests of
its day, many of which went later. The rulings are in `docs/DECISIONS.md`; this
file is the path from symptom to fix.

Some cases are older than the present range, which since 2026-11-18 is one Heat
stack `cr-slot-N` of four VMs (kali, waf, infra, target). For the five days
before that a range was a set of containers on one host, and until 2026-11-13
it was four VMs of another layout, put back after each close. A case from those
times calls a learner's hold on a range a session. Until 2026-12-11 the sensor
read the leg between the WAF and the target, so a request the WAF refused never
reached it; since then it reads the plain leg between the edge and the WAF
(`docs/DECISIONS.md` 2026-12-11). Cases about parts the product no longer has
(the lessons, the scenarios, the old range host) are in this file's git
history.

"Range N" below is the session's range with stack number N, the number the
Kibana space `soc-logs-N` and the index `logs-N-*` carry (see the glossary in
`docs/ARCHITECTURE.md`).

## A VM's boot waited on snapd, and MySQL's start on its rollback segments

Symptom, 2026-10-24: a range took 86 s to be ready again after a close. Each
rebuilt VM took about 52 s to boot, and MySQL spent 19 s in InnoDB
initialisation on a data directory that was already filled.

Cause:

- The Ubuntu cloud image starts `snapd` and `ModemManager`, which the range VMs
  do not use, and the boot waits for `snapd.seeded`. `systemd-analyze blame`:
  `snapd.seeded.service` 15-18 s, `snapd.service` 14-16 s,
  `ModemManager.service` 7 s, with no snap installed.
- MySQL reads the headers of 128 rollback segments per undo tablespace
  (`innodb_rollback_segments`, default 128) one after another at every start:
  `strace` counted 718 reads of 16 KB. On an idle disk that took 2.2-2.9 s;
  with another VM writing to the same disk of the compute node the whole start
  took 10-19 s.
- Each synced write in a VM took about 27 ms: the disks are qcow2 overlays on
  the compute node's local RAID volume, opened with `cache=none`, so every
  `fsync` waits for that volume.

Fix: the WAF, infra and target images purge `snapd` and `modemmanager` and pin
them out (`/etc/apt/preferences.d/no-snapd-modemmanager`), and w1's `board-db`
starts with `--innodb-rollback-segments=1`, so its data directory is made with one
rollback segment per undo tablespace. The option must stay set: a data
directory made with one segment gets the other 127 at a start without it. MySQL
8.4 manual, 17.6.3.4: "The innodb_rollback_segments variable defines the number
of rollback segments allocated to each undo tablespace and to the global
temporary tablespace." One segment still allows 1024 concurrent read-write
transactions that both insert and update (17.6.6). Measured on scratch data
directories: 27 undo reads instead of 645-718, and segment initialisation in
25 ms instead of 2.2-2.9 s. On the range the start stayed at 18.5 s that day,
because copying the data in just before it kept the disk busy.

## Two sqlmap runs at once broke each other's session file

Symptom, November 2026: a sqlmap run ended "run failed" at the 600 s tool
timeout. It had sent 1,440 requests in its first minute, then 20 a minute.

Cause: a second sqlmap run against the same site started on the same kali. Both
wrote to `~/.local/share/sqlmap/output/<site>/session.sqlite`, and the second
run's `--flush-session` removed the first's. Two runs started together on one
session file broke the first (`disk I/O error`, `no such table: storage`).

Fix: a sqlmap case the platform runs writes to a directory of its own under
`/tmp/sqlmap-runs/` (`SQLMAP_RUNS` in `platform/sandbox/attacker.py`). The same
two runs with separate directories took 52 s and 51 s, against 51 s for one
alone. Runs typed in kali's terminal still share sqlmap's own directory unless
each is given its `--output-dir`.

## Discover asked for 7,575 fields; a record took 4-8 s to be searchable

Measured on range 1: a WAF record reaches the collector 0.4 s after its
request (file, log server, port 5140), is searchable in Elasticsearch 4-8 s
after it (six samples), and Discover took 4.9 s for a `log_source :
"modsecurity"` query and 10-13 s for its first load. Kibana showed a new record
7 s and 21 s after its request.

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

## A customer's own comment was refused with 403 by the site

Symptom, November 2026: `POST /posts/<n>/comments/` and `POST /accounts/login/`
of one customer answered 403 from the board itself, not from the WAF.

Cause: the board refused the CSRF token. The customers' program ran several
flows of one customer at once on one cookie jar, and Django rotates the token at
sign-in ("For security reasons, CSRF tokens are rotated each time a user logs
in", Django 5.2 reference, "Cross Site Request Forgery protection"), so a token
one flow had read went stale when another flow signed in.

Fix: the flows of one customer take turns (`turns` in
`deploy/roles/infra/customers.py`). A test board that rotates the token at
sign-in refused none of 30 posts with the fix and some without it.

## A Kibana search on `status` missed rows, and `not status : 404` kept them

Symptom, 2026-11-18: `url : *word* and not status : 404` still listed the
404 rows on ranges 1 and 8; `status : 404` matched nothing there. Range 2 answered
correctly.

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

Fix: Filebeat's `nginx` branch renames `status` to `http.status`, the field
Suricata's HTTP records already use, so no record maps a top-level `status`
and the runtime field reads `doc['http.status']` for both. `platform/telemetry/elastic.py`
reads the refused record's status from `http.status`, and the runtime script
drops its `_source` branch. `test_filebeat.py` checks that no field the
refused log ships, after the collector's renames, has the name of a runtime
field in the session data view.

## The pvp demo period, 2026-11-27 and 2026-11-28

### A migration refused with "pending trigger events"

Symptom: the first replace from `demo` came up at training 0003; on
PostgreSQL the migration that dropped the bot-vs-bot rounds refused
("pending trigger events").

Cause: the delete of those rounds and the ALTER TABLE ran in one migration,
which PostgreSQL refuses; SQLite, which the unit tests use, does not.

Fix: the delete moved to a migration of its own, scoring 0002
(`0002_bot_vs_bot_rounds_removed.py`), run before training 0004.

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

## An alert's record carried no request body

Symptom, 2026-11-18: a WAF alert's JSON in Kibana held no request body, so a
defender could only guess the payload from the rule names.

Cause: `SecAuditLogParts ABIJDEFHZ` is a ModSecurity v2 list. In v3 the
request body is part C, and D, I and K are not implemented (Reference Manual
v3.x, `SecAuditLogParts`; `transaction.cc` writes `request.body` only for
part C), so the audit record had no body. The session view hides
`transaction.*` as well, and Suricata's eve output logs no bodies.

Fix: `SecAuditLogParts ABCEFHJZ` (since 2026-12-07 `ABCFHJZ`, with no response body, DECISIONS 2026-12-07); the session view adds `request_body`, the
body as sent, read from `transaction.request.body`, with the rest of
`transaction.*` still hidden.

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
another generator dies and takes `cloud-init-generator` with it. Every Kali
image since `cr-kali-bake2` has both.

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
