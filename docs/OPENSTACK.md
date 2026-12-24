# OpenStack

This file says what this project needs from an OpenStack cloud and how to set
one up from nothing. It covers the cloud (Kolla-Ansible 2025.1 or later), the project,
the one base image, `cloud.yaml`, the platform VM, the range and the checks. It
is written for an operator who rebuilds the cloud side or onboards a new cloud.
`README.md` has the install commands and the everyday operations. This file
has the detail behind them. §9 builds the whole cloud in one VM so you can check that it
works.

Words used in this file:

- **Range**: what the platform builds for training: one Heat stack per
  allocation on OpenStack, built when a learner presses a wargame (§6.1).
- **Allocation**: one ready range stack given to an operator (`POST /api/allocations/`)
  for one or more rounds, or to the probe recorder; see the
  glossary in `docs/ARCHITECTURE.md`.
- **Range stack**: the Heat stack `cr-slot-<n>` one allocation uses: four VMs,
  `kali`, `waf`, `infra` and `target`, on four Neutron networks of the stack's
  own (`internet`, `dmz`, `web`, `mgmt`), with no router.
  An allocation is given a ready stack of its wargame, or a stack built for it
  when none stands; when it closes or expires, the stack is deleted (and built
  again only for a wargame still short of its ready count). The number `<n>` (N) is the stack
  number; see the glossary in `docs/ARCHITECTURE.md`. The code calls it the
  slot (`Allocation.slot`, `/api/staff/range/pool/`).
- **Pool**: the stacks kept ready ahead of a press, so many per wargame
  (`ready_ranges` on the wargame's row, set on the staff area's first screen,
  `/staff`, 1 by default, 0 allowed). Taking one starts its refill at once, off the learner's path.
- **Role image**: a Glance image a range VM boots from, baked once from
  `deploy/roles/<role>/` (`cr-<role>-bake1` by default).
- **Range VM**: one of a range stack's four VMs.
- **Infra**: the range VM no learner gets a shell on as root: the edge router
  between `internet` and `dmz` (nftables), the edge's nginx that ends the sites'
  TLS and passes plain HTTP to the WAF, the IDS (Suricata on the router's `dmz`
  NIC, reading that plain leg) and the log server.
- **Fabric**: the management network `cr-mgmt`, the security groups and the
  keypair the platform creates before the stacks (`POST /api/staff/range/fabric/`).
  Every range VM has one control port on `cr-mgmt`.
- **Store**: the platform's PostgreSQL database (compose service `postgres`,
  container `cr-postgres`, volume `cr_storedata`). Until 2026-11-25 it was a
  SQLite file, `db.sqlite3` in the `cr_platformdata` volume.
- **Substrate**: what the platform builds the range on (`cr.config.SUBSTRATE`);
  `sandbox.openstack.connect`, which only tests replace.

Facts marked **(this cloud)** come from the cloud the product has run on since
2026-10-20: Kolla-Ansible on three nodes, `controller` (10.0.0.11), `com01`
(10.0.0.31) and `stg01` (10.0.0.41). We read them from that cloud on 2026-10-20.
The operator reaches 10.0.0.0/24 and the provider network through a VPN. From
2026-10-11 to 2026-10-20 the product ran on an earlier cloud (an all-in-one host
`master`, ML2/OVS). Where this file quotes a measurement from that time, it says
"the previous cloud". Everything else comes from this repo's code or from the
sources listed at the end.

Runs and measurements dated before 2026-11-19 ran the tree before the side
split (`platform/api/`); the routes and modules they quote
(`/api/sessions/`, `/api/range/slot/`, `ready/`, `configure/`,
`api/reset.py`, `range/sandbox.py`) are that tree's and are kept as the
record. The procedures name the side split's routes, the staff range API
under `/api/staff/range/` (`GET /`, `fabric/`, `leftovers/`, `pool/`), which
`bin/cloud` calls.

## Target: one-click build

The end state is one command that builds the whole environment. Nothing is
compiled or installed by hand on the cloud's hosts. The cloud holds the stock
Ubuntu 24.04 cloud image, which `bin/cloud init` uploads, a Kali base image,
the three role images baked from `deploy/roles/` (§3.6), and each wargame's own
target image (`docs/WARGAME-GUIDE.md`).

On the controller node, after `kolla-ansible post-deploy`:

```bash
git clone https://github.com/Nekonic/fsl-project-mvp.git && cd fsl-project-mvp
uv run bin/cloud init
uv run bin/cloud up
```

The repo is a uv project: `pyproject.toml` at the root declares the
platform's dependencies, the groups `dev` (pytest, pytest-django), `cloud` (openstacksdk,
python-openstackclient, python-heatclient, what `bin/cloud` needs), and
`uv.lock` pins them all. "When `uv run` is
used, the project is locked and synced before invoking the requested command"
[U3], so `uv run bin/cloud` makes or updates `.venv` at the repo root first
and no separate `uv sync` is needed; `[tool.uv] default-groups` is `dev` and
`cloud`. Everything else installs from the same lock with
`uv sync --frozen` ("use the lockfile without checking if it is up-to-date"
[U3]): `bin/verify`, the platform VM's `cr-venv` (§5.1) and the sideload
hand-over, and the platform image, which syncs into the image's
system Python (`UV_PROJECT_ENVIRONMENT=/usr/local`, `--inexact` so the
image's own pip stays) from the lock bind-mounted into the build. That image
therefore builds from the repo root (`.github/workflows/images.yml`,
`compose.yaml`), and its matrix entry lists `sources`, the paths a sideload
compares (`platform`, `front`, `strings`, `openapi`, `pyproject.toml`, `uv.lock` and the two example `wargame.json` files).

`bin/cloud init` runs with admin credentials and prepares what a member user
cannot (§3): the project and its user, the clouds.yaml entry that holds the
user's password, flavor access, the base image and `cloud.yaml` (§4).

1. `bin/cloud up` reads `deploy/openstack/cloud.yaml` (§4). It has Heat create
   the platform VM (`deploy/openstack/platform.yaml`). On first boot the VM pulls
   the control-plane images from GHCR. It does not build them. The range VMs
   boot from the role images in Glance (§3.6).
2. The script gives the VM the password and the range ssh key over ssh.
3. The script then drives the platform's staff range API in this order:
   `POST fabric/`; `DELETE leftovers/`, which removes what the ranges before
   this one left (§5.5); `POST pool/`, which owes a refill to each wargame
   short of its ready count (create the stack, wait for its nodes,
   seed its sensor with the baseline rules) and builds again or deletes a free
   stale or failed one. When a count is above 0 it then waits until
   `GET /api/staff/range/` shows every slot's refill `idle`, and stops on one
   that `failed`; with every count at 0 it waits for nothing.

| Piece | Status | Where |
|---|---|---|
| Kolla-Ansible cloud with Heat, Glance, Nova, Neutron (ML2/OVN) | done (this cloud) | §2 |
| Project `fsl-range`, member user, clouds.yaml entry, quota check, flavor choice | `bin/cloud init` as admin (2026-11-15); flavors and quotas are never created or raised by it | §3 |
| Base image, stock Ubuntu 24.04, upload with checksum check | `bin/cloud init` when missing; done (this cloud, 2026-10-20) | §3.6 |
| Role images `cr-<role>-bake1` | baked by hand from `deploy/roles/<role>/install.sh`; active in Glance (this cloud, 2026-11-18). Rebaked from `restructure` on 2026-11-23 as `cr-infra-bake2`, `cr-waf-bake3` and `cr-target-bake2`, the range on `cr-kali-bake2` (the kali snapshot failed, §3.6); the §3.7-§3.10 checks passed on that range; `cr-kali-bake3` from `restructure` on 2026-11-24; `cr-kali-bake4` from `bot-rounds` on 2026-11-25 (the learner tunnel); `cr-waf-bake4` and `cr-target-bake3` from `integrate` on 2026-11-25 (each slot's own wargame is the WAF's default server; corp's links follow the address typed); `cr-waf-bake5` from `waf-920350` on 2026-11-25 (CRS 920350 removed), which the range ran from `waf5`; `cr-kali-bake5`, `cr-waf-bake6` and `cr-infra-bake3` from `sweep-fix` on 2026-11-28; `cr-waf-bake7` from `gate2-fix5` on 2026-11-29 (CRS's 403 goes on to the defence's `deny`); `cr-target-bake4` from `dev` on 2026-11-30 (board post 16); `cr-waf-bake8`, `cr-infra-bake4` and `cr-kali-bake6` from `fix-all-range` on 2026-11-30; `cr-infra-bake5` from `fix-live` on 2026-11-30 (a bot's own `Host` and `Accept`); `cr-kali-bake7` from `range-2` on 2026-11-30 (auditd command record shipped off the box; `install.sh` 39 min, snapshot 13 min, 14,502,133,760 bytes; `cr-kali-bake5` deleted for room). `cr-infra-bake6` from `dev` on 2026-12-01 UTC+9 (the router's 514/tcp from Kali and the relay of its records), which the range runs since; `cr-kali-bake8` from `cmd-record-2` on 2026-12-01 UTC+9 (prompt marks for the command record, root's shell bash; `cr-kali-bake6` deleted for room); `cr-kali-bake9` from `dev` on 2026-12-01 UTC+9 (the command record follows forks); `cr-target-bake5` from `fix-batch-3` on 2026-12-01 UTC+9; `cr-kali-bake10`, `cr-waf-bake9` and `cr-infra-bake7` from `dev` on 2026-12-06 UTC+9 (rules change only in the terminal, rsyslog no longer folds repeats); `cr-infra-bake8` from `dev` on 2026-12-06 UTC+9 (the analyst owns its home), which the range ran with `cr-kali-bake10`, `cr-waf-bake9` and `cr-target-bake5`; `cr-waf-bake10` from `dev` on 2026-12-06 UTC+9 (the analyst's writable rule folder, the reload's check by directive and by `SecRuleEngine`), which the range ran with `cr-infra-bake8`; `cr-waf-bake11` and `cr-infra-bake9` from `dev` on 2026-12-06 UTC+9 (the reload wrappers no longer wait for or print the platform's word on normal requests), which the range runs since with the bakes after it; `cr-kali-bake11`, `cr-waf-bake12` and `cr-target-bake6` from `dev` on 2026-12-07 UTC+9 (one site per range, wargames w1 and w2); `cr-waf-bake13` from `dev` on 2026-12-07 UTC+9 (the audit record without the response body); `cr-waf-bake14` from `dev` on 2026-12-08 UTC+9 (the reload wrapper reads nginx directives as nginx does; `install.sh` 13 min 49 s, snapshot 2.5 min, 4,091,805,696 bytes), which the range ran with `cr-infra-bake9`; `cr-waf-bake15` from `dev` on 2026-12-09 UTC+9 (HTTPS upstream for a site on 443 or 8443); `cr-infra-bake10` from `r184-p6` on 2026-12-10 UTC+9 (the customers' program replays the round's benign requests, §3.11; `install.sh` 2 min 23 s, snapshot 1.5 min, 3,078,488,064 bytes), which the range runs since; `cr-kali-bake12` from `dev` on 2026-12-11 UTC+9 (no web proxy: the mitmproxy service, the empty label file and the login shells' `http_proxy` dropped; `install.sh` 34.5 min, snapshot 9.5 min, 12,996,575,232 bytes; `cr-kali-bake9` deleted for room), which the range ran until 2026-12-14; `cr-kali-bake13`, `cr-waf-bake18` and `cr-infra-bake13` from `dev` on 2026-12-14 UTC+9 (the boxes' notices of user-orders #210 and the edge record: kali `install.sh` 35 min 50 s, snapshot 8 min 53 s, 12,981,698,560 bytes; WAF 21 min 50 s, 2 min 45 s, 4,786,159,616 bytes; infra 3 min 21 s, 1 min 30 s, 3,081,633,792 bytes; no image deleted); `cr-kali-bake14`, `cr-waf-bake19` and `cr-infra-bake14` from `dev` on 2026-12-16 UTC+9 (every forwarding action queues and retries, user-orders #216); `cr-infra-bake15` from `dev` on 2026-12-16 UTC+9 (one queue for every line the infra sends the collector, user-orders #217; `install.sh` 2 min 40 s, snapshot 1 min 43 s, 3,058,106,368 bytes), which the range ran with `cr-kali-bake14` and `cr-waf-bake19`; `cr-kali-bake15`, `cr-waf-bake20` and `cr-infra-bake16` from `dev` on 2026-12-20 UTC+9 (first-boot updates done and idle units masked at the bake, user-orders #226), which the range ran until 16:40 UTC+9; `cr-waf-bake21` and `cr-infra-bake17` (the range's since 16:40 UTC+9) and `cr-kali-bake16` (since 17:11 UTC+9) from `r226-kali` on 2026-12-20 UTC+9 (a trimmed cloud-init and a quiet kernel line on all three, the WAF and infra booting without the initramfs, user-orders #226; kali's command record read from auditd's own log, user-orders #241), which the range ran, kali until 2026-12-21 16:51 UTC+9 and the WAF and infra since; `cr-kali-bake17` and `cr-kali-bake18` from `loop4-c7` on 2026-12-21 UTC+9 (dhcpcd's `nodelay` and `noarp`, the second with the leases removed at the seal; both deleted the same day); `cr-kali-bake19` from `loop4-c7` on 2026-12-21 UTC+9 (also `reboot 0`, user-orders #226), which the range runs since 16:51 UTC+9 | §3.6 |
| `cloud.yaml`: every cloud-specific value, validated | written by `bin/cloud init` (2026-11-15) | §4 |
| Platform and wargame images on GHCR (`.github/workflows/images.yml`) | done (public, pulled 2026-10-11) | §5 |
| Heat stack pulls images instead of `--build` | done (2026-10-11) | §5 |
| `bin/platform-rebuild`: replace the VM without losing data (store, range key, jump host key and slot host keys carried over), driven by `cloud.yaml` | done (2026-10-15, `bin/cloud up --replace --sideload` twice, 28 and 55 min with a 6 GB store) | §5 |
| `bin/cloud up`, `bin/cloud down` | done (2026-10-11); since 2026-10-20 `up` after `down` restores the newest backup that holds rows (run live 2026-10-20, and on the OpenStack range 2026-12-01: `down` 2 min 39 s, `up` 21 min 46 s, §5.2) | §5 |
| Fabric via `POST /api/staff/range/fabric/` | done; `DELETE` and `POST` of the side split's route ran in the `down` and `up` of 2026-12-01 (§5.2) | §6 |
| Range stacks `cr-slot-<n>`, a pool per wargame, replaced at close | live since 2026-11-18 on the old tree (`POST /api/range/slot/`): the first pool fill created the four stacks (§6.1), and two full `bin/verify` runs ran on them. The side split's `POST /api/staff/range/pool/` and the `refill` service's refill built all four from nothing in the `up` of 2026-12-01 (§5.2) | §6 |
| Acceptance on the OpenStack substrate | runs on the Heat range; each full run and its failures are in "Past deploys" in `docs/STATE.md` | §7 |

Steps below are tagged **[one-click]** where `bin/cloud up` does them for you,
**[init]** where `bin/cloud init` does them with admin credentials, and
**[admin, once]** where an admin does them by hand.

## 1. What this project needs from OpenStack

The platform builds the range as one Heat stack per allocation, `cr-slot-<n>`,
each four Nova servers on Neutron networks of the stack's own (§6). It creates them
as a member user. The range's design was
`docs/superpowers/specs/2026-11-18-heat-range-design.md` (archived; git keeps
it under that path); the side split keeps it and adds the edge sets, the WAF access log, the
scratch CRS instance and `analyst` (§3.7,
`docs/specs/2026-11-19-side-split-design.md`; the current layout is
`docs/ARCHITECTURE.md`).

The platform VM runs only the control plane as containers: platform, the
store (postgres), Elasticsearch, Kibana, the collector and bots. `docker compose` pulls their
prebuilt images from GHCR. Every acceptance test runs and passes on OpenStack
(`docs/DECISIONS.md` 2026-10-11, which replaced the 2026-10-08 spec's
"OpenStack work, not MVP"); the one skip is by design (§7).

The cloud therefore holds the platform VM `cr-platform` and four VMs per
range stack standing. None stand while nobody plays only once every
wargame's ready count on the staff screen `/staff` is 0: lowering a count deletes the free
ready stacks above it at once. New builds stop at
`compute.max_ranges` stacks; a stack already standing above that count, or above
the count Nova's limits give when `max_ranges` is 0 (§6.4), stays reachable
until it is deleted.

The platform calls these APIs (`platform/sandbox/openstack.py`, the only file
that knows them):

- Keystone v3, with password authentication in the configured domain.
- Heat: create, list (by tag) and delete the range stacks.
- Nova: servers, keypairs and `os-interface`.
- Neutron: networks with tags, subnets, ports and security groups.
- Glance v2: list and delete the project's own images that the VM range of
  before left (§5.5).

The operator also uses Heat for the platform VM. The project uses no Cinder,
Octavia or Designate.

## 2. What the cloud needs (Kolla-Ansible 2025.1 or later)

The product supports OpenStack deployed with Kolla-Ansible 2025.1 or later (the
user's ruling of 2026-10-24: later releases are much the same). **(this cloud)**
It runs the Kolla images tagged 2025.2 (seen on 2026-10-24:
`quay.io/openstack.kolla/cinder-backup:2025.2-ubuntu-noble` on `stg01`), so the
commands below use 2025.2. Any release from 2025.1 on is installed the same way:
change `2025.2` to that release in the `pip install` line, the constraints URL
and `openstack_release`. The previous cloud ran 2026.1, and the measurements
marked as coming from it are about 2026.1.

**(this cloud)** kolla-ansible (Nova reports microversion 2.100), Ubuntu images, ML2/OVN
with Geneve tenant networks, and `nova_compute_virt_type: "kvm"`. The nodes are:

- The controller node (10.0.0.11). The API address
  (`kolla_internal_vip_address`) is 10.0.0.10, and every public endpoint is
  `http://10.0.0.10:<port>`.
- `com01` (10.0.0.31) is the one compute node. Its root logical volume was
  extended so that Nova reports `local_gb` 546.
- `stg01` (10.0.0.41) is the storage node, with the Cinder LVM backend `lvm-1`.
  The product does not use Cinder. We mention the node because its cinder-volume
  was down from 2026-09-18 to 2026-10-20. Kolla's default volume group is
  `cinder-volumes`, which does not exist on `stg01`, so the rendered config named
  a missing group. The fix was `cinder_volume_group: "ubuntu-vg"` in
  `globals.yml`.

The sections below show the all-in-one steps, because §9 builds that. A
multi-node cloud such as this one uses the same `globals.yml` keys with its own
inventory.

**ML2/OVN and DNS.** With ML2/OVN, Neutron tells each VM's DHCP client which DNS
resolvers to use. If `[ovn] dns_servers` is empty, Neutron uses the resolvers of
the `neutron-server` host's own `/etc/resolv.conf`. Under systemd-resolved, that
is `127.0.0.53`, which means nothing to a VM (`get_dhcp_dns_servers` in
`neutron/common/ovn/utils.py`). A subnet created with the DNS server `0.0.0.0`
announces no resolver at all [N3]. The platform creates the `cr-mgmt` subnet
that way (`platform/sandbox/openstack.py`), because the management network needs
no resolver, and a range stack's own subnets have DHCP off. The product therefore does not depend on `[ovn] dns_servers`. A
cloud admin who wants the cloud's other VMs to resolve names sets
`[ovn] dns_servers` in `neutron.conf` (Kolla: an override file, §2.3's
mechanism). §8 has the symptom.

**MTU.** The tenant networks' MTU is 1442 on OVN (Geneve) and 1450 on VXLAN with
ML2/OVS. Neutron hands it to every VM, the platform VM sets Docker's MTU to its
network's (§5.1), and a wargame's target image sets Docker's to its builder's
(`docs/WARGAME-GUIDE.md` 2.2).

### 2.1 Install and deploy [admin, once]

These commands follow the 2025.2 quickstart [K1]:

```bash
sudo apt install -y git python3-dev libffi-dev gcc libssl-dev libdbus-glib-1-dev python3-venv
python3 -m venv /opt/kolla-venv && export PATH=/opt/kolla-venv/bin:$PATH
pip install -U pip
pip install git+https://opendev.org/openstack/kolla-ansible@stable/2025.2
pip install docker dbus-python
sudo mkdir -p /etc/kolla && sudo chown $USER:$USER /etc/kolla
cp -r /opt/kolla-venv/share/kolla-ansible/etc_examples/kolla/* /etc/kolla
cp /opt/kolla-venv/share/kolla-ansible/ansible/inventory/all-in-one .
kolla-ansible install-deps
kolla-genpwd
# edit /etc/kolla/globals.yml (below)
kolla-ansible bootstrap-servers -i ./all-in-one
kolla-ansible prechecks -i ./all-in-one --use-test-images
kolla-ansible deploy -i ./all-in-one
pip install python-openstackclient python-heatclient -c https://releases.openstack.org/constraints/upper/2025.2
kolla-ansible post-deploy -i ./all-in-one        # writes /etc/kolla/clouds.yaml
```

Three details in these lines each fixed a failure in the 2026-10-20 trial (§9):

- `pip install docker dbus-python` puts both modules in the Kolla venv.
  `bootstrap-servers` installs `python3-docker` for the system Python, but an
  all-in-one run uses the venv's Python, and `prechecks` stops at "Checking
  docker SDK version" without the module. `dbus-python` needs
  `libdbus-glib-1-dev`.
- `--use-test-images` is needed because the images come from the
  `quay.io/openstack.kolla` namespace, which `prechecks` calls test-only.
  `deploy` takes no such flag.
- `post-deploy` needs `-i ./all-in-one`. Without it, it looks for
  `/etc/kolla/ansible/inventory/all-in-one` and stops.

The kolla venv has no Heat client. `bin/cloud` does not need it: `uv run`
installs its own clients (Target, above). `post-deploy` also writes
`/etc/kolla/clouds.yaml`, whose `kolla-admin` entry `bin/cloud init` signs in
with [K10].

### 2.2 globals.yml

```yaml
kolla_base_distro: "ubuntu"                   # the example file defaults to rocky; match the host [K1]
openstack_release: "2025.2"
network_interface: "<NIC with the management IP>"
neutron_external_interface: "<NIC up with no IP: floating IPs and the external network>"
kolla_internal_vip_address: "10.0.0.10"       # this cloud's API address: an unused address on network_interface's network [K1]
nova_compute_virt_type: "kvm"                 # the default [K7]; recommended. Without VT-x or AMD-V, "qemu" runs everything, only slower
neutron_plugin_agent: "openvswitch"           # the default [K2]; this cloud runs ML2/OVN, and the product runs on either
enable_heat: "yes"        # default follows enable_openstack_core [K2]; keep it on
enable_horizon: "yes"     # optional; the platform does not use it
#enable_cinder: false     # default [K2]; the project works without volumes
#cinder_volume_group: "ubuntu-vg"   # only if Cinder is on and the host's volume group is not Kolla's default, cinder-volumes (this cloud)
```

Heat, Glance, Nova, Neutron, Keystone and Placement are all part of
`enable_openstack_core`, which is true by default [K2]. Nothing else is
required.

KVM is recommended, not required (the user's ruling of 2026-11-15). Kolla's
default `nova_compute_virt_type` is `kvm` [K7], which needs VT-x or AMD-V on the
compute hosts. A host without them can set `nova_compute_virt_type: "qemu"`:
Nova then runs the platform VM and the range VMs under plain QEMU emulation.
Everything still runs, only slower. The hosts are Ubuntu 24.04 on x86_64, because every image the project
runs is amd64.

On an all-in-one cloud without HAProxy and keepalived, set `enable_haproxy:
"no"`. Set `kolla_internal_vip_address` to the IP of `network_interface` itself
[K2]. The API endpoints are then that address. Keystone is on port 5000. This is
the `auth_url` of the project user's clouds.yaml entry (`http://ADDRESS:5000`,
§4).

Set `enable_proxysql: "no"` beside it. ProxySQL is enabled with MariaDB, not
with HAProxy, and it binds port 3306 on the VIP. Here the VIP is the host's own
address, so MariaDB then cannot bind its port and `deploy` fails with "Address
already in use".

### 2.3 Tap-as-a-Service (optional; dropped from the design)

We enabled TaaS on the previous cloud (ML2/OVS) on 2026-09-30 for a sensor owned
by the organiser. We then dropped that sensor; this file's
git history and `docs/STATE.md`'s hold the record. Nothing uses TaaS, and a new cloud does not need
it. The steps below are the ones we ran on the previous cloud, and they assume
the Open vSwitch agent. To enable it on 2026.1, the release of the previous cloud:

```yaml
enable_neutron_taas: "yes"     # defined in ansible/group_vars/all/neutron.yml, default false [K3]
```

```bash
cp /etc/kolla/globals.yml /etc/kolla/globals.yml.before-taas
kolla-ansible reconfigure -i /root/all-in-one -t neutron
```

**The 2026.1 bug.** Measured on the previous cloud. We did not run TaaS on 2025.x. The
same code is in `stable/2025.2` (read, not run): the task copies
`neutron_taas.conf` only for `neutron-server` and `neutron-openvswitch-agent`,
and `neutron.conf.j2` lists the service plugins for every Neutron service. So
the bug probably applies there too; this is not checked on 2025.x.


- kolla-ansible adds `taas` to `service_plugins` for all three Neutron API
  services.
- Its config task writes `neutron_taas.conf` only for the services in
  `services_need_neutron_taas_conf`, which are `neutron-server` and
  `neutron-openvswitch-agent` [K4].
- `neutron_rpc_server` and `neutron_periodic_worker` then exit with `No
  providers specified for 'TAAS'`, and every agent reads dead.

The fix uses kolla's per-service override. The same task merges the file
`{{ node_custom_config }}/neutron/{{ item.key }}.conf` [K4][K5]:

```bash
c=/etc/kolla/neutron-server/neutron_taas.conf
mkdir -p /etc/kolla/config/neutron
cp $c /etc/kolla/config/neutron/neutron-rpc-server.conf
cp $c /etc/kolla/config/neutron/neutron-periodic-worker.conf
kolla-ansible reconfigure -i /root/all-in-one -t neutron
openstack network agent list          # every agent Alive :-)
docker ps --filter name=neutron       # rpc_server and periodic_worker Up
```

A later reconfigure kept the override files on the previous cloud. We checked as
a member: a tap service plus a `BOTH` tap flow goes ACTIVE and `br-tap` exists. We
did not check whether upstream fixed this after 2026.1.

### 2.4 Nova: resize is off

`allow_resize_to_same_host` is `False` by default [N1]. An all-in-one cloud has
no other host, so a resize cannot be scheduled. This cloud has one compute node
(`com01`) and does not change the setting. To change a server's flavor you must
**replace** the server.

Heat's `OS::Nova::Server` applies a flavor change as a resize unless
`flavor_update_policy: REPLACE` is set [H1]. Replace the stack (delete and
create, as `bin/platform-rebuild` does). Do not update the flavor.

To allow resize instead, set `[DEFAULT] allow_resize_to_same_host = True` in
`/etc/kolla/config/nova.conf`. Then run `kolla-ansible reconfigure -t nova`
[K5][N1].

### 2.5 External network and floating IPs [admin, once]

The platform VM is reached on a floating IP. The platform VM and the role
image builders download their packages and images through a router on an
external network. A fresh
Kolla-Ansible cloud has none.

Kolla maps `neutron_external_interface` to the physical network `physnet1` on
`br-ex` [K8]. Run these as admin, in a shell that has loaded
`/etc/kolla/admin-openrc.sh`, which `kolla-ansible post-deploy` writes (§3). Use
the subnet, gateway and pool of the
network that interface is wired to:

```bash
openstack network create --external --provider-network-type flat --provider-physical-network physnet1 provider
openstack subnet create --network provider --no-dhcp --subnet-range 10.10.10.0/24 \
  --gateway 10.10.10.1 --allocation-pool start=10.10.10.20,end=10.10.10.99 provider-subnet
```

**(this cloud)** The `provider` network is flat. Its subnet is 192.168.2.0/24
with gateway 192.168.2.1 and the pool 192.168.2.200 to 192.168.2.250.

`provider` is `network.external` in `cloud.yaml`. The gateway must be a real
router that reaches the Internet. The pool must hold only addresses that nothing
else on that network uses. Each floating IP and the gateway address of each
tenant router come from the pool.

### 2.6 Internet egress

The router gives the project's networks source NAT to the Internet. DNS is
`network.dns`. The hosts below must be reachable through it. If you filter with
an allowlist, also allow the hosts the registries redirect to.

The platform VM's first boot and the Ubuntu role bakes install from the
Kakao mirror (`http://mirror.kakao.com/ubuntu/`, every pocket, `noble-security`
included) instead of the archive. They try `apt-get update` and their install
up to ten times, 15 s apart, and the install's exit decides each try: a failed
`apt-get update` is not retried by itself. On 2026-11-17 two of the
archive's servers (91.189.91.94 and .95, behind
`nova.clouds.archive.ubuntu.com`) answered 404 for `dists/noble/Release` for
more than half an hour while the others answered 200; `apt-get update` keeps
the address it resolved, so a single try failed the platform VM's boot three
times in a row, and a second `apt-get update` on the same VM succeeded. The
same day the Kakao mirror's `noble-security` `InRelease` was hours older than
its `main/dep11/Components-amd64.yml.xz` (46,388 bytes against 46,360 in the
`InRelease`, "Mirror sync in progress?"): `apt-get update` exited 100 on every
try although every `Packages` index downloaded, and the install those indexes
allow ran only once the install stopped waiting on the update's exit.

| Who | Reaches | For |
|---|---|---|
| platform VM (cloud-init, `cr-platform.service`, `cr-venv`, `cr-geoip.timer`) | mirror.kakao.com; github.com; ghcr.io; docker.elastic.co; geoip.elastic.co; pypi.org and files.pythonhosted.org | `apt` (Docker, git, nodejs, chrony); `git clone` of `platform.repository` and the uv release tarball; `cr-platform`; Elasticsearch, Kibana and Filebeat; `bin/fetch-geoip`; `uv sync` into `/opt/cr/.venv` |
| a builder baking a role image (`deploy/roles/<role>/install.sh`, §3.6) | mirror.kakao.com (Ubuntu roles), Kali's apt mirror (kali); github.com and nginx.org (waf); Docker Hub (infra) | the role's packages; ModSecurity, its connector, nginx's source and CRS; `jasonish/suricata` |
| a builder baking a site image from a Docker image name (`deploy/site/bake.sh`, §3.6) | the registry the name points at, Docker Hub when it names none | `docker pull` of the one image |
| the controller node, where `bin/cloud` runs | the cloud's API; the floating IP; github.com; ghcr.io; pypi.org and files.pythonhosted.org | `bin/cloud`; the `git fetch` that resolves `platform.ref`; the check that the images can be pulled; `uv run`'s sync |

A range stack has no way to the Internet: none of its LANs has a Neutron
router, and each range VM's control port on `cr-mgmt` (no gateway, DNS
`0.0.0.0`) is in the group `cr-mgmt`, whose egress reaches only the platform
and DHCP (§3.5). Everything a range VM runs is in its baked image; only the
bakes of role and site images need egress. `test/test_range_isolation.py` checks that no learner shell
reaches the Internet or the metadata address (§8).

## 3. Project, user, quotas, flavors, keys, groups, images

Everything runs on the controller node. `bin/cloud init` does §3.1, §3.2's
check, §3.3's choice, §3.4's key file and §3.6's upload. It signs in as admin
with the `kolla-admin` entry of `/etc/kolla/clouds.yaml`, which
`kolla-ansible post-deploy` writes [K10]; when the shell has `OS_AUTH_URL` set
(after `source /etc/kolla/admin-openrc.sh` [K1][K9]), it uses those `OS_*`
variables instead. It leaves what exists in place, so it can run again at any
time. The commands below are what it does, for a cloud where an admin does it
by hand. `bin/cloud up` and `bin/platform-rebuild` then sign in as the project
user from that user's clouds.yaml entry (§4).

### 3.1 Project and user [init]

```bash
openstack project create fsl-range
openstack user create --project fsl-range --password-prompt fsl-range
openstack role add --project fsl-range --user fsl-range member
```

`init` makes the project and the user when they are missing, gives the user
`member` on the project, and writes the user's credentials into
`~/.config/openstack/clouds.yaml` as the entry `cloud.yaml` names (`cloud:
fsl-range`), mode 0600, merged into the file without touching its other
entries. The password is random (`secrets.token_urlsafe`) and never printed or
logged. An entry that already signs in is kept. A user that exists while no
working entry holds its password stops `init`; `--reset-password` gives the user
a new one, which a standing platform VM learns only through
`bin/cloud up --replace`. The domains are the entry's `user_domain_name` and
`project_domain_name` when an entry exists, `Default` otherwise.

**(this cloud)** The project and the user sit in the domain `fsl` (id
`c72af53edecb4e31a5645fdd9a07f0f9`), so the commands above also take `--domain
fsl`, and the clouds.yaml entry sets `user_domain_name` and
`project_domain_name` to `fsl`. The project `fsl-range`
has the id `3c82e428f6cc4997949a89f5fdee68c7`. The user `fsl-range` is a member
of it. The platform signs in as this member user, never as admin.

### 3.2 Quotas [admin, once; init checks]

`init` reads the project's limits (`instances`, `cores`, `ram`,
`floating_ips`) and stops, naming each one short, unless they hold the
platform VM and the ranges: 1 + 4 × stacks instances, the platform flavor's vCPU
and RAM plus, per stack, the four role flavors' (`compute.flavors.<role>`), and
1 floating IP; stacks is `compute.max_ranges`, or 1 (`quota_shortfall` in `platform/sandbox/cloud_config.py`).
With `max_ranges` at 0 it prints how many ranges the limits hold
(`ranges_in_quota`); the platform reads its own count from Nova's limits at run
time (§6.4). It compares limits, not usage, and never raises a
quota. It does not read `security_groups`: the range takes the same number of
groups for any number of stacks (below). A shortfall names the remedy: an admin raises the quota, or
`compute.max_ranges` asks for fewer stacks.

