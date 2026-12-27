# Threat model

This file says which attacker the test cases imitate, where that attacker
starts, and what the range cannot show. The range trains club members who are
about to run the club's servers, where AI agents and bots attack all the time.
The attackers that count are AI agents; the scanners and crawlers in the
customer traffic are noise for the defender to tell apart. The range covers
web attacks only. The surfaces and their protections are listed in the
security section of `docs/ARCHITECTURE.md`; this file explains why they hold
and where they stop.

## The threat

| | |
|---|---|
| **Threat emulated** | An attacker on the public internet with no account, going after the web application of the wargame in play; the two example wargames are a community board (`w1`) and a club's WordPress site at its July 2024 versions (`w2`). The attacker takes whatever is exposed. There is no phishing and no insider; the text of `w2`'s problem names one member's leaked login, which both players read. |
| **Attacker's position** | Outside the network. The attacker sends from the round's Internet origins, drawn from those the range declares (`platform/sandbox/declaration.yaml`); each origin is its own /24 with a declared country, and GeoIP gives the same country. At the start the attacker has no account on the target, no code running on it and no access to the internal network. |
| **Command and control** | None. Attack cases are fired from the attacker box (the round's kali VM, `training/attack/cases.py`); a human attacker works from the same box, through the web terminal or the site pane, and that traffic leaves kali under its current origin. Nothing left on the target calls back. |
| **What the attacker is after** | On `w1`, the password hashes in `auth_user`. The attacker steals them and submits them as loot. The platform counts them only if they exactly match the values the wargame's `/opt/range/reset` printed when the round started (`scoring/loot.py`); values nobody submitted count at the round's end when an answer the platform kept holds them. On `w2`, the members' password hashes, judged the same way, and two changes to the site's database, listed in the `objectives` of w2's document (`wargames/w2/wargame.json`): an ordinary member raised to board administrator, and a news photo deleted. Triggers in the database write each change with its time, and the target's own `/opt/range/check` prints them; the platform reads its output (`scoring/effect.py`) and no database itself. |
| **What the defence has** | Suricata; ModSecurity with the Core Rule Set (CRS) and nginx's `deny` and `limit_req` in front of the application; a shell on the WAF VM and one on the infra VM; their logs in Kibana; and the learner map. Nothing else. |

What each of these sees and what the defender can change:

- Suricata runs on the slot's infra VM and reads the plain HTTP between the
  edge, which ends the sites' TLS, and the WAF. It sees every request the edge
  passed, the ones the WAF then blocks included, and credits each alert to the
  client address the edge appended to `X-Forwarded-For` (a header from any other
  sender is not read).
- ModSecurity with the CRS stands in front of the application. It starts every
  round in `DetectionOnly` unless the problem's posture sets the mode: CRS logs
  and alerts but refuses nothing until the defender sets `SecRuleEngine On` in
  `crs-setup.conf` and reloads. nginx `deny` and `limit_req` refuse in either
  mode (`platform/sandbox/crs.py`, DECISIONS 2026-12-06).
- Suricata and ModSecurity send their alerts to the slot's Elasticsearch index.
  ModSecurity's audit log and nginx's JSON access log of every request
  (`deploy/roles/waf/sites.conf`) reach the defender's Kibana too.
- The edge's record of every request it passes or answers itself, with the
  WAF's answer and the site's own status the WAF names in `X-Upstream-Status`
  (`deploy/roles/infra/edge.conf`, index `logs-edge-<slot>`), is not in the
  defender's Kibana. The judge reads the attacker's requests from it; the
  platform reads no WAF access or error log.
- The defender changes rules only in two shells, as the `analyst` account; the
  defence API changes no rule. On the WAF VM its sudo allows only `nginx -t`,
  `-T`, `-s reload` and `systemctl reload nginx`. On the infra VM it allows only
  `suricata -T`, `suricata -r` on its own capture, `tcpdump` on the router's
  `dmz` NIC into its home and `suricatasc -c reload-rules`.
- The files the defender edits are the CRS setup and exclusion files, the nginx
  files under `/etc/nginx/defence/` (`deny`, `limit_req`) and the sensor's rule
  file.
- A WAF reload goes live as nginx reloads it and says nothing of the normal
  requests it refuses. It is refused only for a `limit_req` below the wargame's
  floor, a change that would blind the platform's records (log directives,
  includes, a file that is not regular) or a file past the size cap. An IDS
  reload is refused only for a rule that carries `config: logging`; any other
  goes live with no test and no warning.