- The platform VM is 2 vCPU, 8 GB RAM and 60 GB disk (`m1.large`).
- Each range stack is four VMs, `kali`, `waf`, `infra` and `target`, on their
  role flavors (`dba.small` unless `cloud.yaml` names another, §3.3).
- Each stack also has four networks, five subnets (the `internet` LAN holds
  two) and 12 ports of its own (§6). Its LAN ports use the three groups
  `cr-lan-<digest>` that every stack shares (§3.5).

Nova has no per-project disk quota. The flavor disk of every VM is space that
the compute node's instance storage must have, at a disk allocation ratio of
1.0 [N2].

**(this cloud)** These are the figures:

- The project quota is 32 cores, 81920 MB of RAM and 24 instances (raised by
  an admin on 2026-11-24, after a kali builder was refused with `Quota
  exceeded for instances: Requested 1, but already used 18 of 18`). It was
  24 / 57344 / 17 from 2026-11-13, and Nova's default, 20 / 51200 / 10,
  until 2026-10-24.
- Until 2026-12-09 the default pool `{w1: 3, w2: 1}` kept four stacks of
  four VMs standing; with the platform VM that was 17 instances
  (`docs/DECISIONS.md`, 2026-11-18), 18 with the development VM `cr-dev`. The
  default counts are now 0, but this cloud's stacks go only when its
  `cloud.yaml` counts are set to 0 and `bin/cloud up` runs; after that no stack
  stands until a learner presses, and 24 instances less the platform and
  `cr-dev` hold five ranges at once. The range stacks' `dba.small` VMs stand
  on com01 (2026-11-18); how much memory headroom five ranges leave, and whether
  `dba.small` is enough for the target's Docker and MySQL under load, are
  **[unverified]**.
- The fabric holds 1 network (`cr-mgmt`) with 1 subnet, and the groups
  `cr-reach`, `cr-mgmt`, `cr-egress` and `cr-senders`. The platform's stack
  also needs 1 network, 1 router and 1 floating IP.
- The quota is 10 security groups and 100 security group rules (`openstack
  quota show`, 2026-11-18). `default`, `cr-platform` and the fabric's four
  groups hold 6; the three `cr-lan-` groups make 9, for any pool size. With
  five groups per range stack, as before, every stack of the pool of four
  failed with `OverQuotaClient: Quota exceeded for resources:
  ['security_group']` (`docs/DECISIONS.md`, 2026-11-18).
- **(this cloud)** A VM outside the product with its own group takes the
  tenth: on 2026-11-23 `cr-dev`'s group made 10 of 10, so a second platform
  stack failed with `Quota exceeded for resources: ['security_group']` until
  the first stack's emptied group was deleted. The platform ran as stack
  `cr-platform2` until 2026-11-30, when it moved back to `cr-platform`. On
  2026-11-24 the user had the group quota raised to 30 (11 in use with the
  hand builders' `cr-bake`).

```bash
openstack quota show fsl-range
openstack quota set --cores 24 --ram 65536 --instances 17 fsl-range   # example
```

### 3.3 Flavors [admin, once; init chooses]

A member user cannot create flavors, and `init` never creates one: the user
ruled that flavors are not created for them. `init` lists every flavor as
admin, public and private. For the platform it picks the smallest that fits,
by RAM, then vCPU, then disk; a flavor `cloud.yaml` already names is kept when
it fits. For each range VM role it takes the flavor `compute.flavors.<role>`
names, `dba.small` when none, and stops, naming the flavors there are, when
the cloud has no flavor of that name. It prints each choice, makes a private
flavor visible to the project (`openstack flavor set --project`), and stops,
printing the `openstack flavor create` an admin would run, when no platform
flavor fits.

| Role | vCPU | RAM | Disk |
|---|---|---|---|
| `platform` | 2 or more | 8 GB or more | 40 GB or more |

`compute.flavors` in `cloud.yaml`:

| Key | Use | Notes |
|---|---|---|
| `platform` | platform VM | 8 GB RAM or more. With 4 GB, the OOM killer once killed Elasticsearch when sessions stacked up (DECISIONS 2026-10-10). Example `m1.large` (8 GB / 2 vCPU / 60 GB) |
| `kali`, `waf`, `infra`, `target` | each range VM of that role | optional; `dba.small` when left out, the WAF included (`docs/DECISIONS.md`, 2026-11-18). Every role image has `min_disk` 30 GB, which `dba.small`'s 30 GB holds; an image baked on a larger disk does not fit it (§3.6). The target boots the wargame's own image (`image` in its stored document), whose `min_disk` the target flavor must hold |

**(this cloud)** The cloud has `m1.large` (8 GB / 2 vCPU / 60 GB), `m1.medium`
(4 GB / 2 vCPU / 30 GB), `dba.small`, `dba.medium` (8 GB / 4 vCPU / 40 GB) and
`dba.range` (16 GB / 6 vCPU / 60 GB). `cloud.yaml` names `m1.large` for
`platform`; the range VM roles take `dba.small`. A range VM keeps its flavor
until its stack is replaced, and a new flavor name makes every stack stale (§6).
Check that every flavor `cloud.yaml` names exists on your cloud.

```bash
openstack flavor create --ram 8192 --vcpus 2 --disk 60 m1.large
```

A new cloud that has no fitting platform flavor makes this one, and a flavor
for the range VM roles if it has no `dba.small`; name it in `compute.flavors`.

**(this cloud)** With no round running, a `dba.small` target VM (1967 MB of
RAM) uses about 890 MB and leaves about 1080 MB (`free -m`, 2026-12-05). Its
containers measured with `docker stats` the same day:

| Container | Used | compose limit |
|---|---|---|
| board | 137 MiB | 512 MiB |
| board-db | 472 MiB | 768 MiB |

### 3.4 Keypairs

- `fsl-claude` is the Nova keypair the platform VM boots with: the server's
  `key_name`, which is `keys.key_name` in `cloud.yaml` and the stack parameter
  `key_name`. Its private key is `keys.key_file`, the key `bin/cloud` and
  `bin/platform-rebuild` ssh to the VM with. `init` makes the key when the
  file is missing (`ssh-keygen -t ed25519 -N "" -f ~/.ssh/fsl_claude`); nothing
  else is done by hand. Before they create the stack, both scripts look the keypair up
  (`openstack keypair list`) and, when the project has none of that name,
  import `<key_file>.pub` with `openstack keypair create --public-key` [O1]
  (`ensure_keypair` in `bin/platform-rebuild`). A keypair of that name that
  holds another public key (`openstack keypair show --public-key`) stops them
  with the keypair's name and is never overwritten: whatever booted with it
  would lose its key. A missing `.pub` stops them too;
  `ssh-keygen -y -f <key_file>` writes it from the private key.
- `cr-platform` is the platform's own range key. `POST /api/staff/range/fabric/`
  imports it from `/data/ssh/id_ed25519` in the platform container. Every range
  VM boots with it (`key_name`), and each node's user data gives its public key
  to the management user (§6). Never create this keypair by hand. The key file it comes from (`keys.range`) needs no step
  either. The first `bin/cloud up` on a cloud with no stack makes the file if it
  is missing. §6.3 covers a mismatch between the two.

### 3.5 Security groups

| Group | Made by | Rules |
|---|---|---|
| `cr-platform` | Heat stack | tcp 22, tcp 80 and 443 (§5.7), tcp 2222 (the Kali jump), tcp 8000, udp 51820-51919 (the learners' WireGuard ports), icmp in |
| `cr-reach` | fabric | on the platform's `cr-mgmt` port; nothing in except udp 123 (NTP) from members of `cr-mgmt`, and tcp 5140 (the collector) and tcp 5141 (the boxes' notices) from members of `cr-senders` |
| `cr-mgmt` | fabric | on every range VM's control port; all IPv4 in, only from members of `cr-reach` (the platform's `cr-mgmt` port); out only to members of `cr-reach` and to udp 67 (DHCP) |
| `cr-senders` | fabric | also on each stack's infra control port, the only sender the collector and the notice port take; no rule in; out only to members of `cr-reach` and to udp 67 |
| `cr-egress` | fabric | on the builder VM of a site image, on the platform's own network (§3.6); no rule in, Neutron's allow-all out |
| `cr-lan-<digest>` | the platform, before it creates a range stack | one per distinct LAN rule set, shared by every stack; `<digest>` is the first 12 hex of the rules' SHA-256. Three for board and corp alike: all IPv4 in (`internet`, `dmz`), all in from 10.30.128.0/24 (`web`), tcp 514 from 172.29.0.0/24 (`mgmt`) (§6) |

Neutron gives a new group an allow-all egress rule for IPv4 and IPv6. For
`cr-mgmt` and `cr-senders` (`fabric.CONFINED_GROUPS`) `POST fabric/` deletes
every egress rule but the two above and adds whichever of the two is
missing, on groups it creates and on groups already standing, so the next
`bin/cloud up` fixes a cloud whose groups were made before. DHCP on
`cr-mgmt` hands each VM a route to 169.254.169.254 through 10.31.0.1, the OVN
metadata port; with the egress confined, that traffic is dropped and no
range VM reaches the metadata service. The range VMs boot from a config
drive and do not need it (`docs/DECISIONS.md`, 2026-11-18). The second full
`bin/verify` on the Heat range found Kali, the WAF and board reaching
169.254.169.254 before this rule; `test/test_range_isolation.py` checks since
that no range VM reaches it.

`bin/cloud up` deletes the groups `cr-range` and `cr-build` of the ranges
before (§5.5). `DELETE fabric/` deletes the `cr-lan-` groups after the
range stacks (§6.2).

The console's site pane is `/site/<round>/<host>/` on port 8000, proxied to
`training/round/site.py`. An attack player's request goes over an ssh
stream (over `cr-mgmt`) to the allocation's Kali VM, through
`training/attack/actions.send` from the current origin; a
defence player's request goes from the infra VM, which sends it from a customer address with the
allocation's browse marker, out of its DMZ port straight to the WAF. Port 8002, where the pane
was until 2026-11-28, is closed; a platform stack made before then keeps its 8002 rule until
`bin/cloud up --replace` builds the group again.

Port 2222 is the jump for a player's own ssh to its box: an sshd that
`platform/entrypoint.sh` starts inside the platform container, beside ttyd,
from `sandbox/jump.py`'s config (`python -m sandbox.jump`). It takes only the
user `jump`, by public key, with no shell, no TTY and only local forwarding;
each key's line is
`restrict,port-forwarding,permitopen="<the box's control address>:22"`.
`GET /api/rounds/<round>/attack/terminal/` issues the attack player a key for
Kali's `kali` user, and `GET /api/rounds/<round>/defence/waf/terminal/` the
defence player a key for the WAF's `analyst` (§3.7), who may write only the defence's WAF files, and
`GET /api/rounds/<round>/defence/ids/terminal/` a second key for the infra's `analyst` (§3.10), who may write
only the sensor's rule file; each answer
carries the private key once, with the jump's host and port, and puts the
public key into the box account's and the jump's `authorized_keys`; the box
account's file is edited as that account, not as root, so a link it planted
in its home reaches only what it could already write. The
round's end revokes both. Each box's control port takes tcp 22 only from the
platform's group, so no floating IP is needed per box. A platform stack made
before the jump lacks the 2222 rule; a stack update adds it.

UDP 51820-51919 carries the learners' WireGuard tunnels, one port per account
(`users/vpn.py` hands them out, `sandbox/vpn.py` writes the port map). A relay in
the platform container (`python manage.py vpn_relay`, started by
`platform/entrypoint.sh`, map rewritten from the database at start) forwards
each attached port to that round's Kali on its `cr-mgmt` address, udp 51820,
which the control port takes because `cr-mgmt` lets all IPv4 in from the
platform. At round start the platform runs Kali's `set-peer` through
`sandbox/attacker.py` with the account's server key on stdin; it makes `wg0`
(MTU 1360, below Kali's 1442) with the learner's PC as its one peer. Kali forwards
the PC's packets out its default-route interface, where `ORIGIN-SNAT` gives them
the current origin, so the infra router's `pool` and `spent` sets hold them like
Kali's own. The round's end runs `set-peer` with no arguments, which removes
`wg0`. A platform stack made before the tunnels lacks the udp rule; a stack
update adds it.

The range has no Internet, so the platform is its only time source.

- The platform VM runs chrony. cloud-init sets `allow <network.mgmt>` and `local
  stratum 10`, so the platform keeps serving its own clock if it loses its
  upstream time source.
- Every range VM takes its time from the platform's `cr-mgmt` address through
  a `systemd-timesyncd` drop-in (`/etc/systemd/timesyncd.conf.d/60-cr.conf`,
  `NTP=<platform mgmt>`) in its user data. `systemd-timesyncd` has already
  started when cloud-init runs, so a boot command, in cloud-init's network
  stage on every boot, writes the drop-in and restarts it, and the first
  `runcmd` restarts it once more; before 2026-12-01 nothing did, and every
  slot VM stayed on `ntp.ubuntu.com`, which the range cannot reach,
  unsynchronised and up to 0.5 s behind the platform. A VM booted up to
  1.2 s off the platform's clock in the measurement; `systemd-timesyncd` steps 0.4 s or more and
  slews less, and the boot command gives the slew the target's minute of
  starting its site rather than holding its last stage (`docs/DECISIONS.md`
  2026-12-20). A VM marks itself ready only once
  `systemd-timesyncd` follows the platform and an NTP query to the platform
  (`/usr/local/sbin/cr-clock-synced`, written by the user data) measures its
  clock within 100 ms; it restarts `systemd-timesyncd` every 10 s while it
  has not synchronised and marks itself failed after 180 s, with the reason in
  `/var/lib/cr/clock` (`docs/DECISIONS.md` 2026-12-16). A rebuilt platform VM keeps that
  address: the fabric attaches the detached `cr-platform.mgmt` port to it
  (§5.3).
- A platform VM booted before 2026-10-15 lacks chrony. Run what cloud-init runs:

```bash
sudo install -d /etc/chrony/conf.d
printf 'allow 10.31.0.0/24\nlocal stratum 10\n' | sudo tee /etc/chrony/conf.d/cr-range.conf
sudo apt-get -y install chrony
```

Port 3080 served the GNS3 map until 2026-11-15. The learner map is now
`GET /api/rounds/<round>/topology/` on port 8000, and the Heat template no
longer opens 3080; a stack update removes the rule from a stack made before.

### 3.6 Images

Glance holds these kinds of image:

| Image | How it gets there | One-click |
|---|---|---|
| `compute.base_image` (e.g. `ubuntu-24.04`) | the stock `noble-server-cloudimg-amd64.img`, checksum verified, uploaded as is (below) | `bin/cloud init`, once |
| the Kali base | Kali's Generic Cloud image (`kali-linux-<ver>-cloud-genericcloud-amd64.tar.xz`), converted and uploaded once **[unverified]** | by hand, once |
| `cr-kali-bake1`, `cr-waf-bake1`, `cr-infra-bake1` (**(this cloud)** since 2026-12-20 `cr-infra-bake17`, since 2026-12-21 `cr-kali-bake19`, since 2026-12-23 `cr-waf-bake22`) | baked from `deploy/roles/<role>/install.sh` on a builder VM, then a Nova snapshot, by `bin/bake` (below) | `bin/bake`, once per bake |
| each wargame's target image (**(this cloud)** `w1-board-v9`, `w2-club-v3`) | baked by `docs/WARGAME-GUIDE.md` on a builder VM, then a Nova snapshot; its id goes in `image` of the wargame's document (a new version through the staff API) | by hand, once per bake |
| a site image, `site-w<n>-v<version>-<6 hex>`: the target image of a wargame whose document names a Docker image (`docker`) | baked by the platform itself when the wargame's check is pressed, then a Nova snapshot (below) | the wargame's check (`staff_wargame_check`) |

The platform VM installs or writes every package, tool, key and setting at
boot from the base image. The range VMs boot from the baked images with no
egress; only `/etc/slot.env`, the management user and the time source come in
their user data (§6).

The platform bakes a site image with one builder VM, `cr-build-site-w<n>-v<version>-<6 hex>`, one at a time
(`sandbox/openstack.py`, `bake`). It boots the infra role image (Docker is in it) with the target's flavor, on the
network of the platform VM's own port outside the range (`cr-platform`), in the group `cr-egress`, with no key and no
ssh; its user data is `deploy/site/bake.sh`. The script pulls the image, finds the port that answers HTTP, serves it on
80, writes `/opt/range/reset`, which puts a new `FLAG{32 hex}` in the site's `/flag.txt`, cleans cloud-init, prints
`cr-bake-done` on the console and powers the VM off 30 s later. A step that fails leaves the VM on with `cr-bake-failed
<step>` on its console, which the platform reads every 5 s; nothing done after 30 minutes ends the bake as well. When
Nova finds no place for the builder, the platform tries 3 times, 30 s apart. The platform takes the snapshot when the VM
is `SHUTOFF` and `cr-bake-done` was read while it was on; a builder that goes off without that line ends the bake as
`stopped`. The line is read before the power-off because Nova shows no console of a VM that is off: **(this cloud)** it
answered `404 Guest does not have a console available` for the builder of 01:17 once it was off, and again on 2026-12-24
about 02:10 for another `SHUTOFF` VM. The platform then waits until Glance holds the snapshot `active` (the wait ends at once
when the listed image is gone, `killed` or `deleted`) and deletes the builder in every case. **(this cloud)** Run by hand on 2026-12-24 01:17 with `adamdoupe/wackopicko`: create to `SHUTOFF` 3 min 27 s,
the snapshot about 2 min 30 s, 3.7 GB. That run was before the 30 s and the `if` around the `/flag.txt` test.

A builder that a restart of the platform left standing is deleted when the next site image is baked, or by `DELETE
/leftovers/`, since it carries the `cr_image` property. The platform deletes a wargame's site images from Glance when a
check of that wargame has ended, or the wargame is deleted, unless its latest version, one of its last 2 passed versions
(learners go back to the older one when a later check of the newer fails) or another wargame names them; it deletes none
while a range of that wargame is open. Only names of the form above are
deleted, so an image made by hand stays. `manage.py remove_scratch_wargame` deletes no image: delete the wargame in the
staff console first.

`init` looks the base image up by `compute.base_image`. When there is none it
downloads `noble-server-cloudimg-amd64.img` from
`https://cloud-images.ubuntu.com/noble/current/`, compares its SHA-256 with
that directory's `SHA256SUMS` and uploads it as qcow2, public. An image that
the project cannot see (neither public nor the project's) is made public. Two
images of that name stop it, and so does one that is not `active` (an upload
cut short leaves it `queued`); delete it and run `init` again. By hand, as
admin:

- `SHA256SUMS` lists one line per file of that build. `--ignore-missing` checks
  only the file you downloaded [U1].
- Without `--public`, an admin's image belongs to the admin project and
  `fsl-range` does not see it. The stack then fails on its `image`.
- As `fsl-range` (`--os-cloud fsl-range`, §4), the same command without
  `--public` works, because the image then belongs to the project.

```bash
curl -fLO https://cloud-images.ubuntu.com/noble/current/noble-server-cloudimg-amd64.img
curl -fLO https://cloud-images.ubuntu.com/noble/current/SHA256SUMS
sha256sum --ignore-missing -c SHA256SUMS
openstack image create --public --disk-format qcow2 --container-format bare \
  --file noble-server-cloudimg-amd64.img ubuntu-24.04
```

The `.img` file is a qcow2 disk. `SHA256SUMS.gpg` beside it signs the list. To
check the signature as well, import Ubuntu's cloud-image signing key and compare
its fingerprint with the one Ubuntu publishes. Then run `gpg --verify
SHA256SUMS.gpg SHA256SUMS`.

**(this cloud)** The admin uploaded `ubuntu-24.04` and made it public.

**The role images.** Each `deploy/roles/<role>/install.sh` runs as root on a
builder VM that has egress, is idempotent, and ends by clearing cloud-init and
the machine id (`cloud-init clean --logs`, an empty `/etc/machine-id`), so
every range VM booted from the snapshot is a new instance. The role's boot
units wait for `/etc/slot.env` (`ConditionPathExists`), so they do nothing on
the builder. A few files in a role directory are links into the repo
(`infra/suricata.yaml` and `infra/local.rules` into `deploy/suricata/`); copy
the directory with the links resolved.

| Role | Builder's base | `install.sh` installs |
|---|---|---|
| `kali` | the Kali base | `kali-linux-headless` and the tools of the Kali container before (nmap, sqlmap, nikto, whatweb, ffuf, gobuster, hydra, dirb, mitmproxy and others), auditd recording the `kali` account's `execve` (rules `/etc/audit/rules.d/60-commands.rules`, `pam_loginuid` in `/etc/pam.d/sudo-i` for `sudo -i -u kali`) with rsyslog shipping them to 121.134.88.42:514/tcp (through auditd's syslog plugin in images before `cr-kali-bake16`; since it rsyslog reads `/var/log/audit/audit.log` with `imfile` and the plugin is off, DECISIONS 2026-12-20 "Kali ships auditd's own log"), `command-heartbeat.timer` every 30 s (since `cr-kali-bake7`; earlier images kept a bash hook's `/var/log/commands.log`), the `command-mark` program the `kali` and `root` bash shells run at each prompt and before each typed line, audited under the key `mark`, and `bash` as root's shell (since `cr-kali-bake8`), `set-origin` (which leaves that port out of the origin SNAT), `slot-boot`, `set-peer` with `wireguard-tools` and `net.ipv4.ip_forward = 1` (the learner's tunnel; images baked before 2026-11-25 lack it), and a key-only `kali` user with bash and passwordless sudo; `board.com` and `corp.com` resolve to 121.134.88.42 in images before `cr-kali-bake11`; the slot's cloud-init writes the range's one site name `w<n>.range.fsl.aps.or.kr` to `/etc/hosts` at every boot (DECISIONS 2026-12-07 「Wargames are numbered」); sslh's systemd generator masked and `cloud-init.target` wanted by `multi-user.target`, so cloud-init runs on every boot (`docs/TROUBLESHOOTING.md` "A Kali VM booted without cloud-init"); `/etc/kali-motd/disable-all`, so the terminal's login shell inside a login shell does not print Kali's cloud banner twice (since `cr-kali-bake6`); images up to `cr-kali-bake11` also run a mitmproxy service that every login shell's `http_proxy` points at and that never adds a marker (DECISIONS 2026-12-11); since `cr-kali-bake16` the WAF's `cloud-init.cfg` as `/etc/cloud/cloud.cfg.d/90-boot-time.cfg` (the cloud-init modules a slot's user data needs, the config drive first, an ed25519 host key, the node's name on 127.0.1.1) and `quiet` on the kernel line (`/etc/default/grub.d/60-boot-time.cfg`), with the initramfs kept, since Kali's cloud kernel has `CONFIG_VIRTIO_BLK=m` and Kali's GRUB has no initrd-less fallback; since `cr-kali-bake19` the lines of `dhcpcd-boot-time.conf` in `/etc/dhcpcd.conf` (`nodelay`, `noarp`, `reboot 0`), so `networking` takes the lease of its control port on `cr-mgmt` at once instead of waiting a random delay, probing the address by ARP and asking 5 s for the lease the builder left (DECISIONS 2026-12-21 "Kali's dhcpcd takes its lease at once") |
| `waf` | `compute.base_image` | nginx 1.24 from Ubuntu, ModSecurity 3.0.16 and its nginx connector built from release tarballs checked by SHA-256, CRS 4.25.1, the repo's `modsecurity.conf` and `sites.conf` (installed as `/etc/nginx/conf.d/sites.conf`; images baked before 2026-11-28 carry it as `conf.d/board.com.conf`; the JSON access log of every request, whose `refused` is a 400 or 403 the site did not answer itself and which carries `request_time` and `upstream_time`, both since `cr-waf-bake8`; the site's own status on every answer of the server in `X-Upstream-Status`, which the edge records and hides, since 2026-12-13), rsyslog, nftables, python3, the scratch CRS test's `probe.conf` and `probe-upstream.py` in `/usr/local/share/cr/` with its scratch folder `/var/lib/cr-crstest`, the `analyst` account (`analyst.sh`), the `nginx` reload wrapper in `/usr/local/sbin` and its `nginx.service` drop-in, `slot-boot`, which writes `/etc/nginx/slot/upstream.conf`, `server_name.conf` and `proxy.conf` from the slot's `SITE_UPSTREAM`, `SITE` and `SITE_SCHEME` for the one `default_server` (`proxy.conf` passes to the site over HTTPS without verifying its certificate when the wargame's port is 443 or 8443, over HTTP otherwise, since `cr-waf-bake15`; earlier images proxy over HTTP and pass `/internal/` to the site's 404 page), and the one defence file `/etc/nginx/defence/server.conf` beside `http.conf` (since `cr-waf-bake12`; earlier images hold a server per wargame with `board.listen`, `corp.listen` and a defence file per site, and the slot env since 2026-12-07 no longer sends what their `slot-boot` reads) |
| `infra` | `compute.base_image` | nftables, conntrack, tcpdump, ethtool, rsyslog, nginx (the sites' TLS front, `edge.conf`, which records every request it passes or answers to `edge-record.json` since 2026-12-13, a restart-on-failure drop-in, the default site removed) with `/usr/local/sbin/edge-certificate`, Docker with `bridge: none` and no iptables, the pinned `jasonish/suricata` image (`suricata -T` run on the repo's config and rules), the `suricatasc` wrapper (`docker exec -i sensor suricatasc`; `-c reload-rules` first copies the rule file to `/var/lib/cr-reloaded/ids`, refuses a copy with `config: logging`, loads that copy and prints only suricatasc's reply; images before 2026-12-06 also printed the platform's warning of normal requests the rules alert on), the `tcpdump` wrapper in `/usr/local/sbin` (`dmz` only, the capture written as `analyst` under its home), `edge.nft` with the `pool` and `spent` sets and, since `cr-infra-bake6`, an input accept of 514/tcp on the router's address from Kali's own address only, `log-relay.conf` relaying Kali's audit records (`audisp-syslog`, taken on that address) to the collector as `kali-<slot> kali-audit` (since `cr-infra-bake15` every line bound for the collector, the WAF's, Suricata's, the edge's and Kali's, goes through one queue, so they arrive in the order the infra took them; DECISIONS 2026-12-16), the offline rule test's scratch folder `/var/lib/cr-ruletest`, `sensor.service`, `slot-boot`, the `analyst` account (`analyst.sh`) with the `suricata` wrapper (`docker exec sensor suricata -T`); `suricata` itself is only in the `sensor` container |

**The boxes' notices (user-orders #210, 2026-12-13).** Images baked from these
roles carry what the platform's notices need. kali's `command-shipper.conf` and
the WAF's `log-shipper.conf` send every `cr_notice` line to infra on 514/tcp.
The WAF's `nginx` wrapper says `waf-reload` once the snapshot is in place and
`waf-floor` when it asks for the floor, and reads the answer from the pipe
`/var/lib/cr-reloaded/waf.answer`. infra's `log-relay.conf` forwards every
`cr_notice` line to the platform on 5141/tcp; its `edge.conf` says
`request-done` for every request not from a customer address
(`/etc/nginx/edge-customers.conf`, written by `slot-boot`, which also says
`edge-loaded`); `suricatasc` says `ids-reload`; and `customers.py` rereads its
plan on SIGHUP. A platform from these commits on images baked before them gets
no ready notice, so each build waits its whole deadline (`slot_builds.WAIT`,
1800 s); the old WAF wrapper waits for a result file the platform no longer
writes, so a reload holding a `limit_req` is refused after 60 s; and the platform's
SIGHUP stops the old customers' program, which has no handler for it, and
`Restart=no` in `cr-customers.service` leaves it stopped. Bake the three roles
before deploying these commits. The 5141 rule of `cr-reach` is made by
`bin/cloud up` and `bin/cloud up --replace` (`prepare` posts `/fabric/`), not
by `--refresh`.

The Ubuntu roles point apt at the Kakao mirror, purge `snapd`,
`modemmanager` and the packages of `UNUSED_PACKAGES` in their `install.sh`
(pollinate, unattended-upgrades, ubuntu-pro-client, apport, lvm2, mdadm,
multipath-tools and the rest no range VM uses), and retry `apt-get` up to ten
times (§2.6). Since `cr-waf-bake21` and `cr-infra-bake17` their cloud-init
reads only the config drive and runs only the
modules a slot's user data needs (`cloud-init.cfg`, installed as
`/etc/cloud/cloud.cfg.d/90-boot-time.cfg`): no `growpart` or `resizefs`, since
the image's disk is already the 30 GB of `dba.small` (a role on a larger flavor
keeps the rest of its disk unused), no `apt_configure`, which spent
about 30 s at every boot looking up Ubuntu mirrors by DNS, an ed25519 host
key only, and the node's own name on 127.0.1.1 in `/etc/hosts`, without
which rsyslog waited 3-6 s for that lookup at every start. GRUB boots the
kernel with `console=ttyS0 quiet fsck.mode=skip` and without the initramfs
(`GRUB_FORCE_PARTUUID`; after a panic, and at every reboot of the same VM,
since `grub-initrd-fallback` stays masked, it boots with the initramfs).
grub-common, systemd-pstore and dmesg are masked with the other idle units, and
cloud-init runs in one process (`cloud-init --all-stages` behind its four stage
units, as upstream lays them out for Ubuntu).
`docs/DECISIONS.md` 2026-12-20 "The WAF and infra images boot with a trimmed
cloud-init" has the measurements. Ubuntu's own `90_dpkg.cfg` sorts after
`90-boot-time.cfg` and names a longer `datasource_list`; with a config drive
attached `ds-identify` still finds ConfigDrive alone, as each role of the first
ranges on these images logged.