- The platform replays the round's benign requests against each WAF version in
  the background. A human defender's version counts one mistake when its nginx
  `deny`, or its `@ipMatch` while the engine is On, covers a customer address, or
  when the WAF answers one of the benign requests itself in the replay; the
  platform then puts the previous version back while the failed one is still the
  newest.

## The stages it reaches

The stages come from Mandiant's targeted attack life cycle, which has eight.
Three of them happen in the range.

| Stage | Cases |
|---|---|
| Initial compromise | the nine `board-sqli-*` cases, both `board-xss-*` cases, `club-sqli-post` |
| Escalate privileges | `club-forged-admin` |
| Complete mission | `board-path-traversal-static`, `club-sqli-read`, `club-photo-delete` |

Benign cases are in no stage.

## What it cannot show

**Five of the eight stages never happen.**

- No case scans, so initial reconnaissance is missing. A scan a human runs
  from kali is a free action: recorded, never scored as a case.
- Establish foothold, internal reconnaissance, move laterally and maintain
  presence are missing because no case runs code on the target. The databases
  answer only inside the target VM, so they can be reached
  only through the application, and the attacker never gets a foothold on the
  operating system.
- Privilege escalation happens inside the application only. MangBoard
  2.1.1 on w2 takes a member cookie with an empty signature, so a forged cookie
  raises an ordinary member to board administrator (`club-forged-admin`).
- The case files name no stage, so the table above is kept by hand against
  them.

**Only the declared objectives count.** On `w1` that is the stolen
`auth_user` hashes. On `w2` it is the members' hashes and the two database changes in
the `objectives` of `wargames/w2/wargame.json`. An attack that achieves anything else scores as
if it achieved nothing.

**Benign traffic is a handful of cases and a modelled population, not real
users.** Locust on the infra VM (`deploy/roles/infra/locustfile.py`,
`sandbox/customers.py`) replays the round's benign requests from the people and
bots `platform/training/traffic/customers.yaml` describes, and the platform fires
the benign cases. Several benign cases look like an
attack: a search with an apostrophe (`board-normal-search-with-apostrophe`), a
news search for "SQL Injection" (`club-normal-news-search`), and comments that
hold SQL, template or `<script>` text (`board-normal-comment-sql-join`,
`board-normal-comment-template`, `club-normal-gallery-comment`).
These catch a rule that fires on everything; they do not estimate a false
positive rate against real users.

## The platform

**The platform API authenticates the caller and checks the seat.** Every
`/api/` endpoint needs a signed-in Django session or, for a bot, a player
token (`Authorization: Bearer`, shown once when the round is created and
stored only as a hash). Besides sign-in and sign-up, two reads answer anyone,
for the main page: `GET /api/problems/` (id, wargame and title of the published
problems) and `GET /api/wargames/` (id, name, lead and host of their wargames). The terminals, `/kibana/` and `/site/` ask the
platform through nginx's `auth_request`. The first start makes `admin` with
the password `123456`, and nothing makes anyone change it, so the password
stops nobody who knows the default. Sign-up is refused with
`sign_up_internal_only` outside the networks `CR_SIGNUP_FROM` names; left
unset, those are the private ranges and loopback (`SIGN_UP_FROM` in
`cr/config.py`), or every address once both Turnstile keys are set. With
both keys set, a sign-up must also pass the Turnstile challenge, unless a
staff session sends it. A sign-up makes an inactive account that cannot
sign in until staff approve it (`staff_user_approve`). A signed-in user reaches an allocation
they opened or a round in which they hold a seat (`training/round/auth.py`):
the attack API answers only the attack seat, the defence API only the defence
seat, and any other caller gets 403. Staff operate every allocation and are
the only ones who change the range (`/api/staff/range/` writes) or manage
accounts. One person cannot hold both seats of a pvp round
(`already_playing`).

**Kibana shows a defender their round's logs only.** Elasticsearch and
Kibana run without security. They publish their ports only on the platform
VM's loopback, and inside Docker they answer every container on the compose
network `mgmt` (the platform and the collector); the `bots`
service stands on its own network `bots`, shared only with the platform, so a
bot run reaches them only through the platform (`platform/tests/test_compose.py`).
Kibana's own documentation says spaces are no boundary without security:
"controlling feature visibility is not a security feature" (Kibana 8.19,
Spaces). Each slot has a space (`soc-logs-N`) whose data view is
`logs-N-*`; N is the slot number (see the glossary in
`docs/ARCHITECTURE.md`). The boundary is the platform's gate in front of
every Kibana API call in a space (`/kibana/s/<space>/api/` and
`/internal/`, which nginx hands to Django's `/kibana-gate/` with the raw
URI; `training/defence/kibana_gate.py`, `sandbox/kibana.py`). The gate
forwards a call only when:

- the space is that of a round in which the user holds the defence seat, and
  the round is still open in Kibana: from its creation until its range is
  returned or a newer round starts on that range, also after its end, since
  Kibana is where the defender looks up what the round's logs held (staff:
  any space);
- the call is on a short list of what Discover asks (capabilities, settings
  read, the space's data view and saved search read, field list, value
  suggestions, `ese` search and its polls and cancels); everything else is
  403, among it `/internal/bsearch`, the `es`, `esql`, `sql` and `eql`
  strategies, Dev Tools' console proxy, saved object and data view writes,
  advanced settings writes and `resolve_index`;
- every index the call names is exactly the slot's pattern (`params.index`
  of a search, `pattern` of the field list, the index in the value
  suggestions path), so a hand-typed `logs-2-*`, `logs-*`, a list, or a
  backing index `.ds-logs-2-...` is refused;
- nothing in the body or query names `index`, `_index`, `indices`,
  `namespace`, `namespaces` or `target_index` (a `term` on `_index` that
  matches the slot's pattern or its backing indices excepted), which shuts
  terms lookup and cross-space reads;
- nothing names a query whose source the gate cannot see into: `wrapper`
  (base64 text Elasticsearch decodes into a query), `more_like_this`,
  `percolate`, `pinned`, an `indexed_shape` of `geo_shape` or `shape`, or
  the `rule` query (caught by its `ruleset_id` or `ruleset_ids`, since a
  field may be named `rule`);
- a search holds only the parameters Discover sends (`index`, `body`,
  `size`, `track_total_hits`, `preference`) and only the body keys it sends
  (`query`, `aggs`, `size`, `sort`, `search_after`, `fields`, `_source`,
  `stored_fields`, `script_fields`, `runtime_mappings`, `version`,
  `timeout`), so `suggest`, `suggest_field`, `knn`, `retriever`, `rank` and
  a body key moved out among the parameters are refused, and its
  `runtime_mappings` do not name `@timestamp`, whose runtime form would
  replace the field the time filter below reads; its
  aggregations are only the shapes Discover sends for its histogram, the
  field popover and Field statistics (`date_histogram`, `histogram`,
  `terms`, `filters`, `filter`, `sampler`, `random_sampler`, `min`, `max`,
  `value_count`, `cardinality`, `stats`, `percentiles`, each with the
  settings Discover gives it), so `global`, `significant_terms`,
  `significant_text`, a `background_filter` and every other aggregation are
  refused, and so is a `min_doc_count` below 1 outside the histograms,
  which would list values the query does not match.

Before it forwards a defender's search, the gate puts the query inside a
filter on `@timestamp` from the round's start (before the round starts, the
allocation's opening or the end of its latest earlier round, whichever is
later; the traffic view starts at the same time); value suggestions get the same filter and are made
by the `terms_agg` method. A staff member's search in the space of a round
they defend gets the same filter; their search in any other space is not
rewritten.