The builder's flavor sets the image's disk. A Nova snapshot takes the
builder's root disk as the image's virtual size and `min_disk`, and Heat
refuses a range stack whose flavor has less disk than its image's `min_disk`
(`StackValidationFailed: Image cr-waf-bake1 requires 40 GB minimum disk
space. Flavor dba.small has only 30 GB.`). Bake on a flavor whose disk is no
larger than the range VMs' flavor's, 30 GB for `dba.small`. **(this cloud)**
`m1.medium` (2 vCPU, 4 GB, 30 GB) fits and has more vCPU for the source builds
than `dba.small`.

`bin/bake` bakes one role. The builder needs a network with egress that the
machine running `bin/bake` reaches by ssh at the builder's own address, and a
security group that takes that ssh:

```bash
uv run bin/bake <role> <image> --base <builder image> --network <network> --group <group> \
  [--flavor m1.medium] [--user ubuntu]
```

It refuses an image name Glance already holds, and a server already named
`bake-<image>`. It boots the builder `bake-<image>` with the `cr_image`
property set to the image's name (up to three tries, deleting a builder that
did not come up before the next), waits for ssh (up to 900 s) and for
cloud-init, copies `deploy/roles/<role>/` with the links resolved and runs its
`install.sh` as root. Then it checks what `install.sh` leaves for the range's
boot, each check a line `ok <name>` or `failed <name>`:

- every unit of the role's `IDLE_AT_BOOT` masked;
- `ConditionNeedsUpdate` false for `/etc` and `/var`, so no first-boot update runs;
- `/etc/cloud/cloud.cfg.d/90-boot-time.cfg` equal to the role's `cloud-init.cfg`, and `cloud-init-main` enabled;
- `quiet` on the kernel line;
- GRUB booting without the initramfs when `install.sh` sets `GRUB_FORCE_PARTUUID`, with it otherwise (kali);
- `rsyslogd -N1` passing, for a role whose `install.sh` runs it (kali);
- each line of the role's `dhcpcd-boot-time.conf` in `/etc/dhcpcd.conf` (kali: `nodelay`, `noarp`, `reboot 0`);
- an empty machine id and no cloud-init instance left.

Once every check passed it stops the builder, waits until Nova shows it
`SHUTOFF`, snapshots it, and deletes it when Glance says the image is
`active`. A failed `install.sh`, a failed or missing check line, a builder
that shows `ERROR` or is still not `SHUTOFF` 300 s after the stop, or a
snapshot that is not `active` stops it there with the builder kept. The key,
its private file and the `clouds.yaml` entry come from `cloud.yaml`
(`keys.key_name`, `keys.key_file`, `cloud`) unless given as `--key-name`,
`--key` and `--cloud`. Its own lines start with the time in UTC+9.

`bin/bake` first baked on the cloud on 2026-12-21 (UTC+9): kali's
`cr-kali-bake17`, `cr-kali-bake18` and `cr-kali-bake19` (§3.6), and infra's
`cr-infra-bake18` and `cr-infra-bake19` (below). The bakes of
2026-12-20 ran the same steps from scripts outside the repo, which printed the
checks without asserting them: the WAF and the infra from `ubuntu-24.04` on
`dba.small`, kali from `cr-kali-base` on `m1.medium` as `kali`, each on the
network `cr-dev` with the group `cr-bake`. **(this cloud)** The next bakes
read:

```bash
uv run bin/bake waf cr-waf-bake23 --base ubuntu-24.04 --flavor dba.small --network cr-dev --group cr-bake
uv run bin/bake infra cr-infra-bake20 --base ubuntu-24.04 --flavor dba.small --network cr-dev --group cr-bake
uv run bin/bake kali cr-kali-bake21 --base cr-kali-base --user kali --network cr-dev --group cr-bake
```