Request batching is off in the slot spaces (`bfetch:disable`), so each
search arrives as its own request and is checked whole. nginx refuses a
Kibana path with `%`, a backslash or a dot segment before Kibana decodes it,
any case of the default space or of a space inside a space, and the gate's
own path from outside. Limits:

- Staff are held to the same list of calls but may name any index, so a
  staff Discover reads every slot's logs.
- The slot number is reused: what earlier rounds on slot N left stays in
  `logs-N-*` to the index's retention. A defender's searches and value
  suggestions are held to their round's start, so it does not reach them;
  staff see it in every space but that of a round they defend.
- Kibana's page shell and bundles carry no data and stay open to any
  signed-in user in any space.

**Abuse limits.** nginx answers 429 past 5 sign-in POSTs a minute per address
(burst 40, so a club meeting behind one address signs in together; password
changes, `/api/auth/password/`, count against the same limit), 10 sign-up POSTs
a minute per address (burst 40), 20 `/api/` requests a second per session cookie
or bearer token (burst 40) and 100 per address (burst 200). One session cookie
holds at most 10 open connections to the terminals and the event streams
together, and 40 to the site pane. The sign-in and sign-up limits key an IPv6
caller by its /64.
Django blocks the client, never the account (`users/blocks.py`), and counts
an IPv4 caller by its address and an IPv6 caller by its /64: 3 wrong
passwords against a staff account within an hour block that address from
signing in for an hour; 10 against any other name block it for 15 minutes.
A wrong current password on the password change counts as a failed sign-in.
A success clears only the failures recorded against the account that signed
in. A blocked client is refused even with the right password; staff list and
lift blocks (`staff_blocks`, `staff_block_delete`), and lifting a block also
clears that address's failure counts. Failures against one
username are also counted from every address: once 5 within an hour have
failed against a staff account, or 10 against any other name, that username
signs in only with a Turnstile token (action `signin`); without one the
answer is `400 turnstile_required`, and the sign-in page then shows the
widget and sends the sign-in again with its token. A right password with a
passed token signs in and clears the count. The platform host is never
asked, and without Turnstile keys there is no such check. Django also takes
40 sign-ups an hour from one address (one /64 for IPv6), counting only the
ones it answers as accepted (a taken email is answered as accepted and
creates nothing), and stops taking them while 50 wait for approval. Their limits:

- Rotating addresses across a delegated /48 or /56 gives a fresh /64 count
  each time; what holds such a script is the Turnstile check on the guessed
  username, each guess past the threshold costing one solved challenge.
- The username check does not lock the account: the real user passes it with
  the widget and the right password.
- A taken email still shows through sign-in: after a sign-up, signing in
  with its username and password answers `account_pending` when the account
  was made and `wrong_credentials` when the email was taken. This is
  accepted: each probe costs the sign-up's Turnstile solve, and it shows
  only that an email is taken.
- A blocked address is every client behind that address: a classroom behind
  one NAT is blocked together after three failures against `admin`.
- An admin whose own address is blocked signs in from another address or
  from the platform VM, which is never blocked.
- The failure and sign-up counts are rows in the database (`SignInCount`),
  as the blocks are, so a restart keeps them and sign-ins under made-up
  usernames cannot push them out. Each count lasts an hour from its first
  failure or sign-up and is not extended by later ones; an expired row is
  deleted the next time anything is counted. A count outlives a 15-minute
  block: while its hour runs, the next failure from that address blocks it
  again. Every guessed username adds a row; the nginx sign-in limit holds
  how fast they are added, and each expires after its hour.
- The per-cookie keys trust a cookie the client chooses; a client that sends a
  new cookie each time is held by the per-address limits only.
- Requests from the platform host itself (loopback, the Docker gateway
  `172.31.0.1`, the IP literals in `DJANGO_ALLOWED_HOSTS`) are not limited by
  nginx, so `bin/acceptance` on the VM is not throttled. `172.31.0.1` is the
  gateway of `mgmt`; the platform also joins `bots`, and with both at the
  same priority Docker 29.1.3 gave the default route and the published ports
  to `bots`, so host requests came from the `bots` gateway. The platform's
  `mgmt` attachment carries `gw_priority: 1` (`platform/tests/test_compose.py`). Through the floating IP
  the VM reaches itself with that address as the source; anything else that
  reached the platform from it would be spared too.
- Parallel allocation opens get different slots because the slot is chosen
  under an in-process lock (`training/round/allocation.py`). The lock holds
  because one waitress process serves the API; a second process would need
  a database lock. The same process holds every timer (`cr/clock.py`: round
  ends, the judge, allocation expiry, slot builds and deletes) and the
  notice listener, and there is no other process that writes rounds or
  slots (the `refill` service went on 2026-12-13); a second process would
  also need one owner for each timer.

**The range does not reach the API.** The platform reaches the slot stacks
only over `cr-mgmt`, where every range VM has one control port. The
platform's port there is in `cr-reach`, which admits udp 123 (NTP) from
members of `cr-mgmt`, and tcp 5140 (syslog) and tcp 5141 (the boxes' notices)
from members of `cr-senders`, the infra VM's control port, and nothing else; the stacks' LANs have no Neutron
router, so no range VM has another way to the platform. The API holds no per-request refusal of range
addresses; what keeps a range VM from it is the network above. nginx keeps
the session check's answer for `/kibana/` and `/site/` five seconds, keyed
on the session cookie and the client's address, so a cached yes is never
reused for another address. The terminal check (`terminal-auth`) is not
cached, and an open shell ends with its round: the end chain revokes the
grants and then kills that round's terminal tmux servers.

**The target's script does not run.** The target is not published. The XSS
cases make the target send script to any browser that loads its pages, and
the site pane serves the target under `/site/` on port 8000, the console's own
origin, so a script that ran there would run as the console. None runs:

- nginx sends every `/site/` answer with `Content-Security-Policy: sandbox
  allow-forms allow-same-origin; script-src 'none'; object-src 'none';
  base-uri 'none'`, and the console's iframe carries `sandbox="allow-forms
  allow-same-origin"`. Without `allow-scripts` the browser runs no inline
  script, no event handler attribute, no `javascript:` link and no external
  script; without `allow-top-navigation` a link cannot move the console away.
- A form the target plants still posts, but a write to `/api/` needs the CSRF
  token, which a page with no script cannot read; only `/site-proxy/` skips
  the check, and nginx refuses that path from outside.
- nginx drops the `Cookie` header before it hands a `/site/` request to the
  site proxy and never passes the target's `Set-Cookie` to the browser.
- The session cookie `cr_session` is HttpOnly.

**The learner map is a pane of the defence console (`front/src/panes/Map.tsx`).**

- It reads `GET /api/rounds/<id>/topology/` (`round_topology`) and nothing
  else, and draws with cytoscape.js bundled into `front/`. It sends nothing
  to a third party.
- To draw it, the platform reads the slot stack's networks and ports from
  Neutron (tagged `cr.slot=<n>`, `sandbox/openstack.py`), parses the wiring
  (`sandbox/wiring.py`) and names it for the learner, filtered by side
  (`sandbox/topology.py`). The map shows nothing outside that stack: no
  platform VM, collector or customers' program. No platform service holds
  the Docker socket.

**On OpenStack the platform answers NTP (time) requests from the range VMs.**

- Each range VM's user data points systemd-timesyncd at the platform's
  `cr-mgmt` address. chrony accepts that subnet (`allow`) and has no
  `cmdallow`, so its command port stays on loopback.
- `cr-reach` admits udp 123 from members of `cr-mgmt` (every range VM's
  control port), and tcp 5140 and 5141 only from `cr-senders` (the infra VM's).
  A notice names a slot and a kind and nothing the platform trusts: the
  platform reads the state it names itself, so a forged notice from a box a
  learner holds costs one read.

**Each allocation's range is one Heat stack of four VMs.** `sandbox/openstack.py`
renders it (`sandbox/stack_plan.py`) from the common `deploy/range/topology.yaml`:
kali, waf, infra and target, on four Neutron networks of the stack's own
(`internet`, `dmz`, `web`, `mgmt`). The attack seat holds
a root shell on kali (`kali` with passwordless sudo, through the web
terminal). The defence seat holds
the `analyst` account on the WAF and on the infra VM, not root. No learner
has a shell on the target. Isolation is Neutron's, enforced outside the
guest, so root on kali cannot change it:

- No stack network has a Neutron router or a floating IP; the stack's only
  way between its LANs is the infra VM.
- Every port has port security on, so it sends only from the MAC and the
  fixed IP Neutron gave it, except:
  - Kali's `internet` port carries the allowed address pair `0.0.0.0/0`, so
    it can send from the origin addresses `slot-boot` adds; port security
    still binds its MAC.
  - The infra's `dmz` port carries the same pair, so the dmz LAN shares the
    internet's group and the pool stays within the project's group quota. The
    edge forwards nothing from `wan` since 2026-12-11: its nginx ends every
    site request and sends to the WAF from 10.30.0.1. `analyst` on the infra
    cannot change the edge, its nginx or its certificate key.
- Each LAN's ports are in a security group that admits the LAN's own CIDRs,
  or `0.0.0.0/0` where a port on it carries an address pair (`internet`,
  `dmz`). The stack's `mgmt` admits only tcp 514, the WAF's logs to the log
  server. Every stack shares these groups (`cr-lan-<digest>`, one per rule
  set, three in all); their rules name CIDRs, not groups, and each stack's
  LANs are networks of its own, so sharing a group opens nothing between
  stacks.
- Every control port is in `cr-mgmt`, which admits only `cr-reach`, the
  platform. Kali reaches no other stack's VM and no service on `cr-mgmt`.
- Kali alone of a range reaches the Internet, through the fabric's router `cr-outside` (the user, 2026-12-01 and 2026-12-27). The
  group `cr-outside` on its control port sends to no private or link-local address, so root on kali cannot reach the club's
  networks, the cloud's API or another range that way. An attack on an outside address would leave from the external network's
  address: the Agents' prompt keeps them inside the range, and a learner is a known club member whose commands are recorded.
- `cr-mgmt` and `cr-senders` send only to `cr-reach` and to DHCP (udp 67);
  the fabric deletes the allow-all egress Neutron gives a new group, on
  groups already standing too (`sandbox/fabric.py`, `CONFINED_GROUPS`). DHCP
  on `cr-mgmt` hands out a route to 169.254.169.254 through the OVN metadata
  port, and that egress rule drops it, so no range VM reaches the metadata
  service. The VMs boot from a config drive and do not need it.
- The edge on the infra VM (nftables, `deploy/roles/infra/edge.nft`) forwards
  nothing from `wan`; it admits tcp 80 and 443 to 121.134.88.42 only from the
  round's `pool` addresses, where its nginx ends TLS and passes the request to
  the WAF, so kali reaches the targets only through the WAF. A spent origin is dropped there, in the `spent` set only
  `sandbox/edge.py` writes, which root on kali cannot touch.
- The WAF sends to the log server from its own address only (port security),
  and the log server relays a sender's lines only under the tags the WAF's
  logs carry (`modsecurity` and `nginx`), so the WAF cannot pass a line off as
  Suricata's.
- The target boots the wargame's own image; w1's runs its
  service under Docker with the database on an internal Docker network inside
  the VM, and w2's runs nginx, PHP-FPM and MariaDB on the VM itself
  (`docs/WARGAME-GUIDE.md`).
- The platform's reads of the boxes run on the VMs over ssh: on the target it
  runs only the judge files `/opt/range/reset` and `/opt/range/check`, as root,
  and only when root owns the file and no one else may write it
  (`scoring/loot.py`, `scoring/effect.py`).
- A closed allocation's stack is deleted (`sandbox/slot_builds.py`, carried on
  by the slot's timer in the platform process) and the next allocation gets a
  newly built one, so nothing a learner wrote on kali or the WAF reaches it.
- The platform holds the ssh key of the management user on every range VM
  (passwordless sudo): whoever takes the platform container is root on every
  range VM.

What is tested:

- `platform/tests/seams/test_openstack_template.py` fails `bin/verify` when
  the rendered stack breaks a rule above: a router or a floating IP in a
  stack, port security off on any port, kali on a
  network other than `internet` and `cr-mgmt`, the WAF or the target with a
  way out but through the router, anything but the WAF and the target on the
  web LAN, the stack's `mgmt` admitting more than the WAF's
  logs, a control port off `cr-mgmt`, a range VM other than the infra in
  `cr-senders` or one other than kali in `cr-outside`. `platform/tests/seams/test_openstack_networks.py` checks that
  the fabric confines the egress of `cr-mgmt`, `cr-senders` and `cr-outside`.
- `test/test_range_isolation.py` checks a live stack from kali, the WAF and the
  target's app container: none reaches the platform or the metadata service, and kali alone reaches the Internet;
  kali reaches its range's site `w<n>.<site domain>` (the router's public address) and neither the target
  behind it nor the WAF's private address (a SYN scan, which runs as root,
  reads it filtered); ping and traceroute to 121.134.88.42 answer; kali finds
  no open service port on the control network of its own or any other slot;
  a frame from a MAC Neutron did not give kali's port does not reach the
  router. Its last test writes a file on the WAF, closes the allocation and
  checks that the file can no longer be read on that slot.