The builder needs no floating IP when ssh reaches it through the platform VM,
which has a port on `cr-platform`: the WAF re-bake of 2026-11-18 went that
way. The bakes of 2026-11-23 reached the builders directly from another VM on
`cr-platform`. A builder on the platform stack's network with the stack's
group loses its rules and ssh when a replace deletes that stack (2026-11-23),
and a hand builder there makes `bin/platform-rebuild` refuse (§5.3). The kali
bake of 2026-11-24 used its own group `cr-bake` (ingress tcp 22 from the
development VM's network, default egress), made outside every stack, on the
development VM's network.

`bin/bake` checks that the snapshot is `active` in Glance (`openstack image
show`) before it deletes the builder, because `server image create --wait` can
end with no image.
On 2026-11-23 the kali snapshot `cr-kali-bake3` ended so, with Nova's instance
action `createImage` showing `compute_snapshot_instance: Error` and no
traceback a member user can see; the builder was deleted after it, so the
45-minute bake was lost. On 2026-11-24 a second kali bake (`install.sh`
35 min 35 s) failed the same way: the snapshot `cr-kali-bake4` was gone from
Glance after 10 min 39 s, `compute_snapshot_instance: Error`, no traceback;
this time the builder was kept until the image was gone. Both kali snapshots
ended at about 10 minutes, while every role image of 5.7 GB or less went
through and the same 14 GB kali snapshot passed on 2026-11-18. The admin then
found that Glance's file store on the controller had 7.9 GB free for the 14.1 GB
image, and deleted five unused images. A third kali bake the same day passed:
`install.sh` about 43 min, the snapshot `cr-kali-bake3` (the name the first
failed snapshot had left free) `queued` for about 16 min, then `saving`
and `active` within seconds, 14,102,953,984 bytes, `min_disk` 30 GB. Free space on the
Glance store is therefore the likely cause; no admin log was read, so it is
not confirmed. Check the store's free space against the image's size before
a kali bake. The range runs `cr-kali-bake3` since 2026-11-24.

On 2026-11-25 `cr-kali-bake4` was baked from `bot-rounds` (the role gained
`wireguard-tools`, `net.ipv4.ip_forward = 1` and `set-peer`), after deleting the
unused `cr-kali-bake2` for room: `install.sh` about 38 min, snapshot `queued` 8
min, `saving` 2 min, active at 14,086,701,056 bytes, `min_disk` 30 GB. A first
builder booted from `cr-kali-bake3` instead of the Kali base, to rerun the
idempotent `install.sh` on top, never answered ssh: its console stayed at
`Job cloud-init-network.service/start running` past 10 min. Bake kali from the
Kali base, as the table says.

The builder takes one instance of the project's quota. Until 2026-11-24 the
full default pool took all of it (§3.2: 17 of 17 on this cloud), so `server
create` failed while the pool stood; the quota of 24 leaves room since. Free one first: an admin raises `instances` by
one, or one range stack is deleted for the bake. Four builders at once need
four instances and their cores: on 2026-11-23 all four slot stacks were
deleted for the bakes, and `bin/cloud up` built them again afterwards.

A server carrying the `cr_image` property is a builder to `DELETE leftovers/`,
which deletes it; `bin/cloud up` and `bin/cloud up --replace` call it on every
run (`prepare`), `--refresh` and `bin/cloud down` do not. `bin/bake` sets that
property, so a builder a failed or interrupted bake left goes at the next
`bin/cloud up`, and a `bin/cloud up` run during a bake deletes its builder; do
not run one while a bake runs. `bin/cloud down` and `bin/platform-rebuild`
delete only a server named `cr-build-<...>` with that property on the
platform stack's network, as the stack's own; any other server with a port
there, a `bake-<image>` builder included, makes both refuse (§5.3).

**(this cloud)** The four images `bake1` were baked by hand on 2026-11-18
(`docs/DECISIONS.md`). `cr-waf-bake1` was baked on a builder with a 40 GB disk,
so its `min_disk` is 40 GB and `dba.small` cannot boot it; it was baked again,
unchanged from `deploy/roles/waf/`, as `cr-waf-bake2` on an `m1.medium`
builder: `install.sh` took 12 min 53 s (ModSecurity built from source), the
snapshot 2 min 30 s. `cloud.yaml` names `compute.images.waf: cr-waf-bake2`;
`cr-waf-bake1` stays in Glance, unused. The range stacks boot `cr-kali-bake1`,
`cr-waf-bake2`, `cr-infra-bake1` and `cr-target-bake1`, each of virtual size
30 GB and `min_disk` 30 GB, which `dba.small`'s 30 GB holds (§3.3). How long
the other bakes take and how long the Kali image takes to boot once it is
cached on the compute node are **[unverified]**. `cr-kali-bake2` was baked on
2026-11-18 from `deploy/roles/kali/` on `dev` (sslh's generator masked,
`cloud-init.target` wanted) on an `m1.medium` builder from `cr-kali-base`,
reached through the platform VM as the user `kali`: the builder's
`cloud-init-local` took about 5 min before ssh answered, `install.sh` 43 min
27 s, the snapshot 10 min 54 s; virtual size 30 GB, `min_disk` 30 GB.

On 2026-11-23 the roles were baked from `restructure` on `m1.medium` builders:
`cr-infra-bake2` (`install.sh` about 10 min, snapshot 2 min 14 s),
`cr-target-bake2` (at the branch's commit as `CR_IMAGE_TAG`, snapshot 6 min
44 s) and `cr-waf-bake3` (snapshot 3 min 18 s), each `min_disk` 30 GB. The kali
snapshot failed (above), so the range ran `cr-kali-bake2` until 2026-11-24,
because nothing under `deploy/roles/kali` or the files it then linked
changed between the tree it was baked from and `restructure`; it runs
`cr-kali-bake3`, baked from `restructure`, from 2026-11-24, and `cr-kali-bake4`,
baked from `bot-rounds`, since 2026-11-25.

On 2026-11-25 `cr-target-bake3` and `cr-waf-bake4` were baked from `integrate`
on `m1.medium` builders on the development VM's network with the group
`cr-bake`, from `compute.base_image`: the target at `compute.target_tag`
(the wargame images did not change, only corp's compose file), `install.sh`
about 10 min, snapshot about 5 min, 5,619,122,176 bytes; the WAF `install.sh`
about 12.5 min, snapshot about 3 min, 4,119,789,568 bytes; each `min_disk`
30 GB. A second builder beside the first, with the four-slot pool standing,
failed with `No valid host was found.`, and so did one beside a builder that
was stopped but not yet deleted, so the two bakes ran one after the other.
Glance took both snapshots without an image deleted.

On 2026-11-25 `cr-waf-bake5` was baked from `waf-920350` (`modsecurity.conf`
removes CRS 920350); the range runs it since the `waf5` replace of that
evening.

On 2026-11-29 `cr-waf-bake7` was baked from `gate2-fix5` (`sites.conf` sends
CRS's 403 to `location @refused`, where the defence's `deny` writes its line)
on an `m1.medium` builder from `ubuntu-24.04` on `cr-platform` with the group
`cr-bake`. The development VM reached it only through the platform VM as a
jump host (its ARP to the builder failed); a first builder booted from
`cr-waf-bake6` did not answer at all and was deleted. `install.sh` about 17 min. `location
@refused` went out of `sites.conf` on 2026-12-23 (DECISIONS, review round 60);
the first image after `cr-waf-bake22` is without it.
Before the snapshot, nginx started by hand with a `deny 127.0.0.1;` refused a
CRS-matched request with 403 and wrote one `access forbidden by rule` line; the
edit and the logs were put back.

On 2026-11-30 (UTC+9) `cr-target-bake4` was baked from `dev` at the commit that
added board post 16 to the seed, which is its `CR_IMAGE_TAG` and
`compute.target_tag`, on an `m1.medium` builder from `ubuntu-24.04` on
`cr-platform` with the group `cr-bake`, reached through the platform VM as a
jump host, with the four-slot pool standing: `install.sh` about 11.5 min,
snapshot about 5 min, 5,677,121,536 bytes, `min_disk` 30 GB. The WAF, infra and kali roles had not changed since
their bakes, and corp's images had not changed since `cr-target-bake3`, so
corp's new benign cases needed no other bake.

On 2026-11-30 (UTC+9) `cr-infra-bake5` was baked from `fix-live` (the customers
program sends a bot's own `Host` and `Accept`) on a `dba.small` builder on
`cr-platform` with the group `cr-bake`, reached through the platform VM as a
jump host, with the four-slot pool standing: `install.sh` 2.5 min, snapshot
2 min 15 s, 3,063,480,320 bytes, `min_disk` 30 GB; the builder was deleted
before the replace.

On 2026-11-30 (UTC+9) `cr-waf-bake8`, `cr-infra-bake4` and `cr-kali-bake6` were baked
from `fix-all-range` (the WAF's `refused` map and access-log timings, the
customers program's bot headers, the Kali banner) with the four-slot pool
standing, on `cr-platform` with the group `cr-bake`, reached through the
platform VM as a jump host. A second `m1.medium` builder beside the kali one
failed with `No valid host was found.`, but a `dba.small` (1 vCPU, 2 GB, 30 GB)
fit, so the WAF and then the infra were baked on `dba.small` while kali ran on
`m1.medium`: WAF `install.sh` about 25 min, snapshot about 3 min,
4,768,923,648 bytes; infra `install.sh` about 5 min, snapshot about 2 min,
3,057,778,688 bytes; kali snapshot 11 min 34 s (`queued` about 9 min, then
`saving`), 14,111,735,808 bytes; each `min_disk` 30 GB. `cloud.yaml` names
the three since.

On 2026-11-28 `cr-kali-bake5`, `cr-waf-bake6` and `cr-infra-bake3` were baked
from `sweep-fix` on `m1.medium` builders on the development VM's network with
the group `cr-bake`, kali from `cr-kali-base`. A second builder beside the
kali one failed with `No valid host was found.` while the four-slot pool
stood, so the pool was deleted first (`DELETE pool/`, no allocation open) and
the three bakes ran at once; the replace after them built every slot again.
The unused `cr-kali-bake3` was deleted for Glance room first. waf and infra
`install.sh` under 20 min each, snapshots about 4 min (4,012,769,280 and
3,049,193,472 bytes); kali `install.sh` about 42 min, snapshot about 10 min,
14,105,247,744 bytes; each `min_disk` 30 GB.

A range stack names its images by `compute.images`, and the stack's digest
holds the names, not the content (§6, §7): bake a changed role under a new
name. The target boots the Glance image the `image` of the wargame's latest passed
version names; a new target bake is a new id there, in the digest, so that
wargame's stacks are replaced.

On 2026-12-01 (UTC+9) `cr-infra-bake6` was baked from `dev` (the router's
514/tcp from Kali and the relay of Kali's audit records) on a `dba.small`
builder from `ubuntu-24.04` on `cr-platform` with the group `cr-bake`,
reached through the platform VM as a jump host. com01's ephemeral disk was
nearly full (a 30 GB builder had failed twice with `No valid host was
found.`), so `cr-slot-3` was deleted first (`openstack stack delete --wait`,
24 s, no allocation open): `install.sh` 2 min 20 s, snapshot 2 min,
3,208,773,632 bytes, `min_disk` 30 GB; the builder was deleted before the
replace, which built all four slots again on `cr-kali-bake7` and
`cr-infra-bake6`.

On 2026-12-01 (UTC+9) `cr-kali-bake8` was baked from `cmd-record-2` (each
shell's prompt marks for the command record, root's shell bash) on an
`m1.medium` builder from `cr-kali-base` on `cr-platform` with the group
`cr-bake`, reached through the platform VM as a jump host as `kali`, with the
four-slot pool standing: the builder found a host at the first try,
`cloud-init-local` took about 5 min before ssh answered, `install.sh` 38 min
(exit 0), snapshot 12.5 min (`queued` about 11 min, then `saving`),
14,084,538,368 bytes, `min_disk` 30 GB. The unused `cr-kali-bake6` was deleted
first for Glance room. The builder was deleted before the replace.

On 2026-12-01 (UTC+9) `cr-kali-bake9` was baked from `dev` (the command
record follows every program a learner's session runs, each shell's start-up
left out) on an `m1.medium` builder from `cr-kali-base` with the group
`cr-bake`, with the four-slot pool standing; the builder found a host at the
first try. The development VM `cr-dev` sits on its own network `cr-dev`
(10.20.0.0/24, the network the abandon of 2026-11-24 left), not on the
platform stack's `cr-platform`, which has the same range: a builder on
`cr-platform` gets no ARP answer from `cr-dev`, so this one, on
`cr-platform`, was reached through the platform VM as a jump host as `kali`.
An earlier builder of that morning, `cr-bake-kali9`, stopped answering ssh
from both hosts with its install state unknown and was deleted unused.
ssh through the jump host answered at its first try, 8 min after the
create (the console still showed `cloud-init-local` at 4 min), `install.sh`
39 min (exit 0, run under `nohup` on the builder with its log copied to the
development VM each minute), snapshot 12 min 23 s (`queued` about 10 min,
then `saving`), 14,090,240,000 bytes, `min_disk` 30 GB, Glance took it with
no image deleted. The builder was deleted before the replace, which deleted
the old platform stack and its network `cr-platform` with it.

On 2026-12-01 (UTC+9) `cr-target-bake5` was baked from `fix-batch-3` (corp's
database commits without waiting on the disk) on a `dba.small` builder from
`ubuntu-24.04` on the development VM's network `cr-dev` with the group
`cr-bake`, reached directly from the development VM, with the four-slot pool
standing: ssh answered 80 s after the create, `install.sh` 18 min (exit 0,
`CR_IMAGE_TAG` the `target_tag` of `cloud.yaml`), snapshot 9.5 min,
6,734,217,216 bytes, `min_disk` 30 GB. The builder was deleted after it.

On 2026-12-06 (UTC+9) `cr-kali-bake10`, `cr-waf-bake9` and `cr-infra-bake7`
were baked from `dev` (rules change only in the terminal: the reload
wrappers' check and warning; rsyslog no longer folds repeated lines; the
WAF access line's millisecond time; the command record's typed line) on
the development VM's network `cr-dev` with the group `cr-bake`, reached
directly from the development VM. Two `dba.small` builders beside the
`m1.medium` kali one failed with `No valid host was found.` while the
four-slot pool stood, so the pool was emptied first (`staff_pool_empty`, no
allocation open) and the three ran at once; the unused `cr-kali-bake8` was
deleted first for Glance room. kali from `cr-kali-base`: `install.sh` 37.5 min
(exit 0), snapshot 10 min (`queued` about 8 min, then `saving`),
14,089,388,032 bytes; WAF on `dba.small`: `install.sh` 22.5 min (exit 0),
snapshot 3 min, 4,802,412,544 bytes; infra on `dba.small`: `install.sh` 3 min
(exit 0), snapshot 2.5 min, 3,534,618,624 bytes; each `min_disk` 30 GB. The
builders were deleted before the replace.

On `cr-infra-bake7` `/home/analyst` belonged to uid 1001 while `analyst`
was uid 1002: the bake log shows useradd's "the home directory
/home/analyst already exists", so the IDS terminal could not enter its home
and `sudo tcpdump -w ~/x.pcap` could not write the capture. Why the
directory was there before the account is not known; the builder was
deleted. `analyst.sh` now gives the home to the account on both roles, and
`cr-infra-bake8` was baked the same way from `dev` on 2026-12-06:
`install.sh` 4 min (exit 0, no useradd
warning, `analyst` uid 1001 owning its home), snapshot 3 min, 3,073,179,648
bytes. `cr-waf-bake9` keeps the old `analyst.sh`; its home already belongs
to the account, so the WAF needs no rebake for it.

On 2026-12-06 (UTC+9) `cr-waf-bake10` was baked from `dev` (the analyst's
rule folder writable so `sed -i` works, the reload wrapper refusing links,
checking every reload that can refuse and reading `SecRuleEngine` as
ModSecurity does, CRS rules loaded by name) on a `dba.small` builder on
`cr-dev` with the group `cr-bake`, reached directly from the development VM,
with the four-slot pool standing. A first try that morning had left a
builder `cr-bake-waf10` of unknown state after an API DNS error; it was
deleted and a new one made. ssh answered 40 s after the create,
`install.sh` 21.5 min (exit 0, no useradd warning, `analyst` uid 1001
owning its home, `nginx -t` passing), snapshot 3 min, 4,797,759,488 bytes,
`min_disk` 30 GB. The builder was deleted before the replace.

On 2026-12-06 (UTC+9) `cr-waf-bake11` and `cr-infra-bake9` were baked from
`dev` (the `nginx` and `suricatasc` reload wrappers no longer wait for or
print the platform's word on normal requests) on two `dba.small` builders
from `ubuntu-24.04` on `cr-dev` with the group `cr-bake`, reached directly
from the development VM with `~/.ssh/fsl_claude`, with the four-slot pool
standing; both found a host at the first try and ssh answered within 4 min.
infra: `install.sh` 3.5 min (exit 0, `analyst` uid 1001 owning its home),
snapshot 3 min, 3,200,385,024 bytes; WAF: `install.sh` 24.5 min (exit 0,
`analyst` owning its home, `nginx -t` passing), snapshot 5 min,
4,751,556,608 bytes; each `min_disk` 30 GB. Glance took both with no image
deleted. The builders were deleted before the replace.

On 2026-12-07 (UTC+9) `cr-kali-bake11`, `cr-waf-bake12` and `cr-target-bake6`
were baked from `dev` (one site per range: the WAF's one `default_server` and
defence file `server.conf`, the target's compose projects `w1` and `w2`, kali
without the `board.com` and `corp.com` lines) on `cr-dev` with the group
`cr-bake`, reached directly from the development VM. No allocation was open,
so the pool was emptied first (`staff_pool_empty`); the `m1.medium` kali
builder still failed once with `No valid host was found.` while the slot
stacks were being deleted, and the second create found a host. kali from
`cr-kali-base`: ssh answered about 10 min after the create (cloud-init-local
held the boot), `install.sh` 38 min (exit 0, no `board`, `corp` or
`range.fsl` line in `/etc/hosts` or the cloud-init hosts template),
snapshot 10.5 min, 14,094,893,056 bytes; WAF on `dba.small`: `install.sh`
24 min (exit 0, `nginx -t` passing, `/etc/nginx/defence` holding only
`http.conf` and `server.conf`, `analyst` uid 1001 owning its home), snapshot
4 min, 4,870,832,128 bytes; target on `dba.small`: `install.sh` 10 min (exit
0, `CR_IMAGE_TAG` the `dev` commit's CI tag, `/opt/wargames/w1` and `w2`,
`baked.env` holding `SITE_ADDRESS` and `SITE_NAME`), snapshot 5 min,
5,685,641,216 bytes; each `min_disk` 30 GB. Glance took all three with no
image deleted. The builders were deleted before the replace.

On 2026-12-07 (UTC+9) `cr-waf-bake13` was baked from `dev` (`modsecurity.conf`
writes the audit record without the response body, part E, and drops the
request body, part C, over 32 KiB, so a CRS alert on a large page fits
rsyslog's 64 KiB line) on a `dba.small` builder from `ubuntu-24.04` on
`cr-dev` with the group `cr-bake`, reached directly from the development VM,
with the four-slot pool standing; the builder found a host at the first try
and ssh answered 70 s after the create. `install.sh` 22.5 min (exit 0,
`nginx -t` passing, `SecAuditLogParts ABCFHJZ`, `/etc/nginx/defence` holding
only `http.conf` and `server.conf`, `analyst` uid 1001 owning its home),
snapshot 3 min, 4,853,399,552 bytes, `min_disk` 30 GB. Glance took it with no
image deleted. The builder was deleted before the replace.

On 2026-12-11 (UTC+9) `cr-kali-bake12` was baked from `dev` (the role drops
the mitmproxy service, the empty label file and the login shells'
`http_proxy`, DECISIONS 2026-12-11; mitmproxy stays as a tool) on an
`m1.medium` builder from `cr-kali-base` on `cr-dev` with the group
`cr-bake`, reached directly from the development VM as `kali`, with no
range standing; the unused `cr-kali-bake9` was deleted first for Glance
room. The builder found a host at the first try and ssh answered 6 min
after the create; `install.sh` 34.5 min (exit 0; no `/etc/profile.d/proxy.sh`,
no proxy unit or program and no label folder, and no `board`, `corp` or
`range.fsl` line in `/etc/hosts`), snapshot 9.5 min (`queued` about 8 min, then `saving`), 12,996,575,232 bytes,
`min_disk` 30 GB. The builder was deleted before the replace.

On 2026-12-12 (UTC+9) `cr-waf-bake16` and `cr-infra-bake11` were baked from
`dev` as user-orders #196 shipped it (the infra: nginx ending TLS with
`edge.conf` and `edge-certificate`, the sensor on the router's `dmz` NIC; the
WAF: plain HTTP behind the edge and the reload's `too_large` line) on two
`dba.small` builders from `ubuntu-24.04` on `cr-dev` with the group
`cr-bake`, reached directly from the development VM, with no range standing.
Both found a host at the first try and ssh answered 59 s after the create.
infra: `install.sh` 3 min 8 s (exit 0, `suricata -T` and `nginx -t`
passing), snapshot 1 min 38 s, 3,245,998,080 bytes; WAF: `install.sh` 21 min
53 s (exit 0, `nginx -t` passing), snapshot 2 min 24 s, 4,841,275,392 bytes;
each `min_disk` 30 GB. Glance took both with no image deleted, and each
builder was deleted after its snapshot was `active`.

The same evening `cr-waf-bake17` and `cr-infra-bake12` were baked the same
way from `dev` with the log path that carries a 4 MiB audit record
(rsyslog `maxMessageSize` 4m on both, the infra's relays to the collector
over TCP; DECISIONS 2026-12-12). ssh answered 66-69 s after the create.
infra: `install.sh` 3 min 7 s (exit 0), snapshot 1 min 34 s, 3,086,155,776
bytes; WAF: `install.sh` 21 min 7 s (exit 0), snapshot 2 min 24 s,
4,832,100,352 bytes; each `min_disk` 30 GB.

On 2026-12-14 (UTC+9) `cr-kali-bake13`, `cr-waf-bake18` and
`cr-infra-bake13` were baked from `dev` with the boxes' notices of
user-orders #210 (above) and the edge record, at once, on `cr-dev` with the
group `cr-bake`, reached directly from the development VM, with no range
standing: kali on an `m1.medium` builder from `cr-kali-base`, the WAF and
infra on `dba.small` builders from `ubuntu-24.04`. All three found a host at
the first try; ssh answered about 2.5 min after the create for the WAF and
infra, 8.5 min for kali. infra: `install.sh` 3 min 21 s (exit 0, `nginx -t`
passing), snapshot 1 min 30 s, 3,081,633,792 bytes; WAF: `install.sh` 21 min
50 s (exit 0, `nginx -t` passing), snapshot 2 min 45 s, 4,786,159,616 bytes;
kali: `install.sh` 35 min 50 s (exit 0), snapshot 8 min 53 s, 12,981,698,560
bytes; each `min_disk` 30 GB. Glance took all three with no image deleted,
and each builder was deleted after its snapshot was `active`.

On 2026-12-15 (UTC+9) `cr-kali-bake14`, `cr-waf-bake19` and `cr-infra-bake14`
were baked from `dev` with every forwarding action of the three roles' rsyslog
files on its own queue with endless retry (user-orders #216), the same way
and at once: kali on an `m1.medium` builder from `cr-kali-base`, the WAF and
infra on `dba.small` builders from `ubuntu-24.04`, on `cr-dev` with `cr-bake`.
The unused `cr-kali-bake10` was deleted first for Glance room. ssh answered
about 1.3 min after the create for the WAF and infra, 9 min for kali. infra:
`install.sh` 3 min 55 s (exit 0), snapshot 1 min 48 s, 3,367,567,360 bytes;
WAF: `install.sh` 22 min 8 s (exit 0), snapshot 3 min 3 s, 4,870,504,448
bytes; kali: `install.sh` 36 min 46 s (exit 0), snapshot 9 min 21 s,
12,977,504,256 bytes; each `min_disk` 30 GB. Each builder was deleted after
its snapshot was `active`.

On 2026-12-20 (UTC+9) `cr-kali-bake15`, `cr-waf-bake20` and `cr-infra-bake16`
were baked from `dev` with the first-boot updates done and the units a slot's
boot ran for nobody masked (`first_boot_updates_done`, `idle_units_masked`;
user-orders #226), the same way and at once, with no range standing and no
image deleted. ssh answered 74-81 s after the create for the WAF and infra,
10 min for kali. infra: `install.sh` 4 min 23 s (exit 0), snapshot 1 min 44 s,
3,101,163,520 bytes; WAF: `install.sh` 23 min 8 s (exit 0), snapshot 3 min 5 s,
4,837,605,376 bytes; kali: `install.sh` 37 min 49 s (exit 0), snapshot 9 min
23 s, 12,994,019,328 bytes; each `min_disk` 30 GB. Before each snapshot
`systemd-analyze condition 'ConditionNeedsUpdate=/etc'` and `=/var` printed
`Conditions failed.` and every unit of `IDLE_AT_BOOT` was `masked`. The first
range on them took 699.6 s (kali's 13 GB image copied to com01), the next six
135.5-153.4 s. Each builder was deleted after its snapshot was `active`.

On 2026-12-20 (UTC+9) `cr-waf-bake21` and `cr-infra-bake17` were baked from
`r226-kali` (the WAF and infra recipe of user-orders #226: unused packages
purged, a trimmed cloud-init in one process, the kernel booted quietly without
the initramfs) and `cr-kali-bake16` from the same branch with kali's part of it
and the command record of user-orders #241, the same way and at once, with no
range standing; `cr-kali-bake14`, `cr-waf-bake19` and `cr-infra-bake15` were
deleted after the new images went live. ssh answered 62-67 s after the create
for the WAF and infra, 352 s for kali. infra: `install.sh` 4 min 42 s (exit 0),
snapshot 1 min 34 s, 3,125,739,520 bytes; WAF: `install.sh` 23 min 43 s
(exit 0), snapshot 3 min 4 s, 4,836,556,800 bytes; kali: `install.sh` 42 min
5 s (exit 0), snapshot 9 min 53 s, 12,993,167,360 bytes; each `min_disk`
30 GB. Before each snapshot GRUB's environment was empty and both
`ConditionNeedsUpdate` checks printed `Conditions failed.`; kali's
`/boot/config-7.2.15+kali-cloud-amd64` holds `CONFIG_VIRTIO_BLK=m`. The first
range on the new WAF and infra took 305.1 s, the first with the new kali
452.6 s (its 13 GB copy to com01); the next four 144.5, 131.9, 135.7 and
130.7 s.

On 2026-12-21 (UTC+9) `bin/bake` baked three kali images from `loop4-c7`, one
after another, from `cr-kali-base` on `m1.medium` with no range standing
(candidate 7 of the press-time loop, DECISIONS 2026-12-21 "Kali's dhcpcd takes
its lease at once"); `cr-kali-bake15` was deleted for room before the first.
`cr-kali-bake17` added dhcpcd's `nodelay` and `noarp`; `cr-kali-bake18` also
removed the dhcpcd leases at the seal, and its ranges still booted with the
builder's lease; `cr-kali-bake19` holds `nodelay`, `noarp` and `reboot 0` from
`deploy/roles/kali/dhcpcd-boot-time.conf`, and the range runs it since 16:51
UTC+9. ssh and cloud-init answered 320-323 s after the create; `install.sh`
took 2140, 2095 and 2063 s (exit 0), the checks 18, 19 and 19 lines, all `ok`,
the snapshot 551, 546 and 558 s, 12,976,783,360, 12,954,959,872 and
12,993,167,360 bytes, each `min_disk` 30 GB. The first range on each took
440.6, 452.6 and 423.3 s (its 13 GB copy to com01). `cr-kali-bake17` and
`cr-kali-bake18` were deleted after the range went back to `cr-kali-bake16`,
which stays in Glance.

On 2026-12-21 (UTC+9) `bin/bake kali cr-kali-bake20` baked from `cr-kali-base`
on `m1.medium` (candidate 1 of the press-time loop, DECISIONS 2026-12-21 "The
first range on a new role image no longer copies it to com01"): ssh and
cloud-init answered after 323 s, `install.sh` took 2164 s (exit 0), the 19
checks were `ok`. Its snapshot was still `queued` 1913 s after it started, with
the builder's task state back to none and nothing uploaded, and `bin/bake` kept
the builder. The queued image was deleted and the kept builder snapshotted
again by hand (`openstack server image create --name cr-kali-bake20
bake-cr-kali-bake20`), `active` 435 s later, 13,000,245,248 bytes. The range ran
it from 20:10 to 20:35 UTC+9 for four presses, then went back to
`cr-kali-bake19`; `cr-kali-bake20` is deleted, and `cr-kali-bake16` and
`cr-kali-bake19` stay in Glance.

On 2026-12-21 (UTC+9) `bin/bake infra` baked `cr-infra-bake18` and
`cr-infra-bake19` from `ubuntu-24.04` on `dba.small` at once (candidate 2 of
the fifth press-time loop, DECISIONS 2026-12-21 "Not kept: the infra image
reads its boot disk ahead in 4 MiB"): the first without a change, `install.sh`
271 s, 34 checks `ok`, snapshot 103 s, 3,146,842,112 bytes; the second with
the 4 MiB read-ahead rule, 313 s, 35 checks, 82 s, 3,149,135,872 bytes. Both
hold the same 626 packages as `cr-infra-bake17`. The range ran them from 21:13
to 22:13 UTC+9, then went back to `cr-infra-bake17`; both are deleted, and
`cr-infra-bake16` and `cr-infra-bake17` stay in Glance.

### 3.7 The side split's rebake (infra and WAF)

The side split changes two role images; kali and target are unchanged. Until
both are baked and named in `compute.images`, a range runs the old edge and
WAF: the WAF's error log is not shipped, so no origin is ever spent, a spent
origin is not dropped at the edge, and the rule test has no scratch CRS instance or `analyst` account to
reach. The procedure was the bake by hand §3.6 described then (today
`bin/bake`), once per role, under new names. **(this cloud)** Both were baked
on 2026-11-23 (§3.6), and the checks below ran on one slot of that range and
passed, with the exception noted at each.

| Role | New name | What changed in `deploy/roles/<role>/` |
|---|---|---|
| `infra` | `cr-infra-bake2` | `edge.nft` declares the sets `pool` and `spent` (`type ipv4_addr`) and drops `ip saddr @spent` and then `ip saddr != @pool` from `wan` before the established accept, so an open keep-alive or sqlmap connection of a spent origin stops too and an address the platform never put in `pool` reaches nothing; `sandbox/edge.py` adds the addresses after each `slot-boot` load and flushes a spent origin's conntrack entries (package `conntrack`). `tcpdump` for `sandbox.suricata.capture` (probe recording), `/var/lib/cr-ruletest` (0700) for `sandbox.suricata.offline_test`, which runs the same pinned image and `/etc/suricata/suricata.yaml` with `-r` and reads the scratch `eve.json`, never `/var/log/suricata`. `log-relay.conf` relays the WAF's `nginx-access` lines instead of `nginx`, and its `nginx-error` lines (shown in Kibana) |
| `waf` | `cr-waf-bake3` (**(this cloud)**; `cr-waf-bake2` is taken) | `sites.conf` (then named `board.com.conf`) writes every request to `/var/log/nginx/access.json` as JSON (`time`, `client_ip`, `vhost`, `request`, `status`, `refused` from the one `$refused` map of 400 and 403, `request_id` from `X-Request-ID` when it has a marker's shape and empty otherwise, so a padded or repeated header cannot push the line past the shipper's 64 KiB), and `log-shipper.conf` ships it under Tag `nginx-access` in place of `refused.log`. `board.com.conf` also writes `error_log /var/log/nginx/error.log warn;`, which `log-shipper.conf` ships under Tag `nginx-error`, and includes the defence files `/etc/nginx/defence/http.conf` (at `http` level), `board.com.conf` and `corp.com.conf` (in each `server`). `install.sh` creates those three, `crs-setup.conf` (from the example), REQUEST-900 and RESPONSE-999 when absent. `probe.conf` and `probe-upstream.py` for `sandbox.crs.scratch_check` and `scratch_test`. `analyst.sh` creates the defence player's account and makes those six defence files analyst:analyst 0664 in root:analyst 1775 directories (2026-12-06; before, root:analyst 0664 files in root directories, where `sed -i` failed; since `cr-waf-bake12` the defence files are five, `server.conf` in place of the two site files) |

`pool` holds a round's attack origins (filled when
the round starts) or, for a probe allocation, the origin it wears (admitted before
each case); every other address from `wan` is dropped, so a learner with sudo
on kali cannot send from an unused origin-subnet address. On a fresh slot the
set is empty and kali reaches nothing on the target. Each round start empties
both sets before it fills them
(`sandbox.edge.restart`), so an allocation's next round does not inherit the last
round's spent origins. The round's end empties both sets again, so
between rounds nothing from kali reaches the target, a process the learner
left running there included.

**The `analyst` account** (`deploy/roles/waf/analyst.sh`), which the defence
player's terminal and its jump grant log in as (when the round ends and the
grant is revoked, `sandbox.jump.end_account` clears its crontab and `at` jobs,
disables its linger, ends its logind sessions and kills its processes):

- can: log in by the per-player key `sandbox/jump.py` writes into its
  `authorized_keys` (bash, password field `*`); read `/etc/nginx` (the vhosts,
  `modsecurity.conf`, the CRS tree) and, through group `adm`,
  `/var/log/nginx` and `/var/log/modsecurity`; write the five defence files
  (analyst:analyst 0664): `crs-setup.conf`, REQUEST-900 and RESPONSE-999 under
  `/etc/nginx/modsecurity/crs`, and `/etc/nginx/defence/http.conf` and
  `server.conf`, in place or with `sed -i`, since their
  three directories are root:analyst 1775 (the sticky bit keeps the root-owned
  CRS files there out of reach, and the CRS rules load by name, so a new
  `.conf` beside the exclusion files loads nowhere); run `sudo nginx -t`, `sudo nginx -T`,
  `sudo nginx -s reload` and `sudo systemctl reload nginx` and nothing else
  as root, where `nginx` is the wrapper `/usr/local/sbin/nginx`
  (`deploy/roles/waf/nginx`, first on sudo's `secure_path`) and `systemctl
  reload nginx` calls the same wrapper through the drop-in
  `nginx.service.d/reload-snapshot.conf`; reach loopback on the WAF;
- cannot: write any other file under `/etc/nginx`, `/var/log/nginx`,
  `/var/log/modsecurity`, `/etc/rsyslog.conf`, `/etc/rsyslog.d` or
  `/usr/local/share/slot` (no group it is in may write there; the bake
  removes any such group write bit), so the measurement config
  (`log_format`, `access_log`, the shipper) stays the platform's; read
  `/var/lib/cr-crstest` (0700); write `/var/lib/cr-reloaded` (root 0700),
  where the wrapper's `-s reload`, `-t` and `-T` copy the five files without
  following a link (a link is refused), install the copies over the live
  paths as root-only files, refuse them when they set the platform's logging
  or include a file; on `-s reload`, when `http.conf` or `server.conf` holds
  a `limit_req` or `limit_req_zone` and their hash is not on the platform's
  own list in `/var/lib/cr-reloaded/waf.passed`, it asks the platform through
  `waf.request` and a `waf-floor` notice, and reads the answer once from the
  pipe `waf.answer` within 60 s, only whether every `limit_req`
  keeps the wargame's floor, and refuses the reload naming that floor when
  one is below it (DECISIONS 2026-12-06: the `limit_req` floor is the one
  refusal for what the files would block);
  it runs `nginx -t`, reloads, waits for a new worker, writes the reload time
  (`at`) and then gives the files back to `analyst:analyst 0664` (a save
  during the reload is refused); forward ports or sockets over its ssh login
  (`/etc/ssh/sshd_config.d/60-analyst.conf`); or send anything past loopback:
  `/etc/nftables.conf`, loaded by `nftables.service`, accepts a process of
  `analyst` on `oif "lo"` and drops every other packet it sends
  (`meta skuid analyst drop`).

The defence posture changes through those files from the terminal only, and
a reload goes live without waiting for a test of the benign cases: the
platform replays them against it in the background after it is live
(DECISIONS 2026-12-06); a reload done in the terminal is recorded when its `waf-reload`
notice reaches the platform, from that snapshot rather than the live files, so an edit
made after the reload is neither recorded nor undone.

**After the bakes**, name `compute.images.infra: cr-infra-bake2` and
`compute.images.waf: cr-waf-bake3` in `cloud.yaml` and run `bin/cloud up
--replace` (§7): every stack no allocation holds is stale and is rebuilt. Then,
on one slot, the spec's checks for this step, as they ran on 2026-11-23, when
the site files were `board.conf` and `corp.conf` and a reload needed a passed
rule test (`POST defence/waf/test/` and `POST defence/ids/rules/test/` are
gone since 2026-12-06; since `cr-waf-bake12` the one site file is
`server.conf`):

```bash
sudo nft list set ip edge spent                    # on the infra: the set exists, empty until an origin is spent
sudo nft list set ip edge pool                     # on the infra during a round: its attack origins
sudo tail -1 /var/log/nginx/access.json            # on the WAF after one request: request_id is the X-Request-ID
```

- a request's access line reaches Elasticsearch as module `nginx_access` with
  its `request_id`, and a 200 makes no Detection (`GET defence/alerts/`);
- a WAF rule test (`POST defence/waf/test/`) returns, for one case, whether it
  alerted and whether the WAF refused it, and the live audit log's line count is unchanged; it passes only once the
  wargame's probes are recorded (below): before that every benign case lists
  in `untested_benign`, so this check and the reload checks that need a
  passed test come after the recordings;
- an IDS rule test (`POST defence/ids/rules/test/`) leaves
  `/var/log/suricata/eve.json` unchanged;
- as `analyst`, `touch /etc/nginx/x` and `curl http://<the infra's address>/`
  fail, while `echo >> /etc/nginx/defence/board.conf`, `sudo nginx -t`
  and `curl http://127.0.0.1/` succeed and `sudo nginx -T` prints the
  configuration; `sudo nginx -s reload` of that edit prints that the files
  match no rule test that passed and loads nothing, and succeeds once
  `POST defence/waf/test/` with the same file passed;
- a defender `deny <the worn origin>;` in `/etc/nginx/defence/board.conf`,
  tested and reloaded, leaves an `access forbidden by rule` line that reaches
  Elasticsearch as module `nginx_error` and spends that origin
  (`X-Origins-Left` on the next attack answer is one lower); not run by hand
  on 2026-11-23, `test/test_origin_spend.py` passed in the acceptance run
  (since 2026-12-22 `test/test_reload_mistakes.py` holds the spent origin);
- as `analyst`, `nohup sleep 9999 &` and a crontab line are gone once the
  round ends (`pgrep -u analyst` and `sudo crontab -l -u analyst` on the WAF
  show nothing);
- on kali, `sudo iptables -t nat -F ORIGIN-SNAT`, then `sudo ip addr add <an
  unused origin-subnet address> dev <its internet NIC>` and `curl --noproxy
  '*' --interface <that address> http://board.com/` time out, while the API's
  requests still answer. Flush first: `set-origin` rewrites every packet
  leaving that NIC to the worn origin, so without the flush the curl leaves
  from the worn origin and answers 200 (the WAF logs the worn origin as its
  `client_ip`);
- a closed round's `/vm-terminal/<side>/<round>/ws` answers `409` with code
  `round_closed`, not 500;
- after a round ends, `sudo nft list set ip edge pool` on the infra is empty
  and a `curl http://board.com/` left running on kali times out;
- on kali, `curl -H "X-Request-ID: $(printf 'a%.0s' $(seq 200))"
  http://board.com/` leaves an access line whose `request_id` is empty and
  whose `client_ip` is the worn origin.

**Probe recordings** come from the wargame check (`POST /api/staff/wargames/<id>/check/`,
`staff_wargame_check`): it builds a range of its own from the wargame's latest version, sends every
benign and attack request, and writes the recordings to `CR_PROBES` (`/data/probes/<id>/v<version>/` in
`compose.yaml`, on the `platformdata` volume), where a round of that version replays them. `bin/cloud up`
and `--refresh` start the check of the examples they import, and of an example that holds no passed version,
and wait for it; `up` checks before it fills the pool, which keeps no range of a wargame with no passed
version. `bin/backup` archives `/data/probes` beside the store and restores it after the store. Each check's end
deletes the wargame's other folders there (`probes_trimmed` in `platform/training/content/wargames.py`): it keeps
the version just checked, the last two that passed (a check run again on the newest can fail, and learners then get
the one before it) and every version a round not judged yet names.

### 3.8 Benign traffic moves to the infra (infra and kali rebake)

The customers program (`deploy/roles/infra/customers.py`, then `users.py`) and the benign cases no
longer run on kali. Until the infra is rebaked, a range has no customers:
the platform starts `cr-customers.service` on the infra and the old image
has no such unit, so starting the customers fails and the round records the
error in `Round.traffic`.

| Role | What changed in `deploy/roles/<role>/` |
|---|---|
| `infra` | `install.sh` creates the system account `cr-users` and `/var/lib/cr-users`, installs `customers.py` (`users.py` in images baked before 2026-11-28) into `/usr/local/lib/cr-users/` and the unit `cr-customers.service` (not enabled; the platform starts it with a round's plan and stops it at the round's end), and installs `python3` and `curl`. `slot-boot` puts the slot's customer addresses (`CUSTOMERS` in `/etc/slot.env`) on a dummy link `customers` as /32s and points the sites (`SITES`) at the WAF's front in `/etc/hosts` |
| `kali` | nothing in its role files; it stands on one address per origin now, which comes from `/etc/slot.env`, not the image. It is rebaked with the infra so both images come from the same tree |

The customers leave the infra's DMZ port, which already allows every source
address (the pair `0.0.0.0/0`, since it routes), and reach the WAF's front
directly; the WAF answers through its default route, the infra. No Heat
change: no network path is new. The customer addresses are not in the
edge's `pool`, so kali cannot send from them.

After the bakes, name both in `compute.images` and run `bin/cloud up
--replace`. Checks on one slot (passed on 2026-11-23 with `cr-infra-bake2` and
`cr-kali-bake2`):

```bash
ip -4 addr show dev customers                      # on the infra: the slot's customer addresses as /32s
getent hosts w1.range.fsl.aps.or.kr                # on the infra: the WAF's front
sudo systemctl status cr-customers.service         # on the infra during a round: active
sudo tail -1 /var/log/nginx/access.json            # on the WAF: a customer's client_ip and request_id
```

### 3.9 A random board secret per round (target rebake)

Retired on 2026-12-09 with the target role image: the platform sets no password
and reads no board route; w1's own `/opt/range/reset` puts the customers' seed
passwords back and prints every account's hash (`docs/ARCHITECTURE.md`, judge
files). What follows is the record of that change.

A round's start runs `python manage.py set_passwords` in the board
container (the `rotate` command of the secret in w1's objectives file
of the time, since deleted) before it reads the baseline. The command reads a JSON map of
username to password on stdin: the customers' accounts (`accounts` in
w1's customer traffic file, deleted on 2026-12-09) get the password the platform generated for
the round and put in the customers' plan; every other account, `admin`
among them, gets a random one nobody is told. The command is in the
`cr-board` image, which the target image pulls at its bake, so until
`cr-target` is baked again at a commit whose `cr-board` has it, every round
start fails with `ground_truth_unavailable`. After the bake, name it in
`compute.images` (and `compute.target_tag`) and run `bin/cloud up --replace`.
Check on one slot: two rounds in a row read different hashes for every
account, and the customers' log-ins still answer 302. **(this cloud)**
`cr-target-bake2` (2026-11-23): not run by hand; `test/test_board_loot.py`
passed in the acceptance run.

### 3.10 The IDS analyst account (infra rebake)

The defence player edits Suricata rules on the sensor (`docs/DECISIONS.md`,
2026-11-22); the IDS rule API is gone. Until the infra is rebaked, the
infra has no `analyst` account, so `GET defence/ids/terminal/` grants a key
the box refuses, the IDS terminal does not open, and the IDS rules stay the
round's posture for the whole round.

| Role | What changed in `deploy/roles/<role>/` |
|---|---|
| `infra` | `analyst.sh` creates `analyst` (bash, password field `*`, group `adm`) and gives it `local.rules` through an ACL (`u:analyst:rw`; package `acl`), because the sensor container's start chowns `/var/lib/suricata` to its own user, which keeps an ACL but not a group. `sudo` allows only `/usr/local/bin/suricata -T` (the new wrapper `suricata`, which runs `suricata -T` in the `sensor` container) and `/usr/local/bin/suricatasc -c reload-rules`; that wrapper copies the rule file into `/var/lib/cr-reloaded/ids`, installs the copy over the live path as a root-only file (the analyst's ACL comes back after the reload), and writes the reload time after a reply of `"return": "OK"`, and `/var/lib/cr-reloaded` is root 0700. `/etc/suricata`, `/var/lib/suricata`, `/var/log/suricata`, `/etc/rsyslog.conf` and `/etc/rsyslog.d` keep no group or other write bit; `/usr/local/share/slot` (`edge.nft`, the log relay) and `/var/lib/cr-ruletest` are root 0700; the customers' home and program folder are `cr-users` 0750. The ssh `Match User analyst` block is the WAF's. The nft fence (`/etc/nftables.conf`) is narrower than the WAF's: it accepts the account's packets on `oif "lo"` only to `127.0.0.0/8` and `::1`, because the infra's log relay listens on the host's own address (`imtcp` on 514) and forwards what it hears as WAF logs, and a packet to the host's own address also leaves on `lo`. That file holds only the `inet analyst` table, so `nftables.service` is now enabled and leaves the `edge` table `slot-boot` loads alone |

One infra bake from the current tree, `cr-infra-bake2` (§3.7), carries
§3.7, §3.8 and this section; name it in `compute.images.infra` and run
`bin/cloud up --replace`. Checks on one slot (2026-11-23: all passed; the
`config: logging` refusal, the `access_log off` write during a reload and the
reboot were first run by hand on slot 3 on 2026-11-30 and passed, the WAF one
with the files' hash added to `waf.passed` first, since an untested reload is
refused before the write lands):

- as `analyst` on the infra, `sudo -l` lists only the two commands;
  `echo >> /var/lib/suricata/rules/local.rules`, `sudo suricata -T`,
  `sudo suricatasc -c reload-rules` and `tail /var/log/suricata/eve.json`
  succeed; `touch /etc/suricata/x`, `cat /usr/local/share/slot/edge.nft`,
  `ls /var/lib/cr-users`, `docker ps`, `nft list ruleset`,
  `curl http://<the WAF's front>/` and
  `logger -T -n <the infra's log server address> -P 514 -t modsecurity x` fail;
- `getfacl /var/lib/suricata/rules/local.rules` still names `user:analyst:rw-`
  after `sudo systemctl restart sensor.service`;
- a rule added in the IDS terminal and reloaded is the next IDS version with
  `source: terminal` on the next API request (`GET defence/ids/rules/versions/`;
  since 2026-12-06 no passed test is asked, the check list above predates it); a
  rule with `config: logging disable, type tx, scope tx;` is refused by the
  reload before it loads, also when it is continued over lines with a
  backslash; `sudo ls /var/lib/cr-reloaded/ids/var/lib/suricata/rules`
  shows the copy after a reload and `ls /var/lib/cr-reloaded` fails as
  `analyst`; a file edited after a reload and before the next request is
  left as it is, and the version holds what was reloaded;
  `getfacl` names `user:analyst:rw-` again after a reload; on the WAF,
  `(sleep 1; echo 'access_log off;' >> /etc/nginx/defence/http.conf) &
  sudo nginx -s reload` has the write refused during `nginx -t`;
- `sudo nft list table ip edge` still lists `pool` and `spent` after a
  reboot of the infra.

### 3.11 Customers replay the benign requests (infra rebake)

Since 2026-12-09 (`docs/DECISIONS.md`) the platform hands the customers'
program a plan built from the round's benign requests, on every wargame that
lists some (w1 and w2). The program on the infra role reads it generically:
a request that names a prefetch page fetches it first and fills the request
from the pattern's groups. Until the infra is rebaked, the old program sends
each request's path without its query and a form with its placeholders
unfilled, which the site refuses itself; no mistake is counted for those,
since the site, not the WAF, refuses them.

| Role | What changed in `deploy/roles/<role>/` |
|---|---|
| `infra` | `customers.py` only: no board code (the CSRF token search, Django's refusal pages); a step with a `pattern` is a prefetch whose answer (headers and page) is matched, `{nonce}` taking the first group and each named group its name; a request step carries `params`, `form`, `json` or `body`, the case's headers (which win over the browser's) and its `timeout`; a redirect is followed with a GET; a record no longer carries `refused_by` |

One infra bake from a tree with this change, named in
`compute.images.infra`, then `bin/cloud up` (§5.2, steps 4 and 7). Checks on one slot,
one w1 round and one w2 round: `sudo tail /var/lib/cr-users/records.jsonl` on
the infra shows each benign case's name as `action`, a `prefetch` step before
each comment or registration, and 2xx or 3xx statuses for the requests that
follow it; the WAF access log shows the customer addresses on both sites.

## 4. cloud.yaml

`deploy/openstack/cloud.example.yaml` is committed. `bin/cloud init` writes
`deploy/openstack/cloud.yaml` (git ignores that file) from it, and on later runs
changes only the keys it owns, `cloud`, `network.external`,
`compute.base_image` and `compute.flavors.platform`, and writes `network.allowed`
(its value, or `[0.0.0.0/0]` when it has none), line by line, keeping every other
value and every comment. No secret goes in it, only the name of the clouds.yaml
entry that holds the password. `platform/sandbox/cloud_config.py` reads the
file. It refuses the file before touching anything and names every problem by
its dotted key. The problems it finds include an unknown key, a missing key,
overlapping CIDRs and an `identity` section or a password written into the file.

The identity is not in `cloud.yaml`. It is the entry of the standard
OpenStack client configuration, `~/.config/openstack/clouds.yaml`, that the
key `cloud` names (`fsl-range`); `init` writes it (§3.1). `bin/cloud` and
`bin/platform-rebuild` read `auth.auth_url`, `auth.username`, `auth.password`,
`auth.project_name`, `auth.user_domain_name`, `auth.project_domain_name`,
`region_name` and `interface` (`public` when absent) from it
(`cloud_config.signed_in`), and stop before any change when the entry is missing,
saying to run `bin/cloud init`, or when one of them is, naming it. They need no
RC file and no `OS_*` variables: they drop every `OS_*` variable from their own
environment and run the openstack CLI with `OS_CLOUD=<entry>` and
`OS_CLIENT_CONFIG_FILE=<that file>`, so a sourced RC cannot override the entry.
`auth_url` is Keystone's base URL, `http://10.10.10.10:5000` in the example
(**(this cloud)** `http://10.0.0.10:5000`); a trailing `/v3` is dropped.
`user_domain_name` is the user's domain, by name (**(this cloud)** `fsl`); the
platform signs in with it. `interface` is the catalogue interface the CLI and
the platform call; the platform VM needs one it reaches, `public` here. The
password reaches the platform VM over ssh stdin, into
`/opt/cr/openstack-password` (mode 0600, owned by uid 10001, the platform
container's `cr`). Compose mounts that file read-only into the platform as the
secret `openstack_password` (`/run/secrets/openstack_password`), and the
platform reads it at start (§5.3). It is never on a command line, in a log or
in a container's environment.

| Key | Example | Used by |
|---|---|---|
| `cloud` | `fsl-range` | the clouds.yaml entry to sign in with |
| `network.external` | `provider` | the stack's router and floating IP |
| `network.address` | `""` (**(this cloud)** `192.168.2.247`) | optional; a floating IP the project already holds. The stack associates it and never releases it, so the address survives `bin/cloud down` and every rebuild. If empty, the stack allocates a new one (§5.1) |
| `network.dns` | `[8.8.8.8, 8.8.4.4]` | the platform network's DNS |
| `network.allowed` | `[0.0.0.0/0]` | optional; the source networks the group `cr-platform` takes ssh, 80 and 443, the Kali jump 2222, 8000 and the WireGuard ports udp 51820-51919 from, one rule per network and port. `init` writes the default. Keep the network `bin/cloud` runs from in it, or the rebuild cannot reach the VM over ssh. Without it, open to all |
| `network.platform`, `.mgmt` | `10.20.0.0/24`, `10.31.0.0/24` | The platform VM's network and the fabric's `cr-mgmt`, where every range VM has its control port. The ranges must be private and must not overlap. They must also stay outside Docker's default local address pools (172.17.0.0/16 to 172.31.0.0/16 and 192.168.0.0/16, moby `daemon/libnetwork/ipamutils/utils.go`), `compose.yaml`'s networks and the declared origins. A range stack's own LANs take their addresses from `deploy/range/topology.yaml`, the same in every stack (§6) |
| `compute.base_image` | `ubuntu-24.04` | the platform VM, and the builder of the Ubuntu role images (§3.6) |
| `compute.availability_zone` | `""` | the platform VM and every range VM; if empty, Nova chooses |
| `compute.flavors` | `platform`, and `kali`, `waf`, `infra`, `target` | §3.3. A range VM role left out takes `dba.small`; `CR_OPENSTACK_FLAVORS` |
| `compute.images` | `cr-<role>-bake1` for `kali`, `waf`, `infra` (**(this cloud)** see §3.6) | optional; each of those roles' Glance image, baked from `deploy/roles/<role>/` (§3.6); a role left out takes `cr-<role>-bake1`; a `target` entry is read and ignored, since the target boots the wargame's own image; `CR_OPENSTACK_IMAGES` |
| `compute.max_ranges` | `0` (**(this cloud)** `4`) | optional; the most range stacks standing at once; 0 reads it from Nova's limits, the instances left after the platform and other servers divided by 4 (§6.4); set it when the compute nodes place fewer ranges than the limits hold; `CR_OPENSTACK_MAX_RANGES` |
| `keys.key_name`, `keys.key_file` | `fsl-claude`, `~/.ssh/fsl_claude` | the Nova keypair the platform VM boots with (its `key_name`, §3.4), and that keypair's private key, for ssh to the VM |
| `keys.range` | `~/.ssh/fsl-platform` | the platform's range key, kept across rebuilds; every range VM takes it for the management user (§6) |
| `platform.stack`, `.repository`, `.ref` | `cr-platform`, this repo, `dev` | the stack, and the checkout it clones. `ref` (and `--ref`) is a branch, a tag or a full 40-digit commit; the command resolves it to one commit first and refuses when the repository gives none (§5.3) |
| `platform.public_url`, `.trusted_proxies` | `""`, `[]` | optional; the address learners browse to, and the proxies in front of the platform (§5.7) |
| `platform.jump_host` | `""` | optional; the name or address the WireGuard profile and the SSH config lead to for a learner who came by `public_url` (§5.7); a learner on any other address gets the address they browsed; `CR_JUMP_HOST` |
| `platform.bot_runs` | `5` | optional; how many bot runs play at once (§5.1.1) |
| `backups.keep` | `1` | optional; how many store backups `backups/` keeps after a rebuild or `down`, counting the new one (`bin/backup --keep`). Without it, one |

`network.estate`, `network.mtu`, `compute.slots` and `compute.flavors.range`,
which the range host used, are read and ignored, so a `cloud.yaml` written for
it still parses (§5.5).

Where each value goes:

- `bin/platform-rebuild` and `bin/cloud` run the openstack CLI with the
  clouds.yaml entry (`OS_CLOUD`, `OS_CLIENT_CONFIG_FILE`).
- They pass every Heat parameter from the file and the entry's identity
  (`Cloud.heat_parameters()`: `keystone`, `user`, `domain`, `region`,
  `interface` come from the entry).
- The template has no defaults. It writes the values into
  `/opt/cr/openstack.env` as `CR_OPENSTACK_*`.
- The platform reads those variables (`settings.py`). If one it needs is
  missing, it refuses and names the variable.

## 5. The platform VM

### 5.1 The Heat stack

`deploy/openstack/platform.yaml` creates:

- the network `cr-platform` (`network.platform`)
- a router to `network.external`
- the group `cr-platform`
- a port
- a floating IP
- a server from `compute.base_image`

The server's cloud-init does these steps:

1. Installs Docker, git, nodejs, chrony, certbot (§5.7) and its Cloudflare
   DNS plugin `python3-certbot-dns-cloudflare` (§5.8) from the Kakao mirror,
   up to ten tries (§2.6).
2. Sets Docker's MTU to the network's MTU.
3. Adds 4 GB of swap.
4. Clones `repository` into `/opt/cr` and checks out the commit `ref` was
   resolved to, so a push made meanwhile changes nothing.
5. Writes `/opt/cr/openstack.env`. It holds every cloud value except the
   password, among them `CR_OPENSTACK_MAX_RANGES`,
   `CR_OPENSTACK_IMAGES` and `CR_OPENSTACK_FLAVORS` (§4) and `CR_OPENSTACK_SSH_USER=ubuntu`, the range
   VMs' management user, and `CR_TOOL_IMAGE=cr-kali`, the attacker host the
   launcher runs tools on. It makes `/opt/cr/openstack-password` empty, mode 0600, owned by
   uid 10001; the hand-over fills it. It also makes `/opt/cr/bots-launcher-key`
   (32 random bytes, base64, mode 0600, uid 10001), the key the platform and the
   `bots` service share, `/opt/cr/claude-oauth-token` empty, mode 0600,
   uid 10001 (§5.1.1), and `/opt/cr/store-password` (32 random bytes, base64,
   mode 0640, uid 10001, gid 999), the store's password: the platform reads it
   as uid 10001 and the `postgres` image as its user 999.
6. Writes `/opt/cr/.env` with `CR_PUBLISH=<fixed IP>`,
   `CR_SYSLOG_PUBLISH=0.0.0.0`, `CR_PUBLIC_URL`, `CR_JUMP_HOST`,
   `CR_TRUSTED_PROXIES`, `CR_BOT_RUNS_MAX` and `CR_IMAGE_TAG` (the clone's
   commit), and fetches the GeoIP database (`bin/fetch-geoip`).
7. Enables `cr-platform.service`, which runs `docker compose pull` and
   `up -d`, and `cr-geoip.timer`, which runs `bin/fetch-geoip` as `ubuntu`
   once a week (`OnCalendar=weekly`, `Persistent=true`): it downloads a
   GeoLite2-City release only when the manifest's MD5 differs from the one it
   holds, and puts the new `.mmdb` in place with one rename. Elasticsearch
   watches `config/ingest-geoip` and reloads a changed `.mmdb` without a
   restart (`deploy/elastic/ingest-geoip/README.md`). A platform VM booted
   before 2026-11-30 gets the timer at its next `bin/cloud up --replace`.
   It moves Ubuntu's security updates to one nightly window: unattended-upgrades
   runs at 05:00 UTC+9 (the `OnCalendar=` of the `apt-daily-upgrade.timer`
   drop-in, the one place the time is written), refreshes the package lists
   right before it, masks `apt-daily.timer`, and never reboots by itself
   (`Unattended-Upgrade::Automatic-Reboot "false"`); a pending reboot shows as
   `/var/run/reboot-required` (`docs/DECISIONS.md` 2026-12-10 "Platform VM
   updates run in a nightly window").
   It enables `cr-backup.timer`, which runs `cr-backup.service` at 04:00
   UTC+9 (`Persistent=true`, so a night the VM was off is caught up at the
   next boot): as root with `UMask=0077`, `/usr/bin/python3
   /opt/cr/bin/backup --into /var/backups/cr --keep 14` with
   `CR_CERTIFICATES_EXEC="bash -s"`, the same store, probes, keys and
   certificates archives the dev host takes over ssh, kept in a directory only root reads,
   the newest 14 (`docs/DECISIONS.md` 2026-12-15 "The platform VM dumps its
   store every night"). A platform VM booted before 2026-12-15 gets the timer
   at its next `bin/cloud up --replace`.
   Every service in `compose.yaml` carries `restart: unless-stopped`: the
   daemon starts again a container that exits and, after a boot or a daemon
   restart, starts them itself before `cr-platform.service` does, in no
   `depends_on` order. The daemon does not start one stopped by hand
   (`docker compose stop`), but `cr-platform.service`'s `compose up -d` at the
   next boot or daemon restart does. The platform's container exits when
   `migrate` fails, so it starts again until PostgreSQL answers, and it
   starts its sweep and waitress once `set_up_elasticsearch` is done or has
   given up (five minutes when Elasticsearch refuses, up to 30 when it never
   answers), so it waits for Elasticsearch without ending the container
   (`docs/DECISIONS.md` 2026-12-22, wave 8a).
8. Installs uv from its GitHub release tarball, pinned to one version and
   checked against that tarball's SHA-256, into `/usr/local/bin/uv` [U2].
9. Makes `/opt/cr/.venv` in the background (the unit `cr-venv`):
   `uv sync --frozen --project /opt/cr --python /usr/bin/python3`, from the
   checkout's `uv.lock`.

When `network.address` is set, `bin/platform-rebuild` does this before it
deletes anything:

1. It looks the floating IP up by address (`openstack floating ip list
   --floating-ip-address`).
2. It refuses to go on if the project holds no such floating IP.
3. It passes the floating IP's id as `floating_ip_id`.

The stack then makes no `OS::Neutron::FloatingIP` and does not associate the
reserved address either: `bin/platform-rebuild` sets it on the new stack's
port once the stack is made, and back on the old VM's port when the hand-over
fails (§5.3, steps 4 and 5). Deleting the stack therefore leaves the address
in the project. A stack made before 2026-12-01 associated the address itself,
and its delete takes it off whatever port holds it (§5.3, step 11).

Neutron's default policy lets only an admin choose the address, so the floating
IP is created once, as admin. **(this cloud)** `openstack floating ip create
--project fsl-range --floating-ip-address 192.168.2.247 provider`.

`CR_PUBLISH` is the VM's fixed IP. Port 8000 therefore listens on that address,
not on loopback, and the floating IP NATs to it. Setting `CR_PUBLISH=0.0.0.0` on
a VM is an environment error (DECISIONS 2026-10-10).

The password stays out of Heat and out of user data. Nova's metadata service
answers inside the containers on the VM, so anything in user data can be read
there.

#### 5.1.1 The `bots` service

`compose.yaml` runs a second service beside `platform`: `bots`
(image `cr-bots`, `python -m bots.launcher`). It asks the platform over the
compose network `bots` (`http://platform:8000`) with the launcher key, in a
claim the platform holds until a run is queued, claims each queued bot run
and starts one relay and one Claude Code child per run;
`bots/README.md` has the rest. It needs no port of its own, no OpenStack
credential and no route to the range beyond the player's terminal grant, which
reaches kali, the WAF and the sensor host through the jump on 2222 like a
human's.

The Claude Code credential is the one value an operator writes by hand:
`claude setup-token` makes it on any PC with a browser ("a one-year OAuth
token", code.claude.com/docs/en/authentication; it needs a paid Claude plan and
prints the token once). It goes into `/opt/cr/claude-oauth-token` on the
platform VM (one line, written in place with `sudo sh -c 'cat > ...'`, so the
file keeps mode 0600 and uid 10001), then `docker compose restart bots`; the
steps are README "Agent 토큰". When it ends or is revoked, every round with a
launched bot ends as 상대 Agent 멈춤 at the bot's first turn, and `sudo docker
logs cr-bots` holds the reason (`failed <subtype>: ...`). With
the file empty the launcher claims nothing, so a round with a launched bot
stays with its runs queued. `bin/platform-rebuild` carries this file to the
new VM and recreates `bots` (§5.3, steps 2 and 7, since 2026-12-22); a VM
made where no platform stood starts with it empty. The token is the user's own login; every approved account may open a round
with a launched bot (DECISIONS 2026-12-03). How many bot runs play at once
(a bot round takes one run) is `platform.bot_runs` in `cloud.yaml` (5 in
`cloud.example.yaml`, 2 when left out, at most 8, the bot users of the bots
image): a rebuild and `up --refresh` write it
into `/opt/cr/.env` as `CR_BOT_RUNS_MAX` (DECISIONS 2026-12-06), which both the
`bots` and the `platform` service read: a bot round's start answers
`409 bot_runs_full` while those runs are held (DECISIONS 2026-12-15). **(this
cloud)** `bot_runs: 5`, a `claude setup-token` token of the user's.

The `bots` service calls the platform by its compose name, so the stack writes
`platform` into `DJANGO_ALLOWED_HOSTS` beside the loopback names and the
floating IP. A VM built before 2026-11-25 lacks it, and Django refuses every
claim with `DisallowedHost` (the launcher logs `claim answered 400 ... invalid`).

### 5.2 One command [one-click]

Run this on the controller node after `bin/cloud init` (§3). `uv run`
installs the clients (Target, above); the scripts find the `openstack` command
beside the Python they run under.

```bash
uv run bin/cloud up            # --replace to replace a standing platform; --cloud, --ref, --sideload as in §5.3
uv run bin/cloud up --refresh --ref <ref>   # move a standing platform to <ref> in place (below)
uv run bin/cloud down
```

`up --refresh` is the deploy of the review loop (DECISIONS 2026-12-02). On the
standing platform VM it pulls the ref's `cr-platform` and `cr-bots` images,
stops with nothing changed when a learner holds a range (below), moves
`/opt/cr` to the ref's commit (as `ubuntu`, the
way a sideload does), rewrites `CR_IMAGE_TAG`, `CR_PUBLIC_URL`, `CR_JUMP_HOST`,
`CR_TRUSTED_PROXIES` and `CR_BOT_RUNS_MAX` in `/opt/cr/.env` from the ref's
commit and `cloud.yaml`, and `CR_TURNSTILE_SITE_KEY` and `CR_TURNSTILE_SECRET`
in `/opt/cr/openstack.env` from `~/.cache/fsl-work/turnstile.txt` (§5.7;
it refuses when the platform holds both keys and that file does not give both), runs
`docker compose pull` (when a pull fails, it puts `/opt/cr`, those `.env`
lines and the two Turnstile lines back where they were and stops, and the
containers run on as they were), recreates `platform`, `bots` and `collector`,
runs `docker compose up -d --remove-orphans` for the rest (which removes the `cr-refill` container a checkout from before 2026-12-13 left), waits for `/api/auth/csrf/` and
prints the elapsed time. It keeps the store, the volumes and every file's
owner, and leaves the slot stacks alone. It refuses while the stack is busy or
a replace's two stacks stand, while an image of the ref's commit is not on
GHCR, and on a VM that never took its hand-over. A changed role image, range
flavor or `compute.max_ranges` goes by a plain `up` (steps 4
and 7 below); a changed `deploy/openstack/platform.yaml` or platform flavor
(`compute.flavors.platform`), and the deploy that goes to gate 2, need
`--replace` (DECISIONS 2026-12-08).

`up --refresh`, `up --replace`, `bin/platform-rebuild` and `down` sign in and
read `GET /api/staff/range/` before their first change (`stop_while_held` in
`bin/platform-rebuild`). While an allocation holds a slot, whoever opened it,
they print each slot, its wargame and its allocation, and stop; `--interrupt`
goes on over them. A refresh cuts the site for about a minute (on 2026-12-23
the containers were recreated from 06:35:06 to 06:35:43, and the launcher still
got no answer at 06:35:48) and restarts the launcher, which ends every round with a launched bot; a replace is out for
more than 10 minutes (§5.3). A platform that does not answer, or answers the
sign-in with a 5xx, is not asked again and the command goes on, since that is
when a replace is needed. A refused sign-in (`CR_ADMIN_PASSWORD` missing or
old) stops it like a held range, because then nothing is known.

The refresh's second `up -d` recreates any other service whose part of
`compose.yaml` changed, after the platform started, and Compose does not
restart a service when one it depends on is recreated. When that second
`up -d` recreated `postgres` or `elasticsearch`, the platform's startup
sweep, its Elasticsearch set-up and `vpn_relay` ran against the containers it
then replaced. The refresh does not print Compose's output;
on the VM, `sudo docker inspect -f '{{.Name}} {{.State.StartedAt}}'
cr-platform cr-postgres cr-elasticsearch` shows whether either started after
the platform. If one did, or the times cannot be read, restart the platform
once with no round running: `sudo docker compose -f /opt/cr/compose.yaml
restart platform`, which runs `migrate`, the set-up and the sweep again on
the new containers. What goes wrong when this is skipped was not checked
(DECISIONS 2026-12-22, wave 8a, "every compose service starts again by
itself").

Every line `bin/cloud` prints, its own and `bin/platform-rebuild`'s, starts
with the time in UTC+9 (`HH:MM:SS`), whatever the host's zone, so a run's log shows how long each step took.
It asks the platform's API every 5 s while it waits (`POLL`), and
`bin/platform-rebuild` tries ssh and `/api/auth/csrf/` every 2 s (`SSH_POLL`,
`API_POLL`).

`up` does these steps in order:

1. It refuses to run without a usable `cloud.yaml`.
2. It reads the stack's status. It refuses while the status is `*_IN_PROGRESS`.
3. If the stack is absent, it creates it. If the stack is `*_FAILED`, it deletes
   the stack (`--wait`) and creates it again.
   (`--replace` replaces a working stack through `bin/platform-rebuild`, below.)
4. It asks the VM over ssh whether it took its hand-over, whether or not the API
   answers, and then waits for the API. A container can answer before the
   password line is written, and a range build on it would fail. The hand-over
   is the step that gives a new VM the password, the range key and the store
   (§5.3). A VM never took it when `/opt/cr/openstack-password` is missing or
   empty. In that case `up` does the hand-over first. If the
   `cr-platform` container is stopped, `up` starts it first, because the key is
   written into that container. The redone hand-over keeps every other line of
   `openstack.env`, `CR_SIDELOADED` included. `up` without `--replace`
   refuses a `--sideload` on any standing VM before it asks the VM anything,
   because a sideload applies only to a new VM. Then, hand-over redone or not, it
   boots one server from each role image `compute.images` names
   (`cr-warm-<role>`, on that role's flavor and in
   `compute.availability_zone`, with no network and the `cr_image` property,
   so `DELETE leftovers/` removes one an interrupted run left, and an earlier
   run's are deleted first), waits until each is `ACTIVE` (asked every 10 s,
   at most 30 min), prints how long each took and deletes them. Nova copies an
   image from Glance into the compute node's image cache, and converts it to
   raw unless `force_raw_images` is off, at the first boot of that image on
   that node, and the cache manager removes it once no server on the node has
   used it for `[image_cache] remove_unused_original_minimum_age_seconds`
   (86400 s by default; com01's own value is not readable to a member). This
   step pays that copy before a learner's press does (DECISIONS 2026-12-21
   「The first range on a new role image no longer copies it to com01」). A
   server that goes to `ERROR`, or still builds after 30 min, stops `up`
   with Nova's fault before `openstack.env` changes, so the platform keeps the
   images it ran. Then it
   reads the range lines of `/opt/cr/openstack.env`,
   `CR_OPENSTACK_MAX_RANGES`, `CR_OPENSTACK_IMAGES` and
   `CR_OPENSTACK_FLAVORS`, and compares them with
   `compute.max_ranges`, `compute.images` and the range roles of
   `compute.flavors` in `cloud.yaml`. When they differ it writes them in
   place (the file keeps its other lines, its owner and mode 0600),
   recreates the `platform` container, which reads the file at
   start, and prints the lines it changed. Every other line of the file,
   the identity, `compute.availability_zone` and the subnets among them,
   stays what the VM's first boot wrote; a change there takes
   `up --replace`. `up --refresh` writes none of the four. Then it imports
   the example wargames (`wargames/w<n>/wargame.json`) into a store that
   holds no wargame version, live or deleted; when one import fails, it deletes again what this
   run imported, so the next `up` imports every example rather than finding
   a store that holds one and importing none.
5. It sends `POST fabric/`. It stops on drift (a resource that exists but
   differs from what the platform would create).
6. It sends `DELETE leftovers/`, which removes what the ranges before this one
   left in the project (§5.5), servers first, since a leftover server holds
   quota the range VMs need, and prints what it removed.
7. It sends `POST pool/`, which owes a refill to each wargame short of its
   ready count (set at `/staff`) and a delete to each free ready stack above it (§6,
   `sandbox/slot_builds.py`), and answers each slot's refill state. The platform
   carries each refill out on that slot's timer (`deadlines.follow_slot` in
   `platform/training/round/deadlines.py`): for a slot with no stack it
   creates `cr-slot-<n>` (§6); a stack that is stale, because what the
   platform renders now has another digest than the one it was created with
   (§6, §5.3), that failed, or that runs another wargame than the pool
   assigns its number, is built again while its wargame is short of its
   count and deleted otherwise. The refill waits for
   every node to report ready and then seeds the sensor with the baseline
   rules. A slot an allocation holds is not refilled; its stack is deleted when
   its allocation closes and built again only while its wargame is short of
   its count.
8. When a count is above 0, it sends `GET /api/staff/range/` every 5 s until
   every slot's refill reads `idle`, for up to 30 min (`SLOT_WAIT`); with
   every count at 0 it waits for nothing. A refill that reads `failed`
   stops `up`, which prints each slot's reason, for example a role image
   Glance does not hold active ("no active image ... in Glance") or a node
   whose boot failed; the next `up` owes that slot a refill again.

`down` does these steps:

1. It asks the VM over ssh whether a running `cr-platform` container or a store
   (the `cr_storedata` volume) exists.
2. If neither exists, as after a first boot that never started the platform,
   there is nothing to back up and no platform to ask. `down` then deletes the
   range stacks with the CLI (below), the servers of step 7 and the stack.
3. If ssh does not answer, or Docker does not, `down` cannot tell. It refuses and
   deletes nothing.
4. If a store file exists beside a stopped platform container, `down` starts the
   container, because the backup runs through `docker exec`. It refuses, and
   deletes nothing, when the container does not start.
5. It keeps the range key and backs up the store (`bin/backup --keep`,
   `backups.keep`).
6. It waits for the API. Then it runs `DELETE pool/`, which holds the pool
   empty so no fill builds a range again (§6.2), drops the owed
   refills and deletes every slot stack, waits until `GET pool/` lists no
   slot with a server (up to 30 min), because each range VM's control port
   holds `cr-mgmt`, and runs `DELETE fabric/`.
7. It deletes every server whose name starts with `cr-build-`, which carries the
   `cr_image` property and which has a port on this stack's own network (the
   stack's `network` resource): a builder the VM range of before may have left.
   Such a port would make the stack delete fail. Any other server with a port
   there, a `bake-<image>` builder of `bin/bake` included, makes `down` refuse
   at its start, before step 1, with nothing deleted.
8. It deletes the stack.

A `*_FAILED` stack has no platform to ask, and neither has step 2. For them,
`down` deletes the Heat stacks tagged `cr-range` with the openstack CLI
(`openstack stack delete --wait`), then those servers and the stack; the
fabric stays.

We ran `down` on 2026-10-11, on the VM range of before. It took 26 s. It left
no stack, builder, range network, port, router or range security group. It
kept the Glance images, the reserved floating IP, the `fsl-claude` keypair and
the `cr-build` group.

On 2026-10-20 a `down` beside a stopped container took 40 s and wrote a backup
of 430,080 bytes that passed `PRAGMA integrity_check`. An `up` after `down`
restores the newest backup that holds rows (§5.3).

On 2026-12-01 (UTC+9) `down` ran on the OpenStack range of four slot stacks
with no allocation open. It exited 0 in 2 min 39 s: the backup
`store-20261201T155159+0900.pgdump` (2,402,860 bytes, 35 tables in
`pg_restore --list`, 33 users, 3 rounds) 51 s after the start, `--keep 1` removed the older
dump, `DELETE pool/` and the slot stacks in 54 s, the platform stack in 24 s.
It left no stack and no server but `cr-dev`; no `cr-slot-*` or `cr-mgmt`
network, no `cr-platform` router, no `cr-reach`, `cr-mgmt`, `cr-senders`,
`cr-egress` or range LAN group and no `cr-platform` keypair (the fabric is
gone with them). It kept `cr-dev` with its network, router, group, volume and
floating IP 192.168.2.241, the `cr-bake` group, the `fsl-claude` and `dba-key`
keypairs, every Glance image, and the reserved floating IP 192.168.2.247,
which stood unassociated. The `up` after it stopped in 11 s because the
local `cloud.yaml` named a deleted branch in `platform.ref`; `up --ref dev`
then exited 0 in 21 min 46 s: the stack, the restore of that backup at
9 min 17 s (601 round records, as before the `down`), the API at 10 min 12 s,
the fabric and four slots on the images of `compute.images` ready at
21 min 46 s.

If a stack is not `*_FAILED` but its `address` output cannot be read, `up` and
`down` refuse and delete nothing.

### 5.3 Rebuild and delete — lossless

```bash
uv run bin/platform-rebuild    # --cloud PATH, --ref REF, --sideload NAME=TARBALL
```

This command replaces the platform VM without losing data. It does these steps:

1. It resolves `platform.ref` to one commit (`commit_of`: a `git fetch` of the
   branch, the tag or the full commit from `platform.repository`), and the
   image check, the new VM's checkout and its `CR_IMAGE_TAG` all use that
   commit. It refuses unless the two images the platform VM runs (`platform` and
   `bots`) are public on GHCR for the ref's commit, except the ones it
   sideloads. The wargames' app images that `images.yml` also publishes
   (`board`) are baked into the target image
   (`docs/WARGAME-GUIDE.md`) and not asked for. `images.yml` runs on a push to
   `dev` only; for another ref, start it by hand (`gh workflow run images.yml
   --ref <branch>`), which tags the images with that commit and leaves the
   `dev` tag alone. Once it knows which stack stands and its address, and
   while the old VM still serves, it boots each role image of
   `compute.images` once on Nova as `up` does (§5.2, step 4), and then stops
   if a range is held (§5.2).
2. It keeps the range key (`keys.range`), which it takes once from the running
   platform, and reads the jump host's key (`/data/jump/ssh_host_ed25519_key`
   and its `.pub`) and the slot VMs' host keys (`/data/ssh/known_hosts`) from
   the running container, so a learner's saved `known_hosts` still takes the
   jump and the platform does not trust the slots' keys anew, and the session
   secret (`/data/secret-key`), so a signed-in session survives. It reads the
   bots' Claude token (`/opt/cr/claude-oauth-token`) from the VM with `sudo
   cat`; an empty file carries nothing.
3. It backs up the store with `bin/backup`. If the old VM holds a store but its
   `cr-platform` container is stopped, it starts the container first. If the old
   VM has neither a running `cr-platform` container nor a store file, it says so,
   skips the backup and makes the range key if it is missing. If ssh to the old VM
   does not answer, it refuses; README "플랫폼 VM을 잃었을 때" has the way on.
4. Before the backup of step 3 it stops the old VM's `platform`, the one service that writes the store, so
   nothing is written after the dump (a checkout from before 2026-12-13 also ran `refill`, which a replace no
   longer stops: the VM runs no such checkout since the replace of 2026-12-16). Then
   it makes the new stack beside the old one, under the other of two names:
   `platform.stack` and `platform.stack` with `-b` added (`cr-platform`,
   `cr-platform-b`). `up`, `down` and the replace each find the one that
   stands, and refuse when both stand: a replace before did not finish. Keep
   the newer stack (`openstack stack list` shows when each was made) only if
   its VM took its hand-over (`sudo test -s /opt/cr/openstack-password` exits
   0 there): set the floating IP on its port and delete the older stack.
   Otherwise the older VM holds the store, whichever port the floating IP is
   on: point the floating IP back at the older VM's port, give it its
   `cr-platform.mgmt` port back, start its `platform`, then
   delete the newer stack (the commands are in `docs/TROUBLESHOOTING.md`, "A
   replace's give-back got a 504 from Nova", Recovery by hand). The template
   neither owns nor associates the reserved floating IP. If `stack create` fails, for
   example with `No valid host was found`, the command reads Heat's failed
   events, deletes the new stack, starts the old VM's `platform` again and
   stops with those events in its last lines; the old platform serves as
   before.
5. It detaches the old VM's `cr-platform.mgmt` port and moves the reserved
   floating IP to the new stack's port (`openstack floating ip unset --port`,
   then `set --port`). If a later step fails, or the command is stopped by
   `SIGTERM`, `SIGHUP` (a terminal that hung up; what it prints after that
   goes to `/dev/null`) or Ctrl-C, the command first prints that failure (its
   type and message), then gives the old VM its place back and
   does every step even when one before it fails: it moves the floating IP
   back; it attaches the port to the old VM again, up to three tries 30 s
   apart, and after a failed try (Nova's `os-interface` call can end in a
   504 while the attach still goes through) it counts the port as attached
   once `openstack port show -c device_id` names the old server; it starts
   the old server if Nova shows it `SHUTOFF` and waits until it answers ssh;
   it starts the old VM's `platform` again, or every service with
   `docker compose up -d` when the server had to be started; and it deletes
   the new stack. If any of these steps failed, the command stops with one
   error that names the first failure and each failed step with the command
   to run by hand (`docs/TROUBLESHOOTING.md`, "A replace's give-back got a
   504 from Nova"). A `SIGKILL`, or the host it runs on going down, gives
   nothing back, and the next run refuses because both stacks stand (step 4).
6. It waits for the new VM's cloud-init and refuses when `cr-platform.service`
   is not active, naming `cloud-init status --long` and
   `journalctl -u cr-platform`; nothing is stored on that VM yet, the old VM gets its address back (step 5), and
   `bin/cloud up --replace` makes it again.
7. It starts the `cr-platform` container on the new VM if it is stopped, then
   writes the kept key to `/data/ssh/id_ed25519` and the files read in step 2
   to the same paths through `docker exec`; the recreate at the end starts the
   jump's sshd on the kept key. It writes the token read in step 2 into
   `/opt/cr/claude-oauth-token`, which the new VM's cloud-init made (mode 0600,
   uid 10001), in place with `sudo sh -c 'cat > ...'`, so the file keeps its
   owner and mode; nothing under `/opt/cr` is chowned. The token goes over ssh
   on stdin and is never printed.
8. It restores the store with the service that opens it, `platform`, stopped
   (before 2026-12-13 `refill` opened it too and was stopped with it). On 2026-11-24 only `platform` was stopped: `cr-rebuild` (the refill container's old name)
   kept its WAL connection to the store the restore replaced, its lock on the
   file made every write of the new platform answer `database is locked`, and
   `bin/cloud up --replace` stopped at the first sign-in (500). A
   `store-<UTC+9 time>.pgdump` goes through `bin/backup`'s restore program into
   `cr-postgres` (one transaction: the schema is dropped, the archive loaded).
   The command prints what the restore writes, the row count of each table, to
   hold against the backup's own counts. The SQLite store of before 2026-11-25
   is no longer loaded: `load_sqlite_store` and `bin/backup --sqlite` were
   deleted on 2026-12-21 (user-orders #242), and a `db-*.sqlite3` in
   `backups/` is neither restored nor removed.
9. It writes the password into `/opt/cr/openstack-password` in place, so the
   file keeps mode 0600 and its owner. It drops a `CR_OPENSTACK_PASSWORD` line
   an older hand-over left in `/opt/cr/openstack.env` and writes the
   `CR_SIDELOADED` line there when the run sideloads; that file keeps every
   other line and mode 0600. It recreates the `platform` container, which
   reads the password file at start, and `bots` too when a token was carried,
   since the launcher reads the token only at start.
10. It waits for `/api/auth/csrf/`, which answers before anyone signs in.
11. It deletes the old stack, then sets the floating IP on the new stack's port
    again: a stack made before 2026-12-01 associated the address itself, and
    its delete takes it off whatever port holds it.

The password file marks a finished hand-over, so it is written after the store
is in place.

There may be no store to carry over: there may be no stack, the stack may have
failed, or the VM may hold none. The backup just taken may also hold no rows. In
these cases the command restores the newest backup by its stamp, a
`backups/store-<UTC+9 time>.pgdump` that holds rows, and names it. If there is none, the platform starts empty and says
so.

The jump host's keys and the session secret belong to the store: the learners
of that store saved the jump host's public key, and the secret signs the
sessions in it. So whenever a backup is restored they come from the
`keys-<the same stamp>.tar` beside it, also when the VM that stands has a pair
its first boot made. A key the archive lacks, and every key when there is no
archive, comes from that VM. The slot VMs' `known_hosts` belongs to the ranges
that stand, so the VM's own file is kept when it has one, and the archive's is
used when it has none. The range key comes from `keys.range` in every case.

The hand-over that `up` redoes (§5.2) restores the store and its keys the same
way when the VM holds no store, and when its PostgreSQL store holds no rows: a
new VM's first boot starts the platform, which makes an empty store and new
keys, so a replace whose hand-over was cut short leaves both there. `up` runs
`bin/backup` on that store first: a store that holds rows is backed up and
stays with the keys beside it on the VM, and an empty one, of which
`bin/backup` keeps nothing, is replaced by the newest backup that holds rows.
Move a backup you do not want restored out of `backups/` first: on
2026-11-23 the old VM held no store and the command chose the old tree's
store, taken by hand just before, which the new platform's schema does not
read.

Because the key is carried over, the fabric's `cr-platform` keypair stays valid.
You do not need to tear the range stacks down: no range VM has a port on the
platform stack's own network. Any other VM with a port and a floating IP on
that network stops the replace. On 2026-11-23 a development VM, `cr-dev`,
stood on `cr-platform`: `stack delete` removed the platform server, its port
and the group's rules, then failed with `Router interface for subnet ...
cannot be deleted, as it is required by one or more floating IPs`, and the
stack stayed `DELETE_FAILED` holding network, subnet, router and router
interface. Heat refuses `stack update` of a `DELETE_FAILED` stack. Removing
the group's rules also cut the egress and ssh of a builder on that network
mid-install; they were added back by hand. The platform was then made under
another `platform.stack` name (`cr-platform2`), which needs one free security
group of the quota (§3.2). Since 2026-11-24 `bin/platform-rebuild` and
`bin/cloud down` look before they delete anything: a port on the stack's
network whose server is neither the stack's own server nor a builder (§5.2,
`down` step 7) stops them, naming that server. Move such a VM to its own
network and router before a replace.

The stack `cr-platform` could not finish its delete while `cr-dev` was on
its network: after the router interface, Heat deletes the subnet and the
network, which Neutron refuses while a port is on them. Heat's `stack
abandon`, which drops a stack and leaves its resources, was off on this cloud
(`Stack Abandon is not supported`). On 2026-11-24 an admin turned on
`enable_stack_abandon` in Heat's `[DEFAULT]` (in Kolla through
`/etc/kolla/config/heat.conf`, then `kolla-ansible reconfigure -t heat`),
`openstack stack abandon cr-platform` ran, and the network and router it left
were renamed `cr-dev`; nothing changed on `cr-dev`'s path.

The abandon did not free the name. `stack list` still shows `cr-platform
DELETE_COMPLETE`, `stack resource list cr-platform` still lists the router
interface, subnet, network and router (now `cr-dev`'s), and `stack create
--dry-run ... cr-platform` answers `The Stack (cr-platform) already
exists.`; a second abandon changed nothing. `bin/cloud up --replace` under
`platform.stack: cr-platform` ran on 2026-11-24 and stopped before it
deleted anything: `stack show cr-platform` answers `DELETE_COMPLETE`, the
record's `network` resource is `cr-dev`'s network, and the guard above names
`cr-dev`. That stop is right: `stack delete cr-platform` would have Heat try
the four resources it still records, which are `cr-dev`'s. Moving the
platform back to the name `cr-platform` needs an admin to remove that stack
record from Heat's database. On 2026-11-30 an admin on the controller first backed
up Heat's database (`mariadb-dump` to `~/heat-backup-20261130.sql`),
then marked the record deleted: `update stack set deleted_at=now() where
id='5d281d5d-5054-48f4-a376-c1cb87eb5556' and name='cr-platform' and
deleted_at is null` (1 row). Since then Heat's `find_stack('cr-platform')`
returns nothing and `platform.stack` is `cr-platform` again; `heat-manage
purge_deleted` removes the rows left behind.

`bin/platform-rebuild` knows only the stack `platform.stack` names. Under a
new name it finds no stack, so it backs up nothing from the running platform,
restores the newest backup in `backups/`, and leaves the old stack standing
with its server, the reserved floating IP and the `cr-platform.mgmt` port.
Moving from `cr-platform2` to `cr-platform` therefore takes a backup and
`openstack stack delete cr-platform2` (after the port check above) before
`bin/cloud up --replace`.

That move ran on 2026-11-30 (UTC+9). `bin/backup` with `CR_STORE_EXEC` set
to the ssh form `bin/platform-rebuild` uses took
`store-20261130T153631+0900.pgdump` (2,244,339 bytes, `pg_restore --list`
ok, 29 users, 27 problems, 543 round records) from the running platform and
left it the only file in `backups/`; a copy went to
`~/.cache/fsl-work/backup-safe/`. The range key in `keys.range` already
matched the platform's `/data/ssh/id_ed25519` (same fingerprint), so nothing
else was carried by hand; the bot token and `CR_BOT_ROUND_USERS`,
`CR_BOT_RUNS_MAX` went back afterwards as in §5.1.1 (since 2026-12-06 the
rebuild writes `CR_BOT_RUNS_MAX` from `cloud.yaml`). On `cr-platform2` the
only ports were the stack's own server port and the router's; `openstack
stack delete --yes --wait cr-platform2` finished in 18 s, leaving the
reserved floating IP unassociated and the `cr-platform.mgmt` port
(10.31.0.158) detached, and the four slot stacks standing. `uv run bin/cloud
up --replace --ref dev` under `platform.stack: cr-platform` then found no
stack, restored that backup as the newest that holds rows, and exited 0 in
30 min 34 s: 10 min 27 s to `/api/auth/csrf/`, then 20 min while the pool
built all four slot stacks again, because `compute.images` had moved to
`cr-kali-bake6`, `cr-waf-bake8` and `cr-infra-bake4`. The new VM took the
reserved floating IP and the old `cr-platform.mgmt` port.

The replace that makes the new VM before it deletes the old ran first on
2026-12-01 (UTC+9), `uv run bin/cloud up --replace --ref dev` after
`compute.images.kali` named `cr-kali-bake9`, and did the steps above in their
order, exit 0 in 31 min 29 s: at 11:10 the old VM's `platform` and `refill`
stopped and the backup `store-20261201T111030+0900.pgdump` (33 users) taken;
`stack create cr-platform-b` 39 s; the old VM's `cr-platform.mgmt` port
detached and the floating IP moved to the new port by 11:11:36; the new VM's
cloud-init done at 11:20; the store restored at 11:20:31 with both services
stopped; `/api/auth/csrf/` answering at 11:21:05; only then `stack delete
cr-platform` (18 s, its network `cr-platform` with it) and the floating IP set
on the new port again at 11:21:58; then 19 min while the pool built all four
slot stacks again on the new kali image. The platform answered no one from
11:10 to 11:21. The new VM kept 10.31.0.158 on `cr-mgmt`; the server keeps the
name `cr-platform` in stack `cr-platform-b`, so the next replace makes
`cr-platform` again. `--keep 1` removed from `backups/` the two older dumps,
one taken by hand minutes before; that one had been copied to
`~/.cache/fsl-work/backup-safe/` first.

`bin/cloud up --replace` ran end to end on 2026-11-24 as stack
`cr-platform2`: the first run stopped at the first sign-in (step 7 above,
`database is locked`); after the fix the second exited 0 in 12 min 12 s,
10 min 30 s to `/api/auth/csrf/`, and the four slot stacks stood through.
A third run the same day, after `compute.images.kali` named the new
`cr-kali-bake3`, exited 0 in 29 min 32 s: the backup, then the stack deleted
and created again, 10 min 17 s from the backup to `/api/auth/csrf/`, then
18 min 19 s while the pool built all four slot stacks again (the image name is
in the digest). The new VM took the old `cr-platform.mgmt` port
(10.31.0.158) and the reserved floating IP.

A range stack stands through the replace when
what the new platform renders for it has the same digest (§6); `POST pool/`
keeps such a free stack while its wargame's count holds it, and deletes it
otherwise. The digest holds the
platform's `cr-mgmt` address, which every node's user data names as its log
collector and time source. That address stays: the replace detaches the old
VM's `cr-platform.mgmt` port before the hand-over (step 5), and the fabric
attaches that port to the new VM instead of making another (`_attach` in
`platform/sandbox/openstack.py`), so the stacks stand through. On the Heat
range the platform VM's part of `bin/cloud up --replace` took 8 to 9 min in
each of five runs (2026-11-18, in `docs/state/now.md`'s git history); on the range host of
2026-11-17 a replace that kept the range took 10 min 14 s and one that
replaced it 25 min 27 s (`docs/DECISIONS.md`, 2026-11-17).

`bin/backup` works like this:

- It runs a short bash program inside `cr-postgres` (`CR_STORE_EXEC`, default
  `docker exec -i cr-postgres bash -s`; the program goes in on stdin). The
  program writes `pg_dump -Fc` into a temporary file there, checks it with
  `pg_restore --list`, counts the rows of each table and streams the archive
  over ssh in 1 MiB chunks. It gives up only after 600 s with no data. The
  platform keeps serving: `pg_dump` reads one snapshot and blocks no writer.
- It keeps the archive as `backups/store-<UTC+9 time>.pgdump` only when it starts
  with the custom-format header and the store holds round data: a row in any
  table it counts other than `auth_user`, or more than the one account
  (`admin`) the migration `users/0002_first_account` puts in every new store.
  A new VM's store keeps no backup and removes none: until 2026-12-01 that
  admin row alone counted, so a backup of a new, empty platform was kept and
  `--keep 1` removed the backup that held the rounds. Otherwise it removes older stamped
  backups (`store-*.pgdump`, by the instant their stamp names, so an older UTC name such as
  `store-20261127T203345Z.pgdump` sorts beside `store-20261128T053345+0900.pgdump`) beyond
  `--keep` (default 1, counting the new one). It never removes a file with any
  other name.
- `bin/backup --restore ARCHIVE` sends the same way in a program followed by the
  archive; inside the container `pg_restore` turns it into SQL, and `psql
  --single-transaction` drops the `public` schema and loads it, so a broken
  archive leaves the store as it was. Stop `platform` first: a
  lock a connection still holds is waited for 300 s (`lock_timeout`, half the
  600 s `bin/backup` waits for an answer), and past that the restore fails and
  leaves the store as it was, instead of replacing it after `bin/backup` has
  already reported the restore failed.
- After a kept store archive it archives `/data/probes`, the probes each wargame
  version's check recorded, as `backups/probes-<the same stamp>.tar`
  (`CR_PROBES_EXEC`, default `docker compose -f <checkout>/compose.yaml run
  --rm --no-deps -T --user cr --entrypoint bash platform -s`). A new container
  of the `platform` service reaches the `platformdata` volume, so the backup
  works while `platform` is stopped, as a replace stops it.
  When that archive is not taken, the store archive just kept is removed too
  and the backup fails, so the newest backup is never a store whose probes
  were lost. `--restore` puts the archive beside the store back into
  `/data/probes` after the store; with none beside it (a backup taken before
  the probes were archived on 2026-12-10, or a file named by hand) it says so
  and leaves `/data/probes` as it was, and so does a replace's restore. `--keep` removes a probes archive
  together with its store.
- After the probes it archives `/data/jump` (the jump host's keys and its
  `authorized_keys`), `/data/secret-key` (the key that signs every session)
  and `/data/ssh` (the range key `id_ed25519`, its `.pub` and the slot VMs'
  `known_hosts`) as `backups/keys-<the same stamp>.tar`, 0600
  (`CR_KEYS_EXEC`, default the probes' way in as `--user root`, since the
  jump host's key is root's). One of the three that is not there is left
  out, and the backup prints the ones the archive holds. When that archive is
  not taken, the store and probes archives just kept are removed too and the
  backup fails. `--restore` puts back whole the ones the archive holds, after
  the probes, with their owners and modes (GNU tar as root), and leaves the
  others; with no archive beside the store it says so and leaves all three.
  `--keep` removes it with its store (since 2026-12-22, wave 8a).
- When `CR_CERTIFICATES_EXEC` names a way into the platform VM as root
  (`ssh ... ubuntu@ADDRESS sudo bash -s`), it also archives the VM's
  `/etc/letsencrypt` (the ACME account, the renewal settings and every
  certificate with its key) as `backups/certificates-<the same stamp>.tar`,
  0600; none when the VM holds no `/etc/letsencrypt`. When that archive is
  not taken, the store and probes archives just kept are removed too and the
  backup fails, so the newest backup is never a store whose certificates were
  lost. `--restore` puts it back
  whole and runs the deploy hook `cr-tls-install` for every lineage, so the
  range sites' certificate (§5.8) reaches the data volume again; without the
  variable it leaves the archive and says so. `--keep` removes it with its
  store.
- `bin/platform-rebuild` and `bin/cloud down` pass `backups.keep` from
  `cloud.yaml` as `--keep`, and both commands over ssh to the old VM.
- The new VM holds one copy in `/opt/cr/backups`, the one it was restored from,
  and the probes archive beside it, which the replace restores after the store
  while `platform` is stopped, and the certificates archive,
  which it restores once the containers run again, after it wrote the
  Cloudflare token (§5.8).

The store stays small. A timer the platform arms when an allocation closes
fires `CR_RETAIN_CLOSED_MINUTES` later (`prune_due` in
`platform/training/round/due.py`, armed again at every start) and deletes
allocations that were closed more than `CR_RETAIN_CLOSED_MINUTES` ago, with their rounds,
events and alerts, one per transaction, after it keeps a `RoundRecord` (the
score) of each round that started, and deletes the records
kept more than 90 days ago (`RETAIN_RECORDS_DAYS`;
`platform/training/round/retention.py` and `records.py`); `manage.py prune`
deletes the closed allocations by hand the same way. The default is 60
(`platform/cr/settings.py`, set in `compose.yaml`, overridden in
`/opt/cr/.env`). It never touches open allocations. A backup therefore carries
about an hour of closed allocations plus the open ones, and the round records
of the last 90 days.
The store is copied back with `scp` and put in place while `platform` is
stopped.

The VM's own nightly backups lie in `/var/backups/cr` and go with the VM when
a replace deletes it; the backup the replace takes over ssh is the one it
restores. One of them is restored on the VM itself, with `platform` stopped:

```bash
cd /opt/cr && sudo docker compose stop platform
sudo CR_CERTIFICATES_EXEC="bash -s" bin/backup --restore /var/backups/cr/store-<stamp>.pgdump
sudo docker compose start platform
```

or copied to the dev host's `backups/` (`scp`, then `sudo` on the VM to read
it), where `bin/platform-rebuild` takes the newest that holds rows.

Elasticsearch keeps the logs 30 days (`retention_days` of `ElasticConfig` in
`platform/cr/config.py`). At every start, before it serves (it serves without
them once the command gives up), the platform's
`set_up_elasticsearch` command puts, after the ingest pipeline, the ILM policy `logs-retention`
(roll a stream's write index over after 7 days, delete a rolled-over index 30
days after its rollover), an index template that makes `commands-*` a data
stream under that policy, and the policy on every `logs-*` and `commands-*`
data stream that stands already; Filebeat's own template names the policy for
`logs-*` (`setup.template.settings` in `deploy/filebeat/filebeat.yml`). The
index being written is never deleted, so a round being played keeps its
records; a result read later is the round's record in the store
(`RoundRecord`), never Elasticsearch. A store from before 2026-12-15 whose
`commands-N` is a plain index keeps it, unmanaged, until a replace starts
Elasticsearch empty (`docs/DECISIONS.md` 2026-12-15 "Elasticsearch deletes
logs after 30 days").

**An unpushed commit (`--sideload NAME=TARBALL`).** Sideloading means loading a
Docker image from a tarball instead of pulling it from GHCR. Both
`bin/platform-rebuild` and `bin/cloud up` take the flag, once per image.

1. The VM clones `platform.ref`, a pushed commit whose images GHCR has. It
   starts that commit as usual.
2. The rebuild copies this checkout's HEAD as a git bundle and checks it out in
   `/opt/cr`.
3. It runs `docker load` on each tarball and tags the image with the cloned
   commit (`CR_IMAGE_TAG` in `/opt/cr/.env`).
4. It stops the platform for the restore.
5. It recreates every service with `docker compose up -d --force-recreate`.
   HEAD's compose file may add services. A file bind-mounted into a running
   container, such as `filebeat.yml`, keeps the cloned commit's copy until the
   container is recreated.

`CR_IMAGE_TAG` stays what the clone gave it. A sideloaded image is loaded on
the platform VM only (`platform` or `bots`); the range VMs boot from the baked
Glance images, and a wargame's own app images are baked into its target image
(`docs/WARGAME-GUIDE.md`), so the rebuild neither pulls nor sideloads them. The
rebuild still writes `CR_SIDELOADED=<names>` in `/opt/cr/openstack.env`, and a
hand-over that `up` redoes on a standing VM keeps the line. To see the names,
run `sudo docker exec cr-platform env | grep CR_SIDELOADED` on the VM.

A new bake reaches the range through `POST pool/` once `compute.images`
names it (a target image once `image` in its wargame's passed version does): the
stacks' digest changes, so every stack is stale: `POST pool/` rebuilds a free
stale stack from the new images while its wargame is short of its
ready count, then seeds its sensor, and deletes it otherwise (§6). A stack an allocation holds is deleted at
its close and built again only while its wargame is short of its count. `bin/cloud up` on a standing VM first boots each role image once on Nova,
so the compute node holds it in its image cache, then writes the new
`compute.images` into `/opt/cr/openstack.env` and
recreates `platform` (§5.2, step 4), then sends `POST pool/` and
waits; `up --replace` writes them into the new VM's file at its first boot.
By hand, signed in as in §5.6:

```bash
P=http://ADDRESS:8000/api/staff/range
curl -s -b jar -c jar -H "X-CSRFToken: $(awk '$6=="cr_csrf"{print $7}' jar)" -X POST $P/pool/   # builds up to each ready count, deletes free stale or surplus stacks
curl -s -b jar $P/            # slots[].refill.state: running, then idle (or failed with its reason)
curl -s -b jar $P/pool/       # each slot stack's servers, blocked and failures
```

Before it deletes anything, the command refuses in these cases:

- an unknown name
- a name given twice
- a missing tarball
- a tarball that does not hold exactly one `ghcr.io/nekonic/cr-NAME:<commit>`
- an image whose build context in `.github/workflows/images.yml` differs between
  the commit it was built from and HEAD. The built-from commit is the tarball's
  tag, or the cloned commit for an image that is pulled.

Build a tarball on any x86_64 Docker host from a clean export of the commit:

```bash
git archive $C | tar -x -C ctx
docker build --platform linux/amd64 -f ctx/platform/Dockerfile -t ghcr.io/nekonic/cr-platform:$C ctx
docker save -o cr-platform-$C.tar ghcr.io/nekonic/cr-platform:$C
uv run bin/cloud up --replace --sideload platform=cr-platform-$C.tar
```

Every other image goes the same way. The refusal names every image whose build
context differs from HEAD.

A sideloaded VM that reboots runs `cr-platform.service` again. Its `compose
pull` can replace the sideloaded images with GHCR's for the same tag. Push and
rebuild instead of rebooting it. MicroK8s calls importing images from `.tar`
archives without a registry "Image side-loading"
(https://canonical.com/microk8s/docs/sideload).

**Runs 2026-10-15, on the VM range of before.** We ran `bin/cloud up
--replace --sideload platform=... --sideload gns3=...` over `dev`, untouched.
Both runs exited 0. Both ranges were READY and no session was open before
each run.

- Run 1 ran `dev`'s HEAD from the previous platform VM.
- Run 2 ran HEAD with the backup fix that run 1's `bin/verify` found, from
  run 1's VM.
- The platform image was built from each HEAD. The gns3 image was built from
  an earlier commit whose `deploy/gns3` is the same.

| Stage | Run 1 | Run 2 | Evidence |
|---|---|---|---|
| Refusal checks, GHCR, bundle | 15 s | 13 s | 5 images public; contexts equal |
| Backup (`bin/backup` over ssh) | 12 min 8 s | 7 min 50 s | 5,957,828,608 bytes, integrity_check ok; 1,878,072 detections |
| Stack delete, create | 10 s, 23 s | 10 s, 22 s | reserved floating IP re-associated |
| Server created to ssh | 21 s | about 20 s | |
| cloud-init, `cr-platform.service` | 2 min | 2 min | done, no errors; `python3-venv` 3.12.3, `nodejs` 18.19.1; `/etc/sysctl.d/90-cr-syslog.conf` applied (`net.core.rmem_max = 33554432`) |
| HEAD bundle, two tarballs loaded | 2 min 29 s | 1 min 4 s | 111 MB and 241 MB; the containers run images labelled with HEAD and the earlier commit |
| Password, range key | 1 s | 1 s | key fingerprint unchanged |
| Store upload (`scp`) | 30 min 41 s | 14 min 39 s | 3.1 and 6.8 MB/s |
| Restore, `compose up -d`, API | 1 min 3 s | 1 min 4 s | migrate: no migrations to apply (the store was already at 0026); 0020-0026 `[X]` |
| Fabric, images, slot, configure, ready (the VM range of before) | 5 min 14 s | 46 s | no drift; run 1 rebuilt `cr-wargame-host` for the new tag (3 min 43 s); both ranges READY on the same servers |
| Total | 54 min 33 s | 28 min 18 s | |

Security group `cr-platform`: 22, 8000, 8002, 3080 and ICMP. After each run a
board session (497, 514) opened in about 5 s. Its map pane (now Map) drew the
learner map from `cr-gns3` with every link end green. Its close reset the
session's range to READY within 2 minutes. The old VM's Elasticsearch data does not move. Only
the store does.

### 5.4 The rename cut-over

On 2026-11-13 every name the code gives the cloud moved from the prefix `fsl` to
`cr` (`docs/DECISIONS.md`, 2026-11-13). A cloud brought up before that still
runs the old names: stack `fsl-platform`, `/opt/fsl`, the volume
`fsl_platformdata`, range servers, networks and groups named `fsl-*`. The renamed
code cannot see them, so take them down with the code that made them, once:

1. Push the renamed code to `dev` and wait for `images.yml`. Make the new
   packages public (README, "Package settings"): `cr-platform`,
   `cr-board`, `cr-corp` and `cr-corp-db`.
2. Check out the last commit before the rename beside this checkout, give it
   the current `cloud.yaml` and take the cloud down from there. `down` backs up
   the store into that checkout's `backups/`, deletes the range, the fabric,
   the builders and the stack, and keeps the floating IP and Glance:

   ```bash
   git worktree add ../cr-cutover <the commit before the rename>
   cp deploy/openstack/cloud.yaml ../cr-cutover/deploy/openstack/
   (cd ../cr-cutover && "$OLDPWD/.venv/bin/python" bin/cloud down)
   ```

3. Delete what `down` leaves under the old names: the role images, the
   OPNsense image and the builders' security group. Keep `fsl-claude`. The
   range VMs boot from the baked `cr-<role>-bake1` images instead (§3.6).

   ```bash
   .venv/bin/openstack image delete fsl-kali fsl-waf fsl-wargame-host fsl-opnsense-<version>
   .venv/bin/openstack security group delete fsl-build
   .venv/bin/openstack server list --name '^fsl-'; .venv/bin/openstack network list --name fsl-internet
   .venv/bin/openstack keypair list
   ```

   The server and network lists are empty and the keypairs are `fsl-claude`
   alone when the old range is gone.
4. In `cloud.yaml` set `platform.stack: cr-platform`.
5. Bring the cloud up from this checkout: `uv run bin/cloud up`
   (the scripts find `openstack` beside the Python they run under, §5.2). `platform.ref`
   must be a ref name with no `/` in it; push a branch so named if the working
   branch has one. It creates `cr-platform`, restores the newest backup in
   `backups/` and builds the fabric and the range stacks under the new names.
6. Point the `cloud` git remote at the new checkout path:
   `git remote set-url cloud ssh://ubuntu@ADDRESS/opt/cr`.

The restructure of 2026-11-21 started from a fresh database, so no store
under the pre-rename names is left to keep (and since 2026-12-21 no SQLite
backup such a `down` takes can be loaded), and `bin/platform-rebuild` no
longer checks for one: a cloud still on `fsl-platform` must be taken down by
step 2 before the rebuild, or the old VM and its volume are left behind.

### 5.5 From the range host to the Heat range

From 2026-11-13 to 2026-11-18 the range was one VM, the range host `cr-range`
(`dba.range`, 6 vCPU, 16 GB), which ran range N as the Docker Compose project
`sN`; before it, each session's range was four VMs booted from role images
the platform built on builder VMs, with an OPNsense edge. A cloud that still runs either
moves to the Heat range with one `bin/cloud up` on the new code:

1. Bake the three role images (§3.6) and each wargame's target image
   (`docs/WARGAME-GUIDE.md`). `cloud.yaml` needs no edit: the keys the
   range host used (`network.estate`, `network.mtu`, `compute.slots`,
   `compute.flavors.range`) and the later `compute.target_tag` and
   `compute.images.target` and the later `compute.pool` are read and ignored, and
   `compute.flavors.<role>` and `compute.images.<role>` default to `dba.small`
   and `cr-<role>-bake1` (§4).
2. Run `uv run bin/cloud up --replace`. The platform VM is replaced with its
   store and range key (§5.3). `POST fabric/` makes the group `cr-senders`.
3. Before the range stacks, the same `up` sends `DELETE leftovers/`, because
   the range host holds the quota the range VMs need. It removes:
   - the range host and the VMs of the range before it, found by their
     `cr_host` metadata, and any builder (the `cr_image` metadata), waiting
     until Nova has deleted them
   - the ports the range host left on `cr-mgmt` and the ports, subnets and
     networks of the segments the fabric no longer carries (`cr-internet`,
     `cr-estate` and their `-N` copies)
   - the security groups `cr-range` and `cr-build`
   - the project's images carrying the `cr_bundle` property: the role images of
     the VM range (`cr-kali`, `cr-waf`, `cr-wargame-host`) and
     `fsl-opnsense-<version>`
   - range stacks numbered beyond the pool
4. `POST pool/` then builds the stacks each wargame's ready count above 0
   asks for and seeds their sensors; with every count at 0 it builds none.

The side split's staff API has no read-only listing of leftovers; the old
tree's `GET /api/range/leftovers/` is gone. The base image, the Kali base and
the baked role images carry no `cr_bundle`, so they stay.
**(this cloud)** The switch ran on 2026-11-18: the range host `cr-range` is
deleted and the pool's four stacks stand.

### 5.6 Sign-in and the stack's credentials

Every `/api/` endpoint but the sign-in routes needs a signed-in session
(Django's session cookie, `cr_session`) or, for a bot player, its player token
(`Authorization: Bearer`). The first migration of a store
(`users/0002_first_account`) makes the staff account `admin` with the
password `123456` when none exists; nothing asks for it to be changed. To
change it:

```bash
sudo docker exec -it -u cr cr-platform python manage.py changepassword admin
```

A script signs in over REST: `GET /api/auth/csrf/` sets the CSRF cookie
`cr_csrf`, and `POST /api/auth/login/` with `{"username", "password"}` and
that cookie's value in the header `X-CSRFToken` opens the session; every
POST, PUT and DELETE sends the current `cr_csrf` value as `X-CSRFToken`.
`bots/signin.py` does this through `bots/rest.py` for `bin/cloud`,
`bin/acceptance`, `bin/verify` and `test/`. They sign in
as `CR_ADMIN_USER` / `CR_ADMIN_PASSWORD`, by default `admin` / `123456`. With
curl:

```bash
curl -s -c jar http://$ADDRESS:8000/api/auth/csrf/ >/dev/null
T=$(awk '$6=="cr_csrf"{print $7}' jar)
curl -s -b jar -c jar -H "X-CSRFToken: $T" -H 'Content-Type: application/json' \
  -d '{"username": "admin", "password": "123456"}' http://$ADDRESS:8000/api/auth/login/
curl -s -b jar http://$ADDRESS:8000/api/staff/range/
```

`/kibana/` and `/site/` ask nginx's `auth_request` to `/api/me/` first, so
the same session opens them; nginx keeps the answer for five seconds per
session cookie and client address (`proxy_cache signed_in`), so a page that
loads a hundred assets asks Django once. `/vm-terminal/<side>/<round>/` asks
`/api/rounds/<round>/terminal-auth/<side>/` instead, uncached, so it opens
only for the user who is that side's player in that round while the round runs.
Signed out, `/site/` redirects to the console's `/login/` with the site
path as `next`, and the console returns there after sign-in.

Elasticsearch and Kibana run without security. They listen on the platform
VM's loopback only (127.0.0.1:9200 and 127.0.0.1:5601), and the range has no
route to them. Through `/kibana/`, nginx refuses Kibana's API outside a space
and the default space, sends the management and dev tools pages to Discover,
and hands every API call inside a space to the platform's `/kibana-gate/`,
which refuses a space for a user who is not its round's defence player (after the
end, once the range is returned or a newer round starts on it) and any call
`sandbox/kibana.py`'s `refusal` does not allow (a JSON 403 with a Korean
message from `strings/server.json`); a path nginx itself refuses is answered
by the same gate. An operator
reaches Elasticsearch and Kibana over an ssh tunnel.

### 5.7 The public address over HTTPS

The documented path puts the platform behind the main web server's nginx,
which ends TLS; the platform's own nginx keeps serving plain HTTP on 8000.

```
learner -> Cloudflare (proxied) -> main web server's nginx (TLS, certbot) -> http://<platform VM>:8000
```

1. The domain's DNS record points at Cloudflare, which forwards to the main
   web server. On the router, forward to the platform VM only tcp 2222 (the SSH
   jump) and udp 51820-51919 (WireGuard); tcp 80 and 443 go to the main web
   server. Do not forward 22 or 8000; the main web server reaches 8000 inside
   the network.

   Those two forwards need a name of their own: Cloudflare's proxy carries only
   HTTP and HTTPS ports
   (developers.cloudflare.com/fundamentals/reference/network-ports), so nothing
   sent to `<domain>` on 2222 or 51820-51919 reaches the router. Make a second
   A record in the same zone, for example `direct.<domain>`, that points at the
   router's public address with the proxy off (`DNS only`, the grey cloud), and
   set `platform.jump_host` to that name in step 3. It shows the router's
   address to anyone who looks the name up. The router's public address itself
   works there too, with no new record; when that address changes, the key and
   every issued profile change with it. A learner who came by `<domain>`
   then gets that name in the WireGuard profile's `Endpoint` and the SSH
   config's `HostName`; one who opened the console at an inside address keeps
   that address (`endpoint_host` in `platform/users/vpn.py`). A profile issued
   earlier holds the old name, so the learner issues it again. Check from a
   line outside the club, since a router that does not hairpin its own public
   address fails the same test from inside: `ssh-keyscan -p 2222
   direct.<domain>` prints the jump host's key.
2. The main web server's nginx restores the visitor's address from Cloudflare
   (`set_real_ip_from` each Cloudflare range, `real_ip_header
   CF-Connecting-IP`) and, in the domain's `location /`, sends:

   ```nginx
   proxy_pass http://<platform VM>:8000;
   proxy_http_version 1.1;
   proxy_set_header Host $host;
   proxy_set_header X-Real-IP $remote_addr;
   proxy_set_header X-Forwarded-For $remote_addr;
   proxy_set_header X-Forwarded-Proto $scheme;
   proxy_set_header Upgrade $http_upgrade;
   proxy_set_header Connection "upgrade";
   proxy_read_timeout 3600s;
   proxy_send_timeout 3600s;
   ```

   `X-Forwarded-For` is overwritten with the one address, not appended to
   (`$proxy_add_x_forwarded_for` would pass on whatever the visitor wrote
   there). The terminals and Kibana need the WebSocket lines.
3. In `cloud.yaml` set `platform.public_url: https://<domain>` and
   `platform.trusted_proxies: [<the address the main web server connects
   from>]`, and `platform.jump_host: direct.<domain>` (step 1), then run `bin/cloud up --refresh`. The platform's nginx takes
   the learner's address from `X-Forwarded-For` (`set_real_ip_from` each
   trusted proxy), so the rate limits, the sign-up and sign-in blocks and
   Turnstile's `remoteip` key on the learner, and passes `X-Forwarded-Proto`
   to Django only from a trusted proxy; from any other address both headers
   are ignored. Django takes the host and the CSRF origin from `public_url`
   and Kibana its public base URL; cookies set over https are Secure. Check:
   `curl -s https://<domain>/api/auth/csrf/` answers 200.
4. Turnstile: put `site=<site key>` and `secret=<secret key>` in
   `~/.cache/fsl-work/turnstile.txt` (never in the repository). Every
   `up --refresh` and rebuild writes them into `openstack.env` as
   `CR_TURNSTILE_SITE_KEY` and `CR_TURNSTILE_SECRET`; with both set, sign-up
   asks for the challenge and is open to every address unless
   `CR_SIGNUP_FROM` names networks. In the Turnstile widget settings, list
   the domain as its hostname.

**Alternative: TLS on the platform VM.** With no web server in front, the
platform's own nginx can end TLS; it stays off until a certificate is in
`/data/tls`, and `trusted_proxies` stays empty.

1. Point the domain's A record at the router's public address. Forward to
   the platform VM: tcp 80, tcp 443, tcp 2222 and udp 51820-51919. Do not
   forward 22 or 8000.
2. The platform VM runs a stack made from the current template (`bin/cloud
   up --replace`): its security group opens 80 and 443, certbot is installed,
   `cr-certbot.timer` runs `certbot renew` at 00:00 and 12:00 (up to an hour
   later), and the deploy hook `/usr/local/sbin/cr-tls-install` copies the
   certificate into the data volume's `tls/` and reloads nginx. The
   container does not publish 80 and 443 by default (the main web server
   path needs neither); add `"${CR_PUBLISH:-127.0.0.1}:80:80"` and
   `"${CR_PUBLISH:-127.0.0.1}:443:443"` to the platform service's ports in
   `compose.yaml` and the pair to `test_compose.py`'s allowed set.
3. Take the first certificate on the platform VM (HTTP-01 through the
   container's port 80):

   ```sh
   sudo certbot certonly --webroot \
     -w "$(sudo docker volume inspect -f '{{.Mountpoint}}' cr_platformdata)/acme" \
     -d <domain> --deploy-hook /usr/local/sbin/cr-tls-install
   ```

   The hook writes `/data/tls/fullchain.pem` and `/data/tls/privkey.pem`,
   regenerates `/tmp/nginx-tls.conf` (`platform/nginx-tls.sh`) and reloads
   nginx, which then also listens on 443.
4. Only then set `platform.public_url: https://<domain>` and run `bin/cloud
   up --refresh`. 8000 keeps plain HTTP for the bots and internal use.
5. Turnstile as in step 4 above.

A rebuild (`up --replace`) makes a new VM with a new data volume and no
`/etc/letsencrypt`: take the certificate again with step 3.

### 5.8 The range sites' certificate

Every range's sites answer only over HTTPS, at the edge's nginx on cr-infra
(DECISIONS 2026-12-11). Their certificate is one Let's Encrypt wildcard,
`*.<site domain>` (`*.range.fsl.aps.or.kr` here), taken and renewed by the
platform VM, which reaches the Internet; the ranges never do.

```
platform VM: certbot (DNS-01, Cloudflare) -> /etc/letsencrypt/live/range-sites
  -> deploy hook cr-tls-install -> cr_platformdata volume, range-tls/{fullchain,privkey}.pem
  -> platform: at a slot build; after a renewal the hook runs manage.py hand_out_certificate for every ready range
  -> cr-infra: /usr/local/sbin/edge-certificate (stdin) -> /etc/nginx/edge-tls -> nginx reload
```

1. Make a Cloudflare API token with `Zone:DNS:Edit` on the zone that holds
   the site domain, and write it alone into
   `~/.cache/fsl-work/cloudflare-dns-token` on the machine that runs
   `bin/cloud`. It is never committed or printed.
2. Run `uv run bin/cloud up --replace` (a VM from the current template has
   `python3-certbot-dns-cloudflare` and `/usr/local/sbin/cr-range-certificate`)
   or `--refresh`; both write the token to `/root/.secrets/cloudflare.ini`
   (0600) on the platform VM, on stdin. Without the file they print
   `no Cloudflare DNS token in ...` and leave the VM's copy as it is.
3. Check the path with the staging server first, on the platform VM:

   ```sh
   sudo /usr/local/sbin/cr-range-certificate range.fsl.aps.or.kr --dry-run
   ```

   `--dry-run` takes a staging certificate and saves nothing. Every test uses
   staging (`--dry-run` or `--staging`); a staging certificate saved under
   `range-sites` must be replaced by a real one (step 4 with
   `--force-renewal`) before rounds are played, since Kali's curl and the
   customers' program check the certificate against the system store.
4. Take the real certificate only when it ships:

   ```sh
   sudo /usr/local/sbin/cr-range-certificate range.fsl.aps.or.kr
   sudo ls -l "$(sudo docker volume inspect -f '{{.Mountpoint}}' cr_platformdata)/range-tls"
   ```

   The deploy hook writes `fullchain.pem` (0644) and `privkey.pem` (0600),
   both owned by uid 10001, the platform's user.
5. The deploy hook then runs `manage.py hand_out_certificate` in
   `cr-platform`, which hands it to every ready range at once; a range being
   built takes it at its configuration step. On the range's infra, as
   `ubuntu`, and then on its Kali:

   ```sh
   sudo /usr/local/sbin/edge-certificate --fingerprint
   echo | openssl s_client -connect 121.134.88.42:443 -servername w1.range.fsl.aps.or.kr 2>/dev/null \
     | openssl x509 -noout -issuer -enddate
   ```

   The first prints the SHA-256 fingerprint the platform's build step names;
   the second names Let's Encrypt and the expiry.

`cr-certbot.timer` runs `certbot renew` at 00:00 and 12:00; a renewal runs
the same deploy hook, and its `manage.py hand_out_certificate` hands the new
certificate to every ready range whose edge serves another fingerprint. `bin/cloud up --replace`
backs up `/etc/letsencrypt` beside the store (`certificates-<stamp>.tar`,
0600) and restores it on the new VM, so a rebuild takes no new certificate
(Let's Encrypt: "Up to 5 certificates can be issued per exact same set of
identifiers every 7 days."). A hand backup names the way in with
`CR_CERTIFICATES_EXEC="ssh ... ubuntu@ADDRESS sudo bash -s"` (README).

| What you see | Why | What to do |
|---|---|---|
| `cr-range-certificate` fails with `Unable to determine zone` or an auth error | the token cannot edit the zone's DNS | make the token with `Zone:DNS:Edit` on that zone, write the file, `bin/cloud up --refresh` |
| a range's build lists `serves its boot placeholder` | the platform holds no certificate in `/data/range-tls` | step 4 |
| `curl: (60) SSL certificate problem` from Kali | the edge serves the placeholder or a staging certificate | step 4 (`--force-renewal` over a staging one) |
| the platform logs `did not take the site certificate` | `edge-certificate` refused the pair or `nginx -t` failed | read its message on the range; the edge kept the pair it served; `docker exec -w /app cr-platform gosu cr python manage.py hand_out_certificate` tries again |

## 6. The range (substrate openstack)

Everything goes through the platform's staff range API, as `fsl-range`; a
staff session calls it (`training/round/views.py`, tag `staff`).

- `GET /api/staff/range/` lists each slot, its wargame, the allocation that holds
  it and its refill state; `GET pool/` each slot stack's servers, what
  blocks it and its failures.
- `POST` makes the cloud match the plan: `fabric/` at once, `pool/` by
  owing a refill to each wargame short of its ready count and a
  delete to each free ready stack above it, which each slot's timer carries
  out; a stack an allocation holds or one being built is left as it is, and a
  number a press takes while `pool/` runs keeps the press's build (each write
  is made only if the number's refill state is still the one `pool/` read and
  no allocation holds it). With every count at 0 it builds nothing and deletes
  every free ready stack.
- `DELETE` tears down.

`bin/cloud up` runs these calls in order. By hand, signed in as in §5.6 (each
write sends `-H "X-CSRFToken: $T"`):

```bash
P=http://$ADDRESS:8000/api/staff/range
curl -s -b jar -H "X-CSRFToken: $T" -X POST $P/fabric/      # cr-mgmt (DHCP on, no gateway), keypair cr-platform,
                                  # groups cr-reach/cr-mgmt/cr-egress/cr-senders, platform port cr-platform.mgmt
curl -s -b jar -H "X-CSRFToken: $T" -X DELETE $P/leftovers/ # what the ranges before this one left (§5.5)
curl -s -b jar -H "X-CSRFToken: $T" -X POST $P/pool/        # a wargame short of its ready count gets a free number built for it;
                                  # a free ready stack above its count is deleted; a stale or failed free stack
                                  # is built again for a wargame short of its count, deleted otherwise
curl -s -b jar $P/                # slots[].refill.state running, then idle, or failed with its reason
curl -s -b jar $P/pool/           # slots[].servers, blocked, failures
```

Notes:

- The platform finds the fabric's network by the tag `cr.segment.id=mgmt`, not
  by name. The fabric needs the Neutron `standard-attr-tag` extension, which is
  on by default. A network of any other segment, or of a `cr.slot` tag other
  than 1, is listed as a leftover.
- The platform finds the range stacks by the Heat tag `cr-range` and tells them
  apart by `cr.slot=<n>`, the stack number N (see the glossary in
  `docs/ARCHITECTURE.md`); `cr.wargame=<w>` says which wargame a stack runs and
  `cr.digest=<d>` what it was rendered from (the template, the role images'
  and flavors' names, and the wargame's target image id). A stack whose digest differs
  from what the platform renders now is stale. A stack numbered beyond a
  `compute.max_ranges` above 0 is a leftover; with `max_ranges` at 0 no range
  stack is, because the count Nova's limits give moves with every other server
  in the project. A number belongs to no wargame: which
  wargame a stack runs comes from its `cr.wargame` tag, written when it was
  built for the allocation or the ready count that asked for it.
- A slot with no stack is blocked, before Heat is asked, when Glance holds no
  active image of a role's `compute.images` name ("no active image ... in
  Glance"), when the wargame's target image is not active in Glance or needs
  more disk than the target flavor has, when the platform has no `cr-mgmt`
  address, or when no wargame names a target image; `GET pool/` lists the reason under `blocked`, and the
  slot's refill fails with it.
- Every node's user data but the target's ends with `systemctl start` of its
  role's boot units (`BOOTS` in `platform/sandbox/stack_plan.py`: kali
  `slot-boot`; waf `slot-boot` and `nginx`; infra `slot-boot` and `sensor`),
  then touches `/var/lib/cr/ready`, or writes the units' status into
  `/var/lib/cr/failed`. The target touches `ready` once its site port answers
  TCP 2 s in a row, waiting up to 600 s, and writes the address and port into
  `failed` when it does not. The infra
  reports ready only once `suricatasc -c uptime` answers (its node's
  `answers:` in `deploy/range/topology.yaml`, tried for up to 300 s), because configure
  loads the baseline rules through that socket next. The platform asks each
  node over ssh and reports it
  `SETTING_UP` until one of the two exists. A node that wrote `failed` reads
  `SETUP_FAILED` in `GET pool/`, and a stack Heat reports `CREATE_FAILED`
  stands there under `failures` with Heat's reason. A refill
  (`sandbox/slot_builds.py`, advanced by the slot's timer) calls `ensure_slot` in
  `platform/sandbox/openstack.py`, which deletes a failed or stale stack, or
  one that runs another wargame than the pool assigns, and creates it again,
  then `configure_slot`, which seeds the sensor and hands the edge the site
  certificate. Once kali, the WAF and the infra have sent `ready`, the refill
  configures the slot first and then holds ssh commands of up to 5 s on each
  node still `SETTING_UP`, normally the target, that look for its `ready` or
  `failed` file every 0.2 s for up to 30 s in all (`settled`, `set_up_within`,
  `TARGET_HOLD`), each only while the slot's file still holds the build, so a
  range returned meanwhile is waited on no more; the file ends the build with
  no other read of the cloud. A refill reads `failed` with the reason when it
  is blocked, when Heat cannot create its stack (the stack is deleted), when
  a node wrote `failed`, when its stack does not stand within 30 min, or when
  a node says nothing for 12 min after the stack stands (`STOOD_WAIT` in
  `platform/sandbox/slot_builds.py`: the 600 s a node itself waits for the
  site, and 2 min to say so); `bin/cloud up` stops on it. The reason starts
  with the wargame and holds the node's own words from its `failed` file, at
  most 300 characters a node (`told` in `platform/sandbox/stack_plan.py`). It
  stays under `refill` of `GET pool/` and on the staff range page after the
  stack is gone, until a build of that slot ends well. Only `POST pool/` and an allocation's close owe a slot a refill, and
  `POST pool/` skips every slot an open allocation holds.
- The platform reaches each range VM as `CR_OPENSTACK_SSH_USER` (`ubuntu`) on
  its control port on `cr-mgmt`, with the range key and one shared ssh
  connection per address (`ControlMaster auto`, `ControlPersist 900`; a round
  start opens the four at once). Each
  node's user data creates that user with the platform's public key and
  passwordless sudo, after cloud-init's default user; on Kali the default user
  `kali` stays for the learner's ssh (§3.5). A role a container fills (the infra's
  Suricata sensor `sensor`) runs its command with `sudo docker exec sensor` on
  its VM; every other role, the target's judge files included, runs on its VM
  with `sudo`. Once every node of a `CREATE_COMPLETE` stack is ready, the
  process that read the pool (the platform's slot timer) keeps their `cr-mgmt` addresses
  and host-key aliases for that stack id in memory, so its commands ask the
  cloud nothing; creating or deleting the stack drops them. The API server reads
  the pool only now and then, so it keeps one range object per open allocation
  for 300 s instead (`sandbox/substrate.py`): a site pane or terminal request
  reads the stack from the cloud once in that time, not once per request
  (1 to 4 s each before, measured 2026-11-30). The platform container runs
  with `init: true`, so the ssh masters that exit after
  `ControlPersist` are reaped.

**The range stack.** Stack N is the Heat stack `cr-slot-<n>`. `platform/sandbox/stack_plan.py`
turns the common range `deploy/range/topology.yaml`, the `image`,
`port` and `ids_rules` of the wargame's passed version and the declaration's origins into a plan,
and `platform/sandbox/openstack.py` renders it as a Heat Orchestration Template
(`template()`) and creates the stack with `disable_rollback` and a 30-minute
timeout. The stack's parameters are the fabric's keypair, network and groups,
each role's image and flavor (`compute.images`, `compute.flavors`), and each
LAN's `cr-lan-` group (`group_<lan>`). Every
stack uses the same addresses; stacks differ by network, not by CIDR.

| LAN (`cr-slot-<n>-<lan>`) | Subnet | Members |
|---|---|---|
| `internet` | 121.134.88.40/29 and the default origin's /24 (5.188.10.0/24) | Kali (5.188.10.10, the pair `0.0.0.0/0`); the infra's `wan` 121.134.88.42 |
| `dmz` | 10.30.0.0/24 | the infra's `lan` .1 (tagged `cr.sensor=cr-ids`, the NIC the sensor reads; the pair `0.0.0.0/0`, so the LAN shares the internet's group, below); the WAF's front .247 |
| `web` | 10.30.128.0/24 | the WAF's back .247; the target's site .59 |
| `mgmt` | 172.29.0.0/24 | the infra's log server .10; the WAF's mgmt .12 |

| VM (`cr-slot-<n>-<node>`) | Image | Learner |
|---|---|---|
| `kali` | `cr-kali-bake1` (**(this cloud)** see §3.6): Kali with `kali-linux-headless` and the tools | `kali` with passwordless sudo, by the attack player's web terminal and its jump grant (§3.5) |
| `waf` | `cr-waf-bake1` (**(this cloud)** see §3.6): Ubuntu, nginx 1.24, ModSecurity 3.0.16, CRS 4.25.1 | the defence player as `analyst`, by web terminal and its jump grant (§3.7) |
| `infra` | `cr-infra-bake1` (**(this cloud)** see §3.6): Ubuntu, nginx (the sites' TLS edge), nftables, Suricata (`jasonish/suricata`, pinned by digest), rsyslog, the customers program (§3.8) | the defence player as `analyst`, by the IDS terminal and its jump grant (§3.10) |
| `target` | the wargame's own image, `image` in its stored document (**(this cloud)** `w1-board-v9`, `w2-club-v3`), baked by `docs/WARGAME-GUIDE.md` | none |

- The subnets have DHCP off and no gateway, and no Neutron router stands on any
  of the stack's LANs. Every port has a fixed IP and keeps port security; the VMs boot with a config drive, whose
  `network_data.json` cloud-init configures the NICs from.
- Each node also has a control port on the fabric's `cr-mgmt`, in the group
  `cr-mgmt`; the infra's is also in `cr-senders`, the only group the collector
  takes tcp 5140 from (§3.5). Both groups send only to the platform's
  `cr-reach` and to DHCP, so no range VM reaches the metadata address
  169.254.169.254 (§3.5).
- Each LAN's secured ports are in a security group that admits in from the
  LAN's subnets, from anywhere on a LAN where a port carries an address pair
  (`internet`, `dmz`), and on `mgmt` only tcp 514 from its subnet. Every stack
  uses the same addresses, so every stack has the same rule sets, and LANs with
  equal rules share a group. The adapter (`lan_groups` and `_lan_group_ids` in
  `platform/sandbox/openstack.py`) makes each group `cr-lan-<digest>` once, under
  a lock, before it creates a stack, and hands their ids to the stack; board
  and corp take the same three (§3.5). Since 2026-12-11 the edge sends into the dmz only from its own address,
  but its dmz port keeps the pair: without it the dmz LAN's group would differ from the internet's, and a fourth
  `cr-lan-` group would fill the quota of 10 groups exactly. The rules name CIDRs, not groups, and
  each stack's LANs are networks of its own, so a shared group opens nothing
  between stacks. Neutron enforces these outside the guest, so root in Kali or
  the WAF cannot change them. The pair `0.0.0.0/0` lets Kali send from any origin address; port
  security still binds Kali's port to the MAC Neutron gave it.
  `max_allowed_address_pair` is 10 on this cloud, so the 30 origin /24s cannot
  each be a pair.
- Kali's `slot-boot` adds the other origin addresses (about 100 over the 30
  origin /24s, the default origin's first) and a default route onlink via
  121.134.88.42. Kali resolves only the range's site name `w<n>.<site domain>`, which its
  user data writes into `/etc/hosts` and cloud-init's hosts template at every
  boot, to that address.
- The infra is the edge router, the sites' TLS front, the IDS and the log server. Its `slot-boot`
  gives the NIC holding the slot's `SENSED` address (the `dmz` port tagged `cr.sensor`) the altname `dmz`
  (`ip link property add dev <nic> altname dmz`) and switches TSO, GSO, GRO and LRO off on it; sets a default
  route onlink via Kali's default-origin address; writes the edge's nginx site (`edge.conf`, the router's address
  and the WAF's front filled in) and, while no certificate is there, a 7-day self-signed placeholder into
  `/etc/nginx/edge-tls` (root 0700); and loads `edge.nft`: to 121.134.88.42 on tcp 80 and 443, from `wan` an
  address in the set `spent` is dropped first, then every address outside `pool`, then replies
  (`ct state established,related`) and new connections are taken by the edge's nginx; nothing from `wan` is
  forwarded; ICMP is answered on `wan`, and from `mgmt` only tcp 514 is taken. Ping and traceroute from Kali to
  121.134.88.42 answer.
- The edge's nginx ends TLS on 121.134.88.42:443 with the range sites' certificate (§5.8) and passes plain HTTP
  to the WAF's front :80, appending the client to `X-Forwarded-For` and setting `X-Forwarded-Proto: https`; port
  80 answers 301 to the same https URL. It logs the requests it answers itself (a 400, a 414, the 301), in the
  WAF's access format, to `/var/log/nginx/edge-access.json`, relayed as `edge-<n> nginx-access` for Kibana, and
  every request it passes or answers to `/var/log/nginx/edge-record.json` (the WAF's answer in `waf_status`, the
  site's status the WAF names in `X-Upstream-Status` in `site_status`; the edge hides that header from the
  client), relayed as `edge-<n> edge-record` into `logs-edge-<n>`, the record the judge reads. A drop-in restarts
  it on failure, and the infra reports ready only once `curl -fsk https://127.0.0.1:8443/healthz` answers.
- The sensor reads the router's `dmz` NIC: Suricata (`sensor.service`, the pinned image on the
  host network) captures on `dmz` with `af-packet`, so it sees the edge to the WAF in plain HTTP,
  with `X-Forwarded-For`, the requests the WAF then blocks included. The config is
  `deploy/suricata/suricata.yaml`; EVE has `xff` on (`mode: extra-data`,
  `deployment: reverse`), so ingest credits each alert to the client's address when the edge's 10.30.0.1 sent
  the request (`docs/ARCHITECTURE.md`, the alert path). The rule file is
  `/var/lib/suricata/rules/local.rules`, reloaded with `suricatasc -c
  reload-rules` (the device `cr-ids` in the topology). `cr-ids` names
  `container: sensor`, so rule validation (`suricata -T`), reading and writing
  the rule file and the reload all run through `docker exec sensor` on the
  infra; the host has only the `suricatasc` wrapper.
- The WAF's `slot-boot` routes it through the infra's `lan`, writes the target's address, makes the
  slot's own site (`SITE_UPSTREAM`, `SITE` and `SITE_SCHEME` in `/etc/slot.env`) nginx's default server,
  so a request whose `Host` is the router's public IP reaches that site, writes
  `/etc/nginx/slot/edge.conf` (`set_real_ip_from` the infra's `lan` address, `real_ip_header X-Forwarded-For`, and
  the `X-Forwarded-For` and `X-Forwarded-Proto` it passes on), and ships
  ModSecurity's audit log and nginx's JSON access log of every request
  (`/var/log/modsecurity/audit/audit.log`, `/var/log/nginx/access.json`) with
  rsyslog's `imfile` over tcp 514 to the infra's log server on `mgmt`. The
  defence files are the five `files:` of the device `cr-waf`:
  `/etc/nginx/modsecurity/crs/crs-setup.conf`, REQUEST-900 and RESPONSE-999
  under `/etc/nginx/modsecurity/crs/rules/`, and `/etc/nginx/defence/http.conf`
  and `server.conf`, reloaded with `nginx -t && nginx -s reload`.
- The infra's rsyslog relays the WAF's lines and its own EVE to the platform's
  collector, tcp 5140 over `cr-mgmt`, under the sender names `waf-<n>` and
  `infra-<n>`; the collector writes stack N's lines to `logs-N-*`, kali's command
  records to `commands-N` and the edge's record of every request to `logs-edge-N`,
  which the defender's Kibana space does not read. Every forwarding action on
  kali, the WAF and the infra has its own in-memory queue (`LinkedList`) and
  retries without end every 5 s, so lines sent while the collector restarts
  wait instead of being dropped (`docs/DECISIONS.md` 2026-12-15).
- The target VM boots the wargame's own image and serves its site on its
  `web` address and the wargame's `port` (`SITE_ADDRESS`, `SITE_PORT` in
  `/etc/slot.env`). The platform judges it only through the image's judge
  files `/opt/range/reset` and `/opt/range/check`, run as root over ssh.
- Every node takes its time from the platform's `cr-mgmt` address through a
  `systemd-timesyncd` drop-in (`/etc/systemd/timesyncd.conf.d/60-cr.conf`) its
  user data writes, and is ready only once its clock is within 100 ms of the
  platform's.
- The learner map is read from Neutron: the stack's networks and ports by the
  tag `cr.slot=<n>` (`sandbox/wiring.py`; the control ports are left out).

The refill's last step seeds each stack's sensor with its wargame's starting
rules through `sandbox.suricata.seed`: the `ids_rules` of its wargame's latest passed
version, read from the platform's store. A Player vs AI round's start then applies
its problem's posture over it; a `pvp` round has no problem and starts on the
slot as it is. Everything else a stack needs is in its images and its user data.

Secrets stay per round. w1's judge file `/opt/range/reset`, run at each
round's start, puts the customers' seed passwords back, gives every other
account a random one and prints every hash (§3.9, `docs/WARGAME-GUIDE.md`
4.1). w2's restores the site's data from the copy in its image, keeps the
customers' passwords and prints a new hash for every member (4.2).

The players' web terminals (`/vm-terminal/<side>/<round>/`, which nginx hands
to `platform/vm-terminal.sh cr-kali attack <round>`, `cr-waf defence
<round>` or `cr-infra ids <round>`) ssh to the VM's control address as the
management user and run `sudo -i -u kali` on Kali or `sudo -i -u analyst` on
the WAF or the infra, never a root
shell; the script opens only for a player whose round is running and which
holds a jump grant. When the round ends the platform revokes the grants and then
kills that round's tmux servers (`tmux -L <side>-<round> kill-server`,
`platform/sandbox/terminals.py`), which ends the shell and its ssh; nothing asks
again while a shell is open. A player's own ssh goes through the jump in
the platform container (§3.5). The learner on Kali has passwordless sudo, so
the attack player is root there all the same.

### 6.1 Slot refill

A range is built when a learner presses a wargame (`POST /api/allocations/`,
user-orders #190, `docs/DECISIONS.md` 2026-12-09). Under one lock the platform
takes, in this order:

1. a free stack of that wargame that stands ready (a ready count, or
   one left over) and is neither stale nor broken nor built on an earlier day
   (UTC+9): a stack whose digest no longer matches the
   plan, because a newer version of the wargame passed or a template, image or
   flavor changed, one Heat reports `*_FAILED` or with a server Nova reports
   `SHUTOFF` or `ERROR`, and one built before today's midnight UTC+9 (the w1
   seed dates its posts from the day the site started) is never handed to a
   press and counts toward no ready count; a server whose SSH did not answer
   (`SETTING_UP`) is not broken;
2. a free number already being rebuilt for that wargame: the allocation opens
   with `ready: false`;
3. the lowest number with no stack (none being deleted), no allocation and no
   refill running, when Nova's limits (`GET /limits`) still hold the four VMs,
   their cores and their RAM: the request itself asks Heat for the stack and
   the allocation opens with `ready: false`;
4. a number whose last build failed, a free stack of a wargame with no
   ready count, or a free stale, broken or earlier-day stack of the pressed wargame: it is
   deleted and built for the pressed wargame. A
   failed number whose build left no stack needs room in Nova's limits like
   step 3;
5. a free stack another wargame keeps ready (user-orders #259): it is
   deleted and built for the pressed wargame, and the fill builds that
   wargame's ready range again on the next number left empty. Only a
   press for rounds (`POST /api/allocations/`) takes this step; a staff
   check or try range stops at step 4. The number is held for the press,
   its build marked and its allocation written under the lock, before Heat
   is asked to delete the stack, so a fill that runs meanwhile cannot
   build on it.

When none is left it answers `503 range_quota_full` at once, or
`503 range_not_free_yet` with `retry_after` to a press for rounds while a number
nobody holds is being deleted or built; `range_unavailable`
stays for a short failure (the cloud not answering). Heat and Nova are read
before the lock, and Nova's limits only when the likely choice is a new stack;
when the choice under the lock needs a new stack that read did not expect
(another press took the ready one meanwhile), the press leaves the lock and
reads the cloud again, at most twice more, then answers `range_unavailable`.
The slot's timer in the platform process
carries the build on (stack ready, sensor seeded) and the allocation
turns `ready`; the range page shows 준비 중 with the time since the press and
follows the allocation's event stream (`/api/allocations/<a>/stream/`), which
sends a state each time the slot's build moves or the allocation closes; the
page reads the allocation again on each. A build measured alone takes 2 min 22 s to
2 min 39 s on the w1-board-v2 target and 2 min 33 s on w2-corp-v2 (about 4 min
on the earlier targets); three w1 presses at once took 5 min 19 s to 5 min
29 s, four at once 7 min 17 s to 7 min 35 s (2026-12-09); the target VM is
always last.

A learner holds at most one open range, a round under way or not: opening the
same wargame again answers `200` with that allocation, another wargame
`409 range_held` naming it; the check runs under the same lock, before and
after the OpenStack read. `GET /api/allocations/` lists every open range the
learner holds, with its rounds. Staff may hold several (`docs/DECISIONS.md`
2026-11-30 "One idle range per learner", 2026-12-04 "Review r31").

Closing an allocation, by its operator or because no heartbeat came for
`CR_ALLOCATION_IDLE_MINUTES` (30; `CR_BUILDING_IDLE_MINUTES`, 5, while it is
not ready), ends its open rounds and deletes its stack in the background;
the press of the next learner never waits for a delete, and a number whose
stack is still deleting is not taken. The refill started when the range was
taken; the close builds again only for a wargame still short of its ready
count, off the learner's path.
Leaving while the range builds deletes it the same way. A build that fails
(the refill reads `failed`) closes its allocation with
`closed_reason: range_build_failed`, which the range page shows, and deletes
the stack; the slot's timer that reads the failure closes it, and so does the next press. Every
VM of a new allocation is new, booted from the baked images, with the
target's pristine data: it gets a stack built for its press, or a ready one a
ready count built that nobody has held, and a press that takes a
number whose build failed, or one standing for another wargame, deletes the
stack there and builds a fresh one. What a round disabled or applied went with
the old stack.

A delete that does not finish stays owed: the number reads `deleting` until Heat
lists no stack for it. A delete call Heat refused or did not answer, a
`DELETE_FAILED` stack included, is asked again by the slot's timer after
30 s, then after twice as long each time, at most every 10 minutes; while Heat
reports the delete still running it is only watched, every 3 s for the first
300 s and at the retry times after that. A number whose delete
fails is never taken by a press and never reads `failed`. Acceptance checks that after a close the stack's WAF has another boot
id and lacks the file the last learner wrote.

A restart of the platform does not lose a refill: its state
(`starting` while the press asks Heat, `building`, `configuring`, `deleting`,
`idle` with the wargame it built, `failed`) is a file per slot under
`CR_SLOT_BUILD_DIR` (`/data/refill`, `slot-N.json`), and the startup sweep arms a
timer for every running one; a `starting` one fires only after 120 s, when
the press that claimed it is gone. A close holds its number `refilling` from
the moment it is decided until its stack is deleted or rebuilt; if the process
closing it stops in between, the timer armed at the hold's end (again at
startup) and `POST pool/` take the number over once the hold is 10 minutes old and no open allocation
holds it, and delete the stack or build it again as the close would have; a close that waits for a round's logs renews the hold while it waits, so a wait past 10 minutes (an Elasticsearch outage, up to 60 minutes after the round's end) is not taken over. Only
one of them returns the number: a return acts only while the number still holds
the very hold it was given, so a slow closer that finishes after a takeover does
nothing. A
press whose build fails after its range was left keeps the delete the close
asked for; it reads `failed` only if nothing else changed the number meanwhile.
A refill whose
stack does not stand within 30 minutes, or is not set up 12 minutes after it
stands, reads `failed` with the reason in `GET /api/staff/range/`, which keeps
that reason until a build of the slot ends well; `POST pool/` owes it again.

How long a stack takes to delete and to come back ready, so how long a stack
is away after a close, is **[unverified]**. The probe stack of 2026-11-18 (three
Ubuntu VMs on `dba.small`) reached `CREATE_COMPLETE` in 29 s and answered ssh
about 1 min 53 s after. The first pool fill of 2026-11-18 created the four
stacks at once with no image cached on com01: the 14 GB Kali image was copied
to com01 first, the other VMs were `ACTIVE` after about 4 to 5 min, and the
stacks reached `CREATE_COMPLETE` after about 12 to 13 min. The infra wrote
ready about 3 min after its boot, the target about 2.5 min after (cloud-init
finished at 151 s).

### 6.2 Teardown order

Delete the range stacks, then the fabric. `DELETE $P/pool/` first holds the
pool empty (the mark `pool-emptied` in `CR_SLOT_BUILD_DIR`, which a restart
keeps), so no fill, close or press builds a range for the pool until
`POST $P/pool/` or a ready count change takes the mark away. It then closes every
open allocation that holds a slot as `ended_by_operator`, its rounds ended and
read before its stack goes as at any close and no stack built again for the
pool, then drops every owed refill and deletes every slot stack; the staff API
deletes no single slot (an allocation's close replaces its own). Heat deletes a stack's servers,
ports and networks itself; the `cr-lan-` groups are not the stack's and stay
for the next stack. Each range VM's control port stands on
`cr-mgmt`, so `DELETE $P/fabric/` refuses while any server other than the
platform has a port on it; `bin/cloud down` waits until `GET $P/pool/` lists
no slot with a server first. Teardown also deletes the ports that no server holds
any more. Nova leaves the pre-created `cr-platform.mgmt` port standing when it
deletes a platform VM; the next `POST fabric/` attaches that port to the new
platform VM, so the platform keeps its `cr-mgmt` address, and deletes any
further detached port of that name. `DELETE $P/fabric/` deletes the `cr-lan-`
groups after the stacks (`fabric.LAN_GROUP_PREFIX`), and the groups `cr-range`
and `cr-build` if they are still there.

### 6.3 Keypair drift

The fabric compares the keypair `cr-platform` with the platform's
`/data/ssh/id_ed25519`. A new VM without the kept key makes a new key. Then
`POST fabric/` answers `503 range_drifted`, naming `keypair cr-platform holds
another public key`. The fix is to delete the range stacks and then the fabric
before you replace the VM. With `bin/platform-rebuild` the key is carried over
and nothing drifts. The public key is also in every stack's user data, so a
new key makes every stack stale.

### 6.4 The pool

`compute.max_ranges` is the most range stacks standing at once; it reaches the
platform as `CR_OPENSTACK_MAX_RANGES`. Left at 0, the platform reads it from
Nova's limits: the instances left after the platform and every other server
of the project that is no slot VM, divided by 4 (read again every 5 minutes;
24 instances with the platform and cr-dev standing give 5). `bin/cloud init`
prints the count the quota holds. Nova's limits do not count the compute
nodes' free vCPU, RAM and disk, and a member account cannot read them
(`openstack hypervisor list` and placement's `resource_providers` answer 403),
so a cloud whose nodes place fewer ranges than the limits hold sets
`max_ranges` to the number that fits: a press beyond it answers
`range_quota_full` at once instead of opening a range Nova fails with `No
valid host was found`. **(this cloud)** 4: five ranges built at once failed
the fifth's infra VM with `No valid host was found` (P6 acceptance,
2026-12-10) while four at once had built (2026-12-09). The count limits only new builds: a stack
already standing on a higher number, after an image builder or a second
platform VM lowered the count or `max_ranges` was set lower, is still listed,
still handed back by its allocation, and still deleted when it is closed. It
counts toward the count: a press or a pool fill builds a new stack only while
fewer stacks stand, or are being built or deleted, than the count, so a
standing slot 5 under `max_ranges: 4` leaves room for three more, not four.

The staff area's first screen (`/staff`) sets how many ranges stand ready for each wargame
before anyone presses ("대기 range", the wargame row's `ready_ranges`,
`PUT /api/staff/wargames/<id>/ready-ranges/`). Every count defaults to 1, a
wargame made on screen included, and migration `0037_ready_ranges_default_one`
raised every count at 0 to 1 (user-orders #244, 2026-12-21). A count of 0 builds
the wargame's ranges only when pressed. A count above 0 trades VMs standing idle
for no wait; `GET /api/staff/range/places/` answers the slots
holding a stack out of all slots and the vCPU and RAM the kept-ready ranges
take, and no screen shows it. The counts of all wargames together stop
at the slots less one when staff raise one, so a taken range always has a place
for its refill; only a wargame with a passed version counts. A new wargame's
default of 1 meets the same cap when its first version passes its check: it
keeps 1 only while the counts together stay within the slots less one, else it
drops to 0 and staff raise it when there is room.
A press for rounds with no number left takes the idle ready range of another
wargame (step 5 of §6.1), so one wargame can hold every slot: 4 on this cloud's
4 slots with w1 and w2 at 1, the fourth after Heat deletes w2's ready stack.
Taking a ready range starts its refill at once (after the response); the
pool is filled one fill at a time, also after a close, a count change, a passed
check (an imported version reaches the pool only once its check passes), a build or delete ending, a platform start and every
10 minutes, and each fill replaces a stale, broken or earlier-day stack.

- Stack N is `cr-slot-<n>`: four VMs and four networks (five subnets) of its own, N from 1 to
  `max_ranges`. A number is a place, not a wargame's.
- The platform keeps a stack for the life of its allocation (`Allocation.slot`
  holds its number).
- The collector writes each stack's syslog to `logs-N-*` (the edge's record to `logs-edge-N`). It tells the stacks
  apart by the sender's name (`waf-2`, `infra-2`). An allocation's rounds read their
  own stack's index.

To keep ranges ready, raise a count at `/staff`: a wargame short of its
count gets the lowest free numbers built for it at once. To lower a count,
lower it there: the fill deletes the free ready stacks above it, the lowest
numbers kept, and never one an allocation holds or one being built, including
one a learner presses meanwhile. `bin/cloud up` calls `POST pool/` too and
waits for the builds only while some wargame keeps a range ready. With every
count at 0, every free stack is deleted. To lower
`max_ranges`, lower it and run `up`;
`DELETE leftovers/` deletes the stacks numbered beyond it. By hand on a
standing platform:

```bash
curl -s -b jar -H "X-CSRFToken: $T" -H "Content-Type: application/json" -X PUT \
  -d '{"count": 1}' http://<platform>:8000/api/staff/wargames/w1/ready-ranges/   # one free number is built for w1
curl -s -b jar $P/                                     # slots[].refill.state running, then idle
```

On the VM range of 2026-10-12, two sessions of the old tree opened at once
took ranges 1 and 2, a third answered 409, and each session ingested only its
own case's alerts.

## 7. Verification

```bash
curl -s -b jar http://$ADDRESS:8000/api/staff/range/                       # signed in as in §5.6
curl -s -b jar -H "X-CSRFToken: $T" -X POST http://$ADDRESS:8000/api/staff/range/fabric/ | jq .clean
ssh ubuntu@$ADDRESS 'cd /opt/cr && CR_FINAL_CHECK=1 CR_PLATFORM_URL=http://'$ADDRESS':8000 bin/verify'
```

`bin/verify` runs `uv sync --frozen` and then the checkout's
`.venv/bin/python`. The platform VM creates `/opt/cr/.venv` with uv at first
boot (§5.1), and again after a sideload checkout. `bin/verify` restarts the
platform and prunes allocations, and the acceptance suite opens and closes its
own allocations, each close replacing a stack. Never run it against a stack that
someone is using.

`bin/verify --changed --live` runs only the acceptance modules that a change
reaches (`bin/acceptance --only`). `--fast` runs no acceptance.

Since 2026-10-17 the whole acceptance suite runs here (`docs/DECISIONS.md` "No
acceptance test is skipped on OpenStack"). Two full runs of the old tree were
made on the Heat range (2026-11-18); their numbers and causes are in this
file's and `docs/state/now.md`'s git history. The side split's ported suite
(`test/`, calling the API through `bots/rest.py`; `test_lesson.py`, `test_ready.py` and
`test_map.py` dropped, `docs/DECISIONS.md` 2026-11-20) has run on the cloud
since 2026-11-23; each run is a row of "Past deploys" in `docs/STATE.md`.

A change to a range VM role (`deploy/roles/<role>/` or a file it links, such as
`deploy/suricata/`) or to a wargame's target image reaches the range only through a new
bake (§3.6, `docs/WARGAME-GUIDE.md`). Range VMs boot from the Glance images `compute.images` names, and the
stack's digest covers those names and the flavors, not the images' content:
bake under a new name (`cr-<role>-bake2`), name it in `compute.images` (a
target image by its id in the `image` of a new version of the wargame), and with the new names
a plain `bin/cloud up` (§5.2, steps 4 and 7) finds every stack stale; each stack no allocation holds
is deleted and its refill builds it again. A change that alters the rendered template does the same
without a bake: `deploy/range/topology.yaml`, the declaration's origins, the
user data `sandbox/stack_plan.py` writes, or the template `sandbox/openstack.py`
renders. The sensor's rules need no bake: each refill seeds the sensor with the
`ids_rules` of its wargame's latest passed version, from the platform's store (§6).

**The first acceptance run on the OpenStack substrate**, 2026-10-11, on a range
built from scratch by `bin/cloud up` on the previous cloud (OPNsense 26.7 edge):
50 passed, 86 skipped, 6 failed, 4 errors. The run before the reset fixes gave 24
passed, 14 failed, 22 errors. We have since fixed or deleted what that run left:

- Tests that reached compose containers (`kali`, `corp-db`) now reach the
  session's hosts through `run_on_role`.
- WAF tuning (`PUT /api/sessions/<id>/waf/`) uses the WAF host's declared rule
  file, reload command and pid (`sandbox/crs.py` `Layout`), not the Docker image's.
- We deleted the compose-only checks on 2026-10-17.

Run time was 2,900 s: fixture setup 1,689 s, test bodies 1,179 s, teardown 27 s.
The slowest item is `test_disabled_rule`'s setup (578 s).

We checked live the same day:

- The edge's Suricata 8.0.6 loads the `conf.d/cr.yaml` include and `cr.rules`
  (4 of 4 rules).
- `suricatasc` is at `/usr/local/bin/suricatasc` with its socket at
  `/var/run/suricata-command.socket`, as the declaration names.
- The WAN pass rule is in pf.
- All of this survives a reboot. The edge answers again in about 30 s.
- Kali on Ubuntu has mitmproxy (8.1.1), mitmdump, nikto, ffuf, gobuster, whatweb,
  dirb with its wordlists, sqlmap, nmap, hydra and nc.
- A session close resets the range (§6.1). Close to READY measured 93 s.

We did not check whether that OPNsense edge survived an OPNsense update.

## 8. Known issues

- Related sections: no resize (§2.4), the TaaS override (§2.3), no Cinder,
  keypair drift (§6.3), and the quota the pool takes (§3.2).
- On the first `bin/cloud up` on this cloud (ML2/OVN, 2026-10-20) every name
  lookup on the range VMs of that time waited about 25 s, and `POST
  /api/range/configure/` answered 409 `container corp-wp is unhealthy`. With no
  `[ovn] dns_servers`, Neutron announced `127.0.0.53`, the resolver of the
  `neutron-server` host (§2). The hosts' systemd-networkd sent that address out
  of `ens3`, so each lookup timed out (`getent` took 24.6 s). WordPress's
  healthcheck, `wp core is-installed` with a 5 s timeout, took 29.2 s.
  - Fixed: `platform/sandbox/openstack.py` creates the `cr-mgmt` subnet with the
    DNS server `0.0.0.0`, which announces no resolver; after the fix `getent`
    failed in 0.03 s and `wp core is-installed` took 1.9 s. A range stack's
    own LANs have DHCP off and take their addresses from the config drive
    (§6). A fabric made before that fix keeps the old subnet: run `openstack
    subnet set --dns-nameserver 0.0.0.0 cr-mgmt`, then replace the range
    stacks (`DELETE $P/pool/`, then `POST $P/pool/`, §6.2) so that their VMs
    ask DHCP again.
  - A cloud admin can also set `[ovn] dns_servers`, which helps the cloud's other
    VMs. The product no longer needs it.
- A member user cannot create flavors or change quotas. Neither the
  platform's stack nor a range stack uses an admin-only Heat resource.
- `platform.ref` is required (example value `dev`; `--ref` overrides it). The VM
  sees only pushed commits.
- The project password is plain text in `/opt/cr/openstack-password` (0600,
  uid 10001) on the platform VM and in the platform container's mount of it,
  `/run/secrets/openstack_password`. It is in no container's environment.
- Kali's origin addresses exist only on its stack's `internet` LAN, a Neutron
  network with no router, so they never meet the Docker networks `compose.yaml`
  declares on the platform VM or any other stack. The platform reaches Kali only
  over Kali's control port on `cr-mgmt`, with ssh.
- The edge router holds no address on `web` and forwards nothing from `wan`
  (§6), so Kali reaches no target past the edge's nginx and the WAF by address,
  as `test/test_range_isolation.py` asserts. By name Kali reaches only its
  range's site, whose name the same test finds to be the router's public IP; the
  edge's nginx answers its 443.
- Fixed 2026-10-12 on the VM range of that time, after we measured it first.
  Kali had a `mgmt` port, and while every range port sat in one group an nmap
  from Kali found these open ports on `mgmt`:
  - the wargame host's 22, 80 and 8000 (`/internal/auth-users` answered 200 with
    every password hash)
  - the edge's 22, 80 and 443 (the OPNsense GUI)
  - the WAF's 22 and 80

  Today every range VM's control port on `cr-mgmt`, Kali's included, is in the
  group `cr-mgmt`, which admits only the platform's port and sends only to it
  and to DHCP (§3.5).
  `test/test_range_isolation.py` checks from Kali, the WAF and the board that none
  reaches the platform, the Internet or the metadata address; from Kali that it
  reaches the sites only through the WAF, that ping and traceroute to
  121.134.88.42 answer and a SYN scan finds the WAF's private address filtered,
  that nothing on `cr-mgmt` (every range VM's control port and the platform's)
  takes a connection, and that a frame from a MAC address Neutron did not give
  Kali's port is dropped (the pair `0.0.0.0/0` admits any source address; port
  security still binds the MAC); and that after a close the file the last learner
  wrote on the WAF can no longer be read on that slot.
- Names on the range VMs come from the image and from `/etc/slot.env`, not from
  Neutron: Kali's user data names the range's one site `w<n>.<site domain>` as
  the router's public IP (in `/etc/hosts` and cloud-init's hosts template), and
  the WAF's `slot-boot` writes the target's address and port from
  `SITE_UPSTREAM` at every boot.
- Operator machine on the same subnet as the cloud. Suppose the operator's
  Wi-Fi uses the same subnet as the cloud's addresses, and the cloud is reached
  over a tunnel (WireGuard or another VPN). The connected route then wins, and
  cloud addresses go out the Wi-Fi interface. Put /32 `AllowedIPs` for the cloud
  hosts in the tunnel, or run a proxy bound to the tunnel interface. Check the
  route before any cloud call.

## 9. Try it in one VM (VirtualBox or VMware)

This section is for checking that the product runs. It is not for operating it.
One Ubuntu 24.04 VM holds an all-in-one Kolla-Ansible cloud and this
repo's numbered steps. The 2026-10-20 trial ran 2026.1; the commands below use
2025.2 and were not run again. It follows the official quickstart [K1] and the
hypervisors' manuals [V1][W1]. Run end to end on 2026-10-20 (on a KVM host; the
VirtualBox/VMware settings themselves were not exercised). Nested KVM is
recommended; without it the cloud runs its VMs under plain QEMU, only slower
(§2.2).

### 9.1 The VM

- Ubuntu 24.04 Server with **8 vCPU, 40 GB RAM and a 250 GB disk** (allocated as
  needed). The 2026-10-20 trial used these sizes for the VM range of that time.
  The Heat range needs the platform VM and four VMs per range stack, so a
  one-VM trial keeps one stack ready (w1 1 at `/staff`, §6.4); what one
  stack takes on `dba.small` is **[unverified]**. The sizes come from these
  figures:
  - The platform VM needs 8 GB of RAM and 60 GB of disk with the example
    flavor (§3.2), and each range stack four times its role flavors. Nova counts RAM
    and disk one to one (`initial_ram_allocation_ratio` and
    `initial_disk_allocation_ratio` are 1.0 [N2]).
  - Kolla's own services need the quickstart's minimum of 8 GB and 40 GB [K1].
  - The rest of the disk is margin for Glance's images (the base image, the
    Kali base, the three role images, §3.6, and each wargame's target image) and
    Nova's cache of them.
  - Nova shares CPU 4 to 1 by default [N2].
  - The host needs more than 40 GB of RAM and 250 GB of free disk.
- The whole 250 GB must reach Nova. Ubuntu's guided storage makes the root
  logical volume at most 100 GiB of a disk this large. It leaves the rest of the
  volume group unused [S1]. Nova would then see about 100 GB, and the range VMs
  would fail with `NoValidHost`.
  - In the installer's storage step, edit `ubuntu-lv` to use the whole volume
    group.
  - On an installed VM, run `sudo lvextend -r -l +100%FREE
    /dev/ubuntu-vg/ubuntu-lv`. `df -h /` then shows about 245 GB.
- Turn on nested virtualization in the hypervisor's own setting. In VirtualBox:
  Settings, System, Processor, **Enable Nested VT-x/AMD-V** [V1]. In VMware
  Workstation: Processors, **Virtualize Intel VT-x/EPT or AMD-V/RVI** [W1].
- Give the VM two network adapters on the same network. The host must reach that
  network, and it must reach the Internet.
  - VMware Workstation: set both adapters to **NAT**.
  - VirtualBox: set both to **Bridged Adapter** on the host's wired interface. On
    the second adapter, under Advanced, set Promiscuous Mode to **Allow All**
    [V1].
- The commands below use the plan in the table. Replace it with your network's
  own values. In VMware Workstation, the Virtual Network Editor shows the NAT
  subnet, its gateway and its DHCP range. The pool must lie outside the DHCP
  range.

| | Example |
|---|---|
| Network | 10.10.10.0/24 |
| Gateway | 10.10.10.1 |
| First adapter (management, fixed) | 10.10.10.10 |
| Floating-IP pool | 10.10.10.20 to 10.10.10.99 |

After the install, find the adapters' names with `ip -br link` (here NIC1 and
NIC2). Give the first the fixed address and bring the second up with no address.
Put this in `/etc/netplan/60-kolla.yaml`, then run `sudo netplan apply`:

```yaml
network:
  version: 2
  ethernets:
    NIC1:
      dhcp4: false
      addresses: [10.10.10.10/24]
      routes: [{to: default, via: 10.10.10.1}]
      nameservers: {addresses: [8.8.8.8, 8.8.4.4]}
    NIC2:
      dhcp4: false
      dhcp6: false
      optional: true
```

The two settings do the following:

- `dhcp4: false` on NIC1 matters because the installer's own
  `50-cloud-init.yaml` merges with this file. Without the setting, it would
  leave a DHCP address and a second default route beside the fixed one.
- `optional: true` on NIC2 keeps boot from waiting for an address that the
  adapter never gets.

Kolla-Ansible runs its playbooks with sudo, and the deploying user must not be
asked for a password. Give that user passwordless sudo:

```bash
echo "$USER ALL=(ALL) NOPASSWD: ALL" | sudo tee /etc/sudoers.d/90-kolla
```

Install the quickstart's packages and check whether the CPU's virtualization
reaches the VM:

```bash
sudo apt update && sudo apt install -y git python3-dev libffi-dev gcc libssl-dev libdbus-glib-1-dev python3-venv cpu-checker
sudo kvm-ok          # "KVM acceleration can be used"
```

If `kvm-ok` says KVM cannot be used, set `nova_compute_virt_type: "qemu"` in the
`globals.yml` lines below instead of `"kvm"`. The VMs then run under plain QEMU
emulation: everything works, more slowly.

### 9.2 The cloud

These are the quickstart's all-in-one steps [K1], run in `~`:

```bash
python3 -m venv ~/kolla-venv && export PATH=~/kolla-venv/bin:$PATH && pip install -U pip
pip install git+https://opendev.org/openstack/kolla-ansible@stable/2025.2
pip install docker dbus-python
sudo mkdir -p /etc/kolla && sudo chown $USER:$USER /etc/kolla
cp -r ~/kolla-venv/share/kolla-ansible/etc_examples/kolla/* /etc/kolla
cp ~/kolla-venv/share/kolla-ansible/ansible/inventory/all-in-one .
kolla-ansible install-deps
kolla-genpwd
```

Append this to `/etc/kolla/globals.yml` (§2.2). The example file is all
comments:

```yaml
kolla_base_distro: "ubuntu"
network_interface: "NIC1"
neutron_external_interface: "NIC2"
kolla_internal_vip_address: "10.10.10.10"
enable_haproxy: "no"
enable_proxysql: "no"
nova_compute_virt_type: "kvm"
```

Then deploy. This step pulls the images from quay.io and is the long one. It
took 11 min 39 s on 2026-10-20. §2.1 gives the reasons for the extra `pip install`,
`--use-test-images` and `-i`.

```bash
kolla-ansible bootstrap-servers -i ./all-in-one
kolla-ansible prechecks -i ./all-in-one --use-test-images
kolla-ansible deploy -i ./all-in-one
pip install python-openstackclient -c https://releases.openstack.org/constraints/upper/2025.2
kolla-ansible post-deploy -i ./all-in-one
. /etc/kolla/admin-openrc.sh
```

### 9.3 The project, then this repo's steps

Stay in that shell as admin. Do these steps:

1. Create the external network on the second adapter's network, with the plan's
   subnet and pool (§2.5).
2. Create the platform flavor when the cloud has none that fits, and the range
   VM roles' flavor (§3.3). Raise the quota to the platform and four VMs per
   range stack (§3.2).

Then open a new shell, as the same user, so that the admin `OS_*` variables
from `admin-openrc.sh` are gone, and run README's install section: clone, then
`uv run bin/cloud init`, which signs in with `/etc/kolla/clouds.yaml` and makes
the project, the user and the base image, then bake the three role images
(§3.6) and each wargame's target image (`docs/WARGAME-GUIDE.md`) and run `uv run bin/cloud up`. The
clouds.yaml entry's `auth_url` is `http://10.10.10.10:5000`. The browser that
checks the result is the host's browser. It opens the floating IP that
`bin/cloud up` prints. The external network makes that address reachable on the
host's network.

## Sources

- [K1] Kolla-Ansible 2025.2 quickstart — https://docs.openstack.org/kolla-ansible/2025.2/user/quickstart.html
- [K9] kolla-ansible stable/2025.2 `ansible/post-deploy.yml` (writes `admin-openrc.sh` into `/etc/kolla`) and `ansible/roles/common/templates/admin-openrc.sh.j2` (the `OS_*` variables it exports) — https://opendev.org/openstack/kolla-ansible/src/branch/stable/2025.2/ansible/roles/common/templates/admin-openrc.sh.j2
- [K10] kolla-ansible `ansible/post-deploy.yml`, task "Template out clouds.yaml" (`dest: "{{ node_config }}/clouds.yaml"`, mode 0600; `node_config` defaults to `/etc/kolla` in `ansible/group_vars/all/common.yml`), and `ansible/roles/common/templates/clouds.yaml.j2`, whose first entry is `kolla-admin` (Keystone's public URL, the admin user and project, domain `Default`, `region_name`); the same on stable/2025.2 and unmaintained/2025.1 — https://opendev.org/openstack/kolla-ansible/src/branch/stable/2025.2/ansible/post-deploy.yml, https://opendev.org/openstack/kolla-ansible/src/branch/stable/2025.2/ansible/roles/common/templates/clouds.yaml.j2
- [K2] kolla-ansible stable/2025.2 `etc/kolla/globals.yml` — https://opendev.org/openstack/kolla-ansible/src/branch/stable/2025.2/etc/kolla/globals.yml
- [K7] Kolla-Ansible 2025.2, Libvirt guide (`nova_compute_virt_type`: kvm is the default) — https://docs.openstack.org/kolla-ansible/2025.2/reference/compute/libvirt-guide.html
- [K8] Kolla-Ansible 2025.2, Neutron networking (`neutron_external_interface` goes on `br-ex`, physical network `physnet1`; the page says an interface plugged into a bridge cannot hold a usable IP address) — https://docs.openstack.org/kolla-ansible/2025.2/reference/networking/neutron.html
- [K3] kolla-ansible stable/2025.2 `ansible/group_vars/all/neutron.yml` (`enable_neutron_taas: false`); TaaS added in 18.0.0 — https://docs.openstack.org/releasenotes/kolla-ansible/2024.1.html
- [K4] kolla-ansible stable/2025.2 `ansible/roles/neutron/tasks/config.yml` (the 2026.1 bug in §2.3 was measured on stable/2026.1) — https://opendev.org/openstack/kolla-ansible/src/branch/stable/2025.2/ansible/roles/neutron/tasks/config.yml
- [K5] Kolla-Ansible, OpenStack service configuration overrides — https://docs.openstack.org/kolla-ansible/latest/admin/advanced-configuration.html
- [N1] Nova configuration, `allow_resize_to_same_host` (default False) — https://docs.openstack.org/nova/latest/configuration/config.html
- [N2] Nova configuration, `initial_cpu_allocation_ratio` 4.0, `initial_ram_allocation_ratio` 1.0, `initial_disk_allocation_ratio` 1.0, `reserved_host_memory_mb` 512 — same page
- [N3] Neutron, DNS resolution for instances with ML2/OVN (`[ovn] dns_servers`, the host's resolvers as the fallback, and `0.0.0.0` announcing none), and `get_dhcp_dns_servers` in `neutron/common/ovn/utils.py` — https://docs.openstack.org/neutron/latest/admin/config-dns-res.html
- [V1] VirtualBox manual (nested virtualization, "Enable Nested VT-x/AMD-V"; bridged networking; promiscuous mode "Allow All") — https://www.virtualbox.org/manual/UserManual.html
- [S1] Canonical Subiquity, `subiquity/common/storage/sizes.py` (`scaled_rootfs_size`: "Use at most 100G of a large disk") — https://github.com/canonical/subiquity/blob/main/subiquity/common/storage/sizes.py
- [W1] Broadcom KB 389469, "Virtualized Intel VT-x/EPT is not supported on this platform" (names the Workstation setting "Virtualize Intel VT-x/EPT or AMD-V/RVI") — https://knowledge.broadcom.com/external/article/389469
- [H1] Heat `OS::Nova::Server` (`flavor_update_policy` RESIZE|REPLACE, default RESIZE; `user_data_update_policy` default REPLACE) — https://opendev.org/openstack/heat/src/branch/master/heat/engine/resources/openstack/nova/server.py
- [U1] Ubuntu 24.04 cloud images and their `SHA256SUMS` — https://cloud-images.ubuntu.com/noble/current/
- [U2] uv, Installation ("Request a specific version by including it in the URL"; release artifacts "can be downloaded directly from GitHub Releases") — https://docs.astral.sh/uv/getting-started/installation/; the 0.13.8 release and its `uv-x86_64-unknown-linux-gnu.tar.gz.sha256` — https://github.com/astral-sh/uv/releases/tag/0.13.8
- [U3] uv, Locking and syncing ("when `uv run` is used, the project is locked and synced before invoking the requested command"; `--frozen`: "To use the lockfile without checking if it is up-to-date"; "The `dev` group is special-cased and synced by default"; exact syncing removes unselected packages, "To retain extraneous packages, use the `--inexact` flag") — https://docs.astral.sh/uv/concepts/projects/sync/; Project configuration ("To target the system environment, set `UV_PROJECT_ENVIRONMENT` to the prefix of the Python installation", "on Debian-based systems, this is usually `/usr/local`") — https://docs.astral.sh/uv/concepts/projects/config/
- [O1] python-openstackclient, `keypair create` (`--public-key <file>`: "Filename for public key to add"; `--private-key <file>`: "Filename for private key to save") — https://docs.openstack.org/python-openstackclient/latest/cli/command-objects/keypair.html