**Accounts are staff or learner.** Staff (`admin` and any account made staff
in Django) manage accounts, change the range and operate every allocation; a
learner reaches only the allocations they opened and the rounds they hold a
seat in. Nothing stops two browser windows of one account from driving the
same seat.

**A closed allocation's rounds last an hour; their records last 90 days.**

- The platform deletes an allocation closed more than
  `CR_RETAIN_CLOSED_MINUTES` ago (default 60), with its rounds and their
  events (`training/round/retention.py`). A timer armed when the allocation
  closes does this once that time has passed (`prune_due`), and `manage.py
  prune` does it by hand.
- Before it deletes them, each round that started is kept as a record
  (`training/round/records.py`) for 90 days (`RETAIN_RECORDS_DAYS`):
  with its score and players, readable through `records_list` and
  `record_read`.
- The alerts stay in Elasticsearch until the `logs-retention` policy deletes
  their index, 30 days after it rolled over.

**The attacker's actions are only partly recorded.**

- Only the platform's own sends carry a marker in `X-Request-ID`: an API
  request, a site-pane request, and the cases and tool runs it can mark. A
  request typed in kali's terminal carries none.
- The learner account's process starts on kali are recorded by auditd and
  shipped at once through the slot's log-server to Elasticsearch, where the
  platform reads them into the round's events (`telemetry/command_log.py`,
  parsed in `sandbox/attacker.py`); a learner with sudo can stop the
  recording, and the gap is kept in the round's events as `commands.stopped`.
- A request in the edge's record (every request the edge passed or answered
  itself, `logs-edge-<slot>`) from one of the round's attacker origins that no
  marker names is reported as a free action, never scored as a case. The
  platform reads no WAF access or error log; those reach the defender's Kibana.
- Traffic that does not cross the edge into the dmz, such as an `nmap` scan
  of the router's address, never reaches Suricata on the router's `dmz` NIC.
