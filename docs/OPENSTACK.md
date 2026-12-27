# OpenStack

This file says what this project needs from an OpenStack cloud and how to set
one up from nothing. It covers the cloud (Kolla-Ansible 2025.1 or later), the project,
the base images, `cloud.yaml`, the platform VM, the range and the checks. It
is written for an operator who rebuilds the cloud side or onboards a new cloud.
`README.md` has the install commands and the everyday operations. This file
has the detail behind them. §9 builds the whole cloud in one VM so you can check that it
works.

Words used in this file:

- **Range**: what the platform builds for training: one Heat stack per
  allocation on OpenStack, built when a learner presses a problem (§6.1).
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
  `deploy/roles/<role>/` with `bin/bake`.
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

## The install in short

An admin prepares the project, its quota, three flavors and the Ubuntu image, and the project gets a network and one Ubuntu
24.04 VM, the platform VM, with plain `openstack` commands (README "설치" 1 and 2). Everything after that runs on that VM, in
`/opt/cr`, the clone of this repository:

```bash
uv run bin/bake deploy/roles/kali      # and waf, infra, wargames/w1/image (§3.6)
uv run bin/cloud up                    # the platform, then the ranges (§5.2)
```

No other machine takes part (DECISIONS 2026-12-27). Nothing of the platform is compiled on the VM: it pulls the images
`.github/workflows/images.yml` publishes for the newest commit of each push to `dev` (§5.2 step 2).

The repo is a uv project: `pyproject.toml` at the root declares the platform's dependencies, the groups `infra` (Locust, for the
infra image), `dev` (pytest, pytest-django and `infra`) and `cloud` (openstacksdk, python-openstackclient, python-heatclient), and `uv.lock` pins them all. "When
`uv run` is used, the project is locked and synced before invoking the requested command" [U3], so `uv run bin/cloud` makes
or updates `/opt/cr/.venv` first and no separate `uv sync` is needed; `[tool.uv] default-groups` is `dev` and `cloud`.
`bin/verify` and the platform image install from the same lock with `uv sync --frozen` ("use the lockfile without checking
if it is up-to-date" [U3]); the image syncs into its system Python (`UV_PROJECT_ENVIRONMENT=/usr/local`, `--inexact` so the
image's own pip stays) from the lock bind-mounted into the build, and therefore builds from the repo root.

Steps below are tagged **[up]** where `bin/cloud up` does them and **[admin, once]** where an admin does them by hand.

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
store (postgres), Elasticsearch, Kibana, the collector and bots. `docker compose` pulls
prebuilt images: `cr-platform` and `cr-bots` from GHCR, PostgreSQL from Docker Hub, and Elasticsearch, Kibana and
Filebeat from docker.elastic.co (§2.6). Every acceptance test runs and passes on OpenStack
(`docs/DECISIONS.md` 2026-10-11, which replaced the 2026-10-08 spec's
"OpenStack work, not MVP").

The cloud therefore holds the platform VM and four VMs per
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
- Glance v2: list and read the images (§3.6).

The project uses no Cinder, Octavia or Designate.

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
own network's (§5.1), and `deploy/image/prepare.sh` sets a target image's Docker to
its builder's.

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
`flavor_update_policy: REPLACE` is set [H1], so the platform deletes a range's stack and creates it again. The platform VM
takes another flavor as a lost one is replaced (§5.3).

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

`provider` is `EXTERNAL` in README "설치" 2. The gateway must be a real
router that reaches the Internet. The pool must hold only addresses that nothing
else on that network uses. Each floating IP and the gateway address of each
tenant router come from the pool.

### 2.6 Internet egress

The router gives the platform VM's network source NAT to the Internet. The hosts below must be reachable through it. If you filter with
an allowlist, also allow the hosts the registries redirect to.

The Ubuntu role bakes install from the Kakao mirror (`http://mirror.kakao.com/ubuntu/`, every pocket, `noble-security`
included) instead of the archive; the platform VM keeps the mirror its own image names. Both try `apt-get update` and their
install up to ten times, 15 s apart, and the install decides each try. On 2026-11-17 two of the archive's servers
(91.189.91.94 and .95) answered 404 for `dists/noble/Release` for more than half an hour while the others answered 200, and
the same day the Kakao mirror's `InRelease` was hours older than one of its indexes, so that `apt-get update` exited 100 on
every try although the install those indexes allow worked.

| Who | Reaches | For |
|---|---|---|
| platform VM (`bin/cloud`, `bin/bake`, the timers of §5.1) | the cloud's API; Ubuntu's archive; astral.sh; github.com; pypi.org and files.pythonhosted.org; ghcr.io; Docker Hub; docker.elastic.co; geoip.elastic.co; api.anthropic.com; cloud-images.ubuntu.com, cloud-images-archive.ubuntu.com and kali.download; acme-v02.api.letsencrypt.org only when it ends its own public TLS | the openstack CLI; Docker, chrony, certbot and qemu-utils; uv; the repository; `uv run`'s sync; `cr-platform` and `cr-bots`; PostgreSQL; Elasticsearch, Kibana and Filebeat; `bin/fetch-geoip`; the Agents; the base images a bake uploads (§3.6); that TLS certificate (§5.7) |
| a builder baking a role image (`deploy/roles/<role>/install.sh`, §3.6) | mirror.kakao.com (Ubuntu roles), Kali's apt mirror (kali); github.com and nginx.org (waf); Docker Hub, pypi.org and files.pythonhosted.org (infra) | the role's packages; ModSecurity, its connector, nginx's source and CRS; `jasonish/suricata` and Locust |
| a builder baking a wargame's target image (`bin/bake <folder>`, §3.6) | mirror.kakao.com (Ubuntu), the registries its `compose.yaml` names, and whatever its `install.sh` downloads | the site's packages and container images |

Of a range stack only Kali reaches the Internet, so a learner installs tools with `apt`, `git` or `pip`. None of the stack's
LANs has a Neutron router. The fabric's router `cr-outside` joins `cr-mgmt` at its last address (10.31.0.254) and does source
NAT to the external network. Kali's control port is also in the group `cr-outside`, whose egress goes to every address but
10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16 and 169.254.0.0/16, so root on Kali reaches no private network, no other range and no
metadata address through it. Kali's `slot-boot` keeps the range's router on the `internet` NIC and sends the rest through
`cr-outside`; its names come from 8.8.8.8, then 1.1.1.1. The WAF, the infra and the target have no way out: their control ports
reach only the platform and DHCP (§3.5). `test/test_range_isolation.py` checks both (§8).

## 3. Project, user, quotas, flavors, keys, groups, images

An admin does §3.1 to §3.3 once, on the controller node after `source /etc/kolla/admin-openrc.sh` [K1][K9], or in Horizon;
the commands are README "설치" 1. The product signs in as the project's own user, never as admin.

### 3.1 Project and user [admin, once]

The project and its user are `fsl-range`, and the user has the role `member` on the project. Its password is a random one
README's commands put into `~/dba-clouds.yaml` on the controller node, which is copied to the platform VM as
`~/.config/openstack/clouds.yaml` (§4).

**(this cloud)** The project and the user sit in the domain `fsl` (id `c72af53edecb4e31a5645fdd9a07f0f9`), so the clouds.yaml
entry sets `user_domain_name` and `project_domain_name` to `fsl`. The project has the id `3c82e428f6cc4997949a89f5fdee68c7`.

### 3.2 Quotas [admin, once]

| Who takes it | VMs | vCPU | RAM |
|---|---|---|---|
| the platform VM, `dba.platform` | 1 | 2 (4 for 4 ranges at once, §3.3) | 8 GB |
| each range, four `dba.small` | 4 | 4 | 8 GB |
| `bin/cloud up`, one `dba.small` from each role image for a moment (§5.2) | 3 | 3 | 6 GB |
| `bin/bake`, one builder (kali's is `m1.medium`) | 1 | 2 | 4 GB |

`up` and a bake do not run at once (§3.6), so a project needs the first three rows: 12 VMs, 13 vCPU and 30 GB for 2 ranges,
20 VMs, 23 vCPU and 46 GB for 4. With `compute.max_ranges` at 0 the platform reads the number of ranges from the same
quota: the instances left after its own VM, divided by 4 (§6.4), which gives 2 and 4.

- Security groups: `default`, the platform VM's own, `cr-bake`, the fabric's four and three `cr-lan-` groups for any number
  of ranges (§3.5) make 10, which is Neutron's default quota, so README sets it to 20. `cr-outside` holds 40 rules; the default
  quota is 100 rules.
- The external network gives one address to the router `cr-outside`.
- Each range stack also has four networks, five subnets (the `internet` LAN holds two) and 12 ports of its own (§6). The
  fabric holds one network, `cr-mgmt`, with one subnet.
- Nova has no per-project disk quota. The flavor disk of every VM is space that the compute node's instance storage must
  have, at a disk allocation ratio of 1.0 [N2].

**(this cloud)** The quota is 32 cores, 81920 MB of RAM, 24 instances and 30 security groups. The compute node places four
ranges beside the platform VM and one more VM; `compute.max_ranges` is 4.

### 3.3 Flavors [admin, once]

A member user cannot create flavors.

| Flavor | Use | Notes |
|---|---|---|
| `dba.platform`, 2 vCPU, 8 GB, 60 GB | platform VM | `up` refuses less than 2 vCPU, 8 GB and 40 GB. With 4 GB, the OOM killer once killed Elasticsearch when sessions stacked up (DECISIONS 2026-10-10). 2 vCPU carry 1 or 2 rounds; with 4 at once they stood at load 9 (DECISIONS 2026-12-25), so 4 ranges take 4 vCPU |
| `dba.small`, 1 vCPU, 2 GB, 30 GB | each range VM | `compute.flavors.<role>` in `cloud.yaml` names another for a role. Every role image has `min_disk` 30 GB. The target boots the wargame's own image, whose `min_disk` the target flavor must hold |
| `m1.medium`, 2 vCPU, 4 GB, 30 GB | the builder of the kali image | The bake writes its disk into the image as `min_disk`, so one of more than 30 GB, as Kolla's `init-runonce` makes it, needs a `dba.small` of the same size |

**(this cloud)** The platform VM runs on `dba.medium` (8 GB / 4 vCPU / 40 GB). With `dba.range` (16 GB / 6 vCPU / 60 GB)
only 3 ranges fit (DECISIONS 2026-12-25). A range VM keeps its flavor until its stack is replaced, and a new flavor name
makes every stack stale (§6).

**(this cloud)** With no round running, a `dba.small` target VM (1967 MB of RAM) uses about 890 MB and leaves about 1080 MB
(`free -m`, 2026-12-05). Its containers measured with `docker stats` the same day:

| Container | Used | compose limit |
|---|---|---|
| board | 137 MiB | 512 MiB |
| board-db | 472 MiB | 768 MiB |

### 3.4 Keypairs

- The operator's, `dba` in README, is the one the platform VM boots with. Nothing in the product reads it; call it anything
  but the two names below.
- `cr-bake` is `bin/bake`'s own. It makes `~/.ssh/cr-bake` on the platform VM and the Nova keypair of that name when they
  are missing, and replaces a keypair `cr-bake` that holds another key, as one from an earlier platform VM does.
- `cr-platform` is the platform's own range key. `POST /api/staff/range/fabric/` makes `/data/ssh/id_ed25519` in the platform
  container when it is missing and imports it. Every range VM boots with it (`key_name`), and each node's user data gives its
  public key to the management user (§6). Never create this keypair by hand. §6.3 covers a mismatch between the two.

### 3.5 Security groups

| Group | Made by | Rules |
|---|---|---|
| the platform VM's own, `dba` in README | the operator | tcp 22, tcp 8000, tcp 2222 (the Kali jump) in; tcp 80 and 443 too when the VM ends its own public TLS (§5.7) |
| `cr-bake` | `bin/bake` | on a builder; tcp 22 in from the platform VM's subnet |
| `cr-reach` | fabric | on the platform's `cr-mgmt` port; nothing in except udp 123 (NTP) from members of `cr-mgmt`, and tcp 5140 (the collector) and tcp 5141 (the boxes' notices) from members of `cr-senders` |
| `cr-mgmt` | fabric | on every range VM's control port; all IPv4 in, only from members of `cr-reach` (the platform's `cr-mgmt` port); out only to members of `cr-reach` and to udp 67 (DHCP) |
| `cr-senders` | fabric | also on each stack's infra control port, the only sender the collector and the notice port take; no rule in; out only to members of `cr-reach` and to udp 67 |
| `cr-outside` | fabric | also on each stack's Kali control port; no rule in; out to every IPv4 address but the private ranges and 169.254.0.0/16 (40 rules, `fabric.outside_networks`) |
| `cr-lan-<digest>` | the platform, before it creates a range stack | one per distinct LAN rule set, shared by every stack; `<digest>` is the first 12 hex of the rules' SHA-256. Three for w1 and w2 alike: all IPv4 in (`internet`, `dmz`), all in from 10.30.128.0/24 (`web`), tcp 514 from 172.29.0.0/24 (`mgmt`) (§6) |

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

`DELETE fabric/` deletes the `cr-lan-` groups after the
range stacks (§6.2).

The console's site pane is `/site/<round>/<host>/` on port 8000, proxied to
`training/round/site.py`. An attack player's request goes over an ssh
stream (over `cr-mgmt`) to the allocation's Kali VM, through
`training/attack/actions.send` from the current origin; a
defence player's request goes from the infra VM, which sends it from a customer address with the
allocation's browse marker, to the edge's HTTPS as the customers' requests do.

Port 2222 is the jump for the Agents' and `bin/acceptance`'s ssh to their box: an sshd that
`platform/entrypoint.sh` starts inside the platform container, beside ttyd,
from `sandbox/jump.py`'s config (`python -m sandbox.jump`). It takes only the
user `jump`, by public key, with no shell, no TTY and only local forwarding;
each key's line is
`restrict,port-forwarding,permitopen="<the box's control address>:22"`.
`GET /api/rounds/<round>/attack/terminal/` issues the attack player a key for
Kali's `kali` user, and `GET /api/rounds/<round>/defence/waf/terminal/` the
defence player a key for the WAF's `analyst` (§3.7), who may write only the defence's WAF files, and
`GET /api/rounds/<round>/defence/ids/terminal/` a second key for the infra's `analyst` (§3.7), who may write
only the sensor's rule file; each answer
carries the private key once, with the jump's host and port, and puts the
public key into the box account's and the jump's `authorized_keys`; the box
account's file is edited as that account, not as root, so a link it planted
in its home reaches only what it could already write. The
round's end revokes both. Each box's control port takes tcp 22 only from the
platform's group, so no floating IP is needed per box.

The range has no Internet, so the platform is its only time source.

- The platform VM runs chrony. `up` writes `allow <network.mgmt>` and `local
  stratum 10` for it (§5.1), so the platform keeps serving its own clock if it loses its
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
  `/var/lib/cr/clock` (`docs/DECISIONS.md` 2026-12-16). A new platform VM keeps that
  address: the fabric attaches the detached `cr-platform.mgmt` port to it (§6.2).

### 3.6 Images

Glance holds these kinds of image:

| Image | How it gets there |
|---|---|
| the bases: `ubuntu-24.04`, `cr-kali-base` (the kali role) and `ubuntu-22.04-20240726` (w2) | the admin uploads `ubuntu-24.04` for the platform VM; `bin/bake` downloads, checks and uploads one Glance does not hold (below) |
| the role images, `<role>-<date>-<time>` (**(this cloud)** names in `docs/state/now.md`; `cr-<role>-bake<n>` were named by hand before 2026-12-24) | `bin/bake deploy/roles/<role>`, once per bake, which names it in `compute.images` |
| each wargame's target image, `<folder>-<date>-<time>` | `bin/bake <folder>`, once per bake (`docs/WARGAME-GUIDE.md`); or any image uploaded to the project by hand; picked as the wargame's image on the staff screen, which makes a new version |

The range VMs boot from the baked images and download nothing at boot; only `/etc/slot.env`, the management user and the time source come
in their user data (§6).

`up` looks both kinds up by one rule: an image `cloud.yaml` or an example's `wargame.json` names that is not `active` in the
project gives way to the newest active `<role>-<date>-<time>` or `w<n>-<date>-<time>`. So a new platform VM finds the images
an earlier one baked, and nobody copies an image id.

The staff screen offers the project's `active` images, newest first (`GET /api/staff/images/`,
`sandbox/openstack.py` `images`), of any operating system. Two kinds are left out: an image another one was made from
(Nova writes it into a snapshot as `base_image_ref`), and an image whose name, digits aside, is a role image's (a name in
`compute.images`, or `cr-<role>-bake1`), so earlier bakes of a role go with the one in use. What the rule gets wrong: a
base nothing was made from yet is offered, and so is a role image whose name was given in another form than the
ones in use; a target image another target was made from is not offered, and neither is one another project owns.
**(this cloud)** On 2026-12-24 it offers 18 of the 36 active images, every one a target, and leaves out `cirros-0.6.3`,
`ubuntu-24.04`, `ubuntu-22.04-20240726`, `cr-kali-base` and every `cr-<role>-bake<n>`.

**The bases.** When Glance holds no image of the folder's `base`, `bin/bake` takes its address from `deploy/bases.yaml` or
from `base_url` and `base_sha256` of the folder's `image.yaml`, compares the download's SHA-256 with the one given there or
with the `SHA256SUMS` beside the file, and uploads it as qcow2 into the project. Kali's archive holds one raw disk of 25 GB,
nearly all zeros, which `cp --sparse=always` writes as 1 GB and `qemu-img` (installed when missing) converts; by hand those
steps took 3 min 30 s and 2 GB of disk on 2026-12-26. An image of that name that is not `active` (an upload cut short leaves
it `queued`) stops the bake with the `openstack image delete` that removes it. A later Kali was not tried.

**The role images.** Each `deploy/roles/<role>/install.sh` runs as root on a
builder VM that has egress, is idempotent, and ends by clearing cloud-init and
the machine id, so every range VM booted from the snapshot is a new instance.
The role's boot units wait for `/etc/slot.env` (`ConditionPathExists`), so they
do nothing on the builder. A few files in a role directory are links into the
repo or into the WAF's role; `bin/bake` copies what they point at.

| Role | Base | What the image holds |
|---|---|---|
| `kali` | the Kali base | `kali-linux-headless` and the attack tools (nmap, sqlmap, nikto, whatweb, ffuf, gobuster, hydra, dirb, mitmproxy and others); auditd recording the `kali` account's `execve` and rsyslog shipping `audit.log` to 121.134.88.42:514/tcp; `command-heartbeat.timer`, `command-mark`; `set-origin`, `slot-boot`; a key-only `kali` user with bash and passwordless sudo; cloud-init on every boot (`docs/TROUBLESHOOTING.md` "A Kali VM booted without cloud-init"); the trimmed cloud-init, `quiet` on the kernel line with the initramfs kept (Kali's cloud kernel has `CONFIG_VIRTIO_BLK=m`), and dhcpcd's `nodelay`, `noarp` and `reboot 0` |
| `waf` | `ubuntu-24.04` | nginx 1.24 from Ubuntu, ModSecurity 3.0.16 and its nginx connector built from release tarballs checked by SHA-256, CRS 4.25.1, `modsecurity.conf` and `sites.conf`, the defence files `/etc/nginx/defence/http.conf` and `server.conf`, rsyslog, nftables, the scratch CRS test (`probe.conf`, `probe-upstream.py`, `/var/lib/cr-crstest`), the `analyst` account (§3.7), the `nginx` reload wrapper, and `slot-boot`, which writes `/etc/nginx/slot/` from the slot's `SITE_UPSTREAM`, `SITE` and `SITE_SCHEME` |
| `infra` | `ubuntu-24.04` | nftables, conntrack, tcpdump, ethtool, rsyslog, nginx (the sites' TLS front, `edge.conf`) with `edge-certificate`, Docker with `bridge: none` and no iptables, the pinned `jasonish/suricata` image, the `suricatasc`, `suricata` and `tcpdump` wrappers, `edge.nft` with the `pool` and `spent` sets, `log-relay.conf`, the offline rule test's folder `/var/lib/cr-ruletest`, Locust, pinned with hashes (`locust.txt`) in `/usr/local/lib/locust`, with the `locustfile.py` that sends the normal traffic and its account `cr-users`, `sensor.service`, `slot-boot` and the `analyst` account (§3.7) |

A platform and role images from different commits can disagree on the boxes'
notices (`cr_notice`): with no ready notice each build waits its whole deadline
(`slot_builds.WAIT`, 1800 s). When a commit changes both, bake the roles before
deploying it.

The Ubuntu roles point apt at the Kakao mirror, purge the packages no range VM
uses, and retry `apt-get` up to ten times (§2.6). Their cloud-init reads only
the config drive and runs only the modules a slot's user data needs, with no
`growpart` or `resizefs`: a role on a flavor with a larger disk than its image
leaves the rest unused. GRUB boots the kernel without the initramfs, and
cloud-init runs in one process. `docs/DECISIONS.md` 2026-12-20 "The WAF and
infra images boot with a trimmed cloud-init" has the measurements.

**`bin/bake <folder> [file ...]`** makes every image, a role's from
`deploy/roles/<role>` and a wargame's target from any other folder. The folder
holds `install.sh`, or for a target `compose.yaml`, with the files they use and
`image.yaml`; a file that cannot be in the repo is given after the folder.

```bash
uv run bin/bake deploy/roles/waf
uv run bin/bake wargames/w2/image ~/site.tar.gz
```

| `image.yaml` | Meaning | Left out |
|---|---|---|
| `base` | the builder's image in Glance | `ubuntu-24.04` |
| `base_url`, `base_sha256` | where that image is downloaded when Glance holds none, a qcow2 file or Kali's `.tar.xz` | `deploy/bases.yaml` |
| `user` | the base image's login user | `ubuntu` |
| `port` | the port a target's site answers on | 80 |
| `values` | the command a target's `reset` runs to print what the attacker is after | the folder brings its own `range/reset` or `range/check` |
| `rotate` | the command `reset` runs before `values` at every round start, to make new values | the values stay the same from round to round |
| `flavor` | the builder's flavor | the role's, or `target`'s, in `compute.flavors` |

A Nova snapshot takes the builder's root disk as the image's `min_disk`, and
Heat refuses a range stack whose flavor has less disk, so the builder's flavor
is the range VM's own unless `image.yaml` names another. kali names `m1.medium`,
which has the same 30 GB and more vCPU and RAM for the package installs.

Run it on the platform VM: the builder goes on that VM's own network, the one its default route leaves by, and ssh goes to
the builder's own address. The bake makes its key pair and the group `cr-bake` (§3.4, §3.5) when they are missing. The
project needs one free instance (§3.2). The `clouds.yaml` entry comes from `cloud` in `cloud.yaml`.

1. It boots `bake-<image>` with the `cr_image` property (up to three tries),
   and waits for ssh (up to 900 s) and for cloud-init.
2. It copies the folder and the extra files to `/tmp/<name>/` and runs
   `install.sh` as root. For a target `deploy/image/prepare.sh` runs before it
   (the boot trim, and with a `compose.yaml` Docker and the site's images) and
   `deploy/image/finish.sh` after it (the start units and the judge files).
   `install.ps1` is refused: only Linux images are made.
3. For a role it checks what `install.sh` leaves for the range's boot: every
   unit of `IDLE_AT_BOOT` masked, no first-boot update, the role's
   `cloud-init.cfg` in place and `cloud-init-main` enabled, `quiet` on the
   kernel line, GRUB with or without the initramfs as `install.sh` sets it, a
   valid rsyslog configuration and dhcpcd's lines (kali), an empty machine id
   and no cloud-init instance.
4. For a target it reboots the builder and waits up to 600 s until the site
   answers on its port with a code from 200 to 499, and runs the site's
   `reset` twice, which must print a value each time; when no value changed
   between the two it says so and goes on. Then
   `deploy/image/seal.sh` removes the ssh host keys, the machine id, the
   builder's keys, shell histories, logs and the copied files, resets
   cloud-init, and checks that they are gone and that `/opt/range/reset` and
   `/opt/range/check` are root's with mode 700.
5. It stops the builder, snapshots it once Nova shows `SHUTOFF`, and deletes it
   once Glance shows the image `active`.
6. For a role it writes the new name into `compute.images.<role>` of
   `cloud.yaml` and changes no other line; `bin/cloud up` then rebuilds the
   ranges nobody holds. For a target it prints the image's id.

The image's name is the folder's name with the date and time (UTC+9); a folder
named `image` gives its parent's. The folder's commit is the image's `commit`
property, ending in `-dirty` when the tree had changes. The stack's digest
holds image names (§6, §7), so a new name is what makes a range stale; an older
image comes back by writing its name into `cloud.yaml` by hand.

A step that fails stops there with its reason and keeps the builder. When the
seal's checks failed, `openstack server reboot` brings ssh back, since
cloud-init runs anew. `DELETE /leftovers/` deletes every server that carries
`cr_image`, and `bin/cloud up` calls it on every run, so an `up` during a bake deletes its builder.

`server image create --wait` can end with no image. **(this cloud)** Two kali
snapshots were lost so on 2026-11-23 and 2026-11-24 while Glance's store had
7.9 GB free for a 14 GB image; check the store's free space before a kali bake.

**(this cloud)** Bakes of 2026-12-24 and 2026-12-25, before Locust went into the infra image: kali `install.sh` 2075 s and a snapshot of
475 s; the WAF 1489 s and 158 s; infra 312 s and 98 s;
w2 312 s and 78 s, 2.2 GB, 8 min 34 s from the command to the id.

### 3.7 The `analyst` account

`deploy/roles/waf/analyst.sh` makes the account that the defence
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

On the infra `deploy/roles/infra/analyst.sh` makes the same account for the sensor:

- it writes only `local.rules`, through an ACL (`u:analyst:rw`), because the
  sensor container's start chowns `/var/lib/suricata` to its own user, which
  keeps an ACL but not a group;
- `sudo` allows only `/usr/local/bin/suricata -T`, `/usr/local/bin/suricata -r`
  (a pcap read back), `/usr/local/sbin/tcpdump` and
  `/usr/local/bin/suricatasc -c reload-rules`, which copies the rule file into
  `/var/lib/cr-reloaded/ids`, refuses a copy with `config: logging` and loads
  that copy;
- `/etc/suricata`, `/var/log/suricata` and the rsyslog files keep no group or
  other write bit, and `/usr/local/share/slot`, `/var/lib/cr-ruletest` and
  `/var/lib/cr-reloaded` are root 0700;
- its nft fence takes packets on `lo` only to `127.0.0.0/8` and `::1`, because
  the infra's log relay listens on the host's own address and a packet to that
  address also leaves on `lo`.

### 3.8 Probe recordings

They come from the wargame check (`POST /api/staff/wargames/<id>/check/`,
`staff_wargame_check`): it builds a range of its own from the wargame's latest version, sends every
benign and attack request, and writes the recordings to `CR_PROBES` (`/data/probes/<id>/v<version>/` in
`compose.yaml`, on the `platformdata` volume), where a round of that version replays them. `bin/cloud up`
starts the check of the examples they import, and of an example that holds no passed version,
and waits for it, before it fills the pool, which keeps no range of a wargame with no passed
version. `bin/backup` archives `/data/probes` beside the store and restores it with the store. Each check's end
deletes the wargame's other folders there (`probes_trimmed` in `platform/training/content/wargames.py`): it keeps
the version just checked, the last two that passed (a check run again on the newest can fail, and learners then get
the one before it) and every version a round not judged yet names.

## 4. cloud.yaml

`cp deploy/openstack/cloud.example.yaml deploy/openstack/cloud.yaml` on the platform VM makes the settings file, which git
ignores. Only `platform.site_domain` has to be written: `up` refuses, with nothing changed, while it is empty. No secret goes
in it, only the name of the clouds.yaml entry that holds the password. `platform/sandbox/cloud_config.py` reads the file. It
refuses it before anything changes and names every problem by its dotted key: an unknown key, a missing one, an `mgmt`
network that overlaps another, a password written into the file. A key an earlier version read is named with the word that
nothing reads it any more, and `up` goes on.

The identity is the entry of the standard OpenStack client configuration, `~/.config/openstack/clouds.yaml`, that the key
`cloud` names. `bin/cloud` reads `auth.auth_url`, `auth.username`, `auth.password`, `auth.user_domain_name`, `region_name`
and `interface` (`public` when absent) from it for the platform, and stops before any change when the entry or one of them is
missing. It drops every `OS_*` variable from its own environment and runs the openstack CLI with `OS_CLOUD=<entry>` and
`OS_CLIENT_CONFIG_FILE=<that file>`, so a sourced RC cannot override the entry. The CLI needs `auth.project_name` and
`auth.project_domain_name` as well. `auth_url` is Keystone's base URL (**(this cloud)** `http://10.0.0.10:5000`); a trailing
`/v3` is dropped. The platform VM must reach the catalogue interface named, `public` here.

The password reaches `/opt/cr/openstack-password` (mode 0600, owned by uid 10001, the platform container's `cr`) through the
host script's stdin. Compose mounts that file read-only into the platform as the secret `openstack_password`. It is never on
a command line, in a log or in a container's environment. A new password goes into clouds.yaml, and the next `up` carries it.

| Key | Example | Used by |
|---|---|---|
| `cloud` | `fsl-range` | the clouds.yaml entry to sign in with |
| `platform.site_domain` | `""` (**(this cloud)** `range.fsl.aps.or.kr`) | the domain the ranges' sites stand under, so wargame 1 is `w1.<site domain>`. The names are answered only inside a range, from `/etc/hosts`, so no DNS record is made; `CR_SITE_DOMAIN`. A change makes every standing range stale, so each is built again |
| `platform.public_url`, `.trusted_proxies` | `""`, `[]` | optional; the address learners browse to, and the proxies in front of the platform (§5.7) |
| `platform.bot_runs` | `5` | optional; how many bot runs play at once (§5.1.1) |
| `compute.max_ranges` | `0` (**(this cloud)** `4`) | optional; the most range stacks standing at once; 0 reads it from Nova's limits (§6.4); set it when the compute nodes place fewer ranges than the limits hold; `CR_OPENSTACK_MAX_RANGES` |
| `compute.availability_zone` | `""` | every range VM; if empty, Nova chooses |
| `compute.flavors` | `kali`, `waf`, `infra`, `target` | §3.3. A role left out takes `dba.small`; `CR_OPENSTACK_FLAVORS` |
| `compute.images` | `cr-<role>-bake1` for `kali`, `waf`, `infra` | each role's Glance image, which `bin/bake deploy/roles/<role>` makes and writes here (§3.6); `CR_OPENSTACK_IMAGES` |
| `network.mgmt` | `10.31.0.0/24` | the fabric's `cr-mgmt`, where every range VM has its control port. It must be private and stay outside Docker's default local address pools (172.17.0.0/16 to 172.31.0.0/16 and 192.168.0.0/16, moby `daemon/libnetwork/ipamutils/utils.go`), `compose.yaml`'s networks, the declared origins and the platform VM's own network. A range stack's own LANs take their addresses from `deploy/range/topology.yaml`, the same in every stack (§6) |
| `backups.keep` | `1` | optional; how many store backups `backups/` keeps after a `down`, counting the new one (`bin/backup --keep`) |

## 5. The platform VM

### 5.1 What `up` makes of a stock Ubuntu VM

The operator makes the VM (README "설치" 2). `up` refuses one that is not Ubuntu 24.04 on x86_64, that is not a server of the
project clouds.yaml signs in to, or that is smaller than §3.3 says; it allows a tenth less, since a flavor's 8 GB shows as
7.8 GB inside. It reads the rest itself: the server's id from `/var/lib/cloud/data/instance-id`, the project's id and the
floating IP from Nova, the VM's own address and the network's MTU from the interface its default route leaves by.

`deploy/host/setup.sh` runs with sudo on every `up`. It writes a file only when it differs and restarts Docker or chrony only
when that service's own file changed, so a second run changes and restarts nothing:

1. The files of `deploy/host/etc/` go to `/etc`, `cr-tls-install` (§5.7) to `/usr/local/sbin`, and two are written from
   values: chrony's `allow <network.mgmt>` and Docker's MTU, which is the network's.
2. 4 GB of swap (`/var/swapfile`) when the VM has none, and Docker, chrony and certbot when one is missing (§2.6).
3. `cr-platform.service` is enabled: `docker compose up -d` at every boot. Every service in `compose.yaml` carries `restart:
   unless-stopped`: the daemon starts again a container that exits and, after a boot or a daemon restart, starts them itself
   before `cr-platform.service` does, in no `depends_on` order. The platform's container exits when `migrate` fails, so it
   starts again until PostgreSQL answers, and it starts its sweep and waitress once `set_up_elasticsearch` is done or has
   given up (five minutes when Elasticsearch refuses, up to 30 when it never answers) (`docs/DECISIONS.md` 2026-12-22, wave 8a).
4. The timers. `cr-geoip.timer` runs `bin/fetch-geoip` as `ubuntu` once a week; Elasticsearch reloads a changed `.mmdb`
   without a restart (`deploy/elastic/ingest-geoip/README.md`). `cr-backup.timer` runs `bin/backup --into /var/backups/cr
   --keep 14` at 04:00 UTC+9 as root with `UMask=0077` (`Persistent=true`, so a night the VM was off is caught up at the next
   boot). `cr-certbot.timer` renews a certificate of §5.7. Ubuntu's security updates run in one nightly window at 05:00 UTC+9
   (the drop-in of `apt-daily-upgrade.timer`, the one place the time is written) and never reboot by themselves; a pending
   reboot shows as `/var/run/reboot-required` (`docs/DECISIONS.md` 2026-12-10 "Platform VM updates run in a nightly window").
5. The secret files in `/opt/cr`, each made only when it is missing and never given another owner: `openstack-password`
   (§4), `bots-launcher-key` (32 random bytes, base64), the key the platform and the `bots` service share,
   `claude-oauth-token`, empty until an operator fills it (§5.1.1), all mode 0600 and uid 10001's, and `store-password`
   (mode 0640, uid 10001, gid 999): the platform reads it as uid 10001 and the `postgres` image as its user 999. A `chown -R`
   of `/opt/cr` takes them from the platform (`docs/TROUBLESHOOTING.md`).

`up` owns these lines of two files and keeps every other line, so a setting an operator adds by hand stays:

| File | Lines |
|---|---|
| `/opt/cr/.env`, which compose reads | `CR_PUBLISH` (the VM's own address: 8000 and 2222 listen on it, and the floating IP NATs to it), `CR_SYSLOG_PUBLISH`, `CR_PUBLIC_URL`, `CR_TRUSTED_PROXIES`, `CR_BOT_RUNS_MAX`, `CR_IMAGE_TAG` (the checkout's commit) |
| `/opt/cr/openstack.env`, which the platform's container gets | `CR_OPENSTACK_*` of the identity, the project, the VM and `cloud.yaml`, `CR_SITE_DOMAIN`, `DJANGO_ALLOWED_HOSTS` |

Setting `CR_PUBLISH=0.0.0.0` on the VM is an environment error (DECISIONS 2026-10-10).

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
stays with its runs queued. No backup holds this file, so a new platform VM starts with it empty. The token is the user's own login; every approved account may open a round
with a launched bot (DECISIONS 2026-12-03). How many bot runs play at once
(a bot round takes one run) is `platform.bot_runs` in `cloud.yaml` (5 in
`cloud.example.yaml`, 2 when left out, at most 8, the bot users of the bots
image): `up` writes it
into `/opt/cr/.env` as `CR_BOT_RUNS_MAX` (DECISIONS 2026-12-06), which both the
`bots` and the `platform` service read: a bot round's start answers
`409 bot_runs_full` while those runs are held (DECISIONS 2026-12-15). **(this
cloud)** `bot_runs: 5`, a `claude setup-token` token of the user's.

The `bots` service calls the platform by its compose name, so `up` writes
`platform` into `DJANGO_ALLOWED_HOSTS` beside the loopback names and the
floating IP.

### 5.2 `bin/cloud up` and `bin/cloud down`

```bash
cd /opt/cr
uv run bin/cloud up       # --interrupt goes on over a held range
uv run bin/cloud down
```

A first install, a new version (`git pull` or `git checkout <tag>` first), a changed `cloud.yaml`, a new role image and a new
VM with a backup are all the same `up`. It changes what differs, and a run that finds nothing different restarts nothing.
Every line it prints starts with the time in UTC+9.

1. It reads `cloud.yaml` and the clouds.yaml entry (§4) and this VM (§5.1), and refuses what is wrong with one message and
   nothing changed.
2. It takes the checkout's commit and refuses one whose `cr-platform` and `cr-bots` images are not on GHCR, naming the
   `git checkout --detach` that takes the newest earlier commit that has them. `images.yml` runs on a push to `dev`; for
   another ref start it by hand (`gh workflow run images.yml --ref <branch>`).
3. It looks up the role images (§3.6).
4. When a line it owns in `.env` or `openstack.env` would change, the version, the site domain and the images among them, the
   platform restarts, so it first asks `GET /api/staff/range/`. While an allocation holds a slot, whoever opened it, it prints
   each slot, its wargame and its allocation and stops; `--interrupt` goes on over them. The files may hold the new lines
   already while the old container still runs, when an earlier `up` was cut, so with no line to change it asks `docker compose
   up --dry-run` whether the platform would be made again. The container runs the code, `deploy/` and `wargames/` of its own
   image and mounts nothing of the checkout, so a `git pull` alone changes nothing on a platform that serves. A platform that
   does not answer holds nothing up, since that is when an `up` is needed.
5. It runs the host script (§5.1), and pulls the images of a new version while the old one still serves. A pull that fails
   changes nothing on the platform.
6. It starts PostgreSQL alone and restores a backup when one is owed (§5.3), before the platform's container starts, so no
   empty platform ever answers at the public address.
7. It writes the two files and runs `docker compose up -d --remove-orphans`, which recreates in the order of `depends_on` the
   containers whose image or settings changed. A restart cuts the site for about a minute and ends every round with a
   launched bot, since the launcher restarts too.
8. It waits for `/api/auth/csrf/`.
9. It sends `POST fabric/`, which stops on drift, and `DELETE leftovers/` (§5.5), which frees the quota of a builder a failed
   bake left before the next step needs it.
10. It boots one server from each role image that no active server of the project runs (`cr-warm-<role>`, on that role's flavor, with no network and the `cr_image`
   property), waits until each is `ACTIVE`, at most 30 min, and deletes them. Nova copies an image from Glance into the
   compute node's image cache, and converts it to raw unless `force_raw_images` is off, at the first boot of that image on
   that node, and the cache manager removes it once no server on the node has used it for `[image_cache]
   remove_unused_original_minimum_age_seconds` (86400 s by default). This step pays that copy before a learner's press does
   (DECISIONS 2026-12-21 「The first range on a new role image no longer copies it to com01」). A server that goes to `ERROR`
   stops `up` with Nova's fault.
11. It imports the example wargames (`wargames/w<n>/wargame.json`) into a store that holds no wargame version, live or
    deleted. An example whose image this project does not hold takes the newest one baked from its folder (§3.6), and one
    with none is left out with the command that makes it. When an import fails, it deletes again what this run imported, so
    the next `up` imports every example.
12. It checks each example whose version has not passed its check, printing the check's lines.
13. It sends `POST pool/`, which owes a refill to each wargame short of its ready count (set at `/staff`) and a delete to
    each free ready stack above it (§6.4). A stack that is stale, that failed, or that runs another wargame than the pool
    assigns its number is built again while its wargame is short of its count and deleted otherwise. When a count is above 0,
    it reads `GET /api/staff/range/` every 5 s until every slot's refill reads `idle`, for up to 30 min; a refill that reads
    `failed` stops `up` with its reason, and the next `up` owes that slot a refill again.

`up` signs in to the platform's API with no password: `manage.py staff_session`, run in the `cr-platform` container with
`docker exec`, prints the key of an hour's session of the first active staff account, and `up` uses it against the VM's own
address alone. Whoever runs that command is root on the VM already.

`down` names the ranges held and stops as `up` does, backs the store up into `backups/` (`backups.keep`), empties the pool
and waits until no slot has a server, because each range VM's control port holds `cr-mgmt`, deletes the fabric, removes the
containers and keeps their volumes, and disables `cr-platform.service`, so a reboot starts nothing. The next `up` starts the
platform on the store it had. The VM, its network and the images in Glance stay; README "운영" deletes the VM.

### 5.3 Backups, and a new platform VM

A new VM takes over from a lost one with README "플랫폼 VM 장애 복구": the VM is made again with the floating IP the old
one had, the backup's files go into `/opt/cr/backups/`, and `up` does the rest. `up` asks `bin/backup --owed`, which prints
the newest backup in `backups/` while the store holds no round data, and restores that one. A backup you do not want restored
is moved out of `backups/` first.

- The store goes in last. A restore that is cut short leaves the store empty, and the next `up` restores everything again.
- The jump host's keys, the session secret and the range key come from the `keys-` archive of the same stamp, so the ranges
  that stand take the new platform, and learners stay signed in.
- The old VM must be gone: Nova frees its `cr-platform.mgmt` port when it deletes the server, and the fabric attaches that
  port to the new one (`_attach` in `platform/sandbox/openstack.py`). The platform keeps its `cr-mgmt` address, which every
  range VM's user data names as its log collector and clock, so the digest of a standing range stays and the range stands
  through (§6).
- Elasticsearch's data, the Agent's token, `cloud.yaml` and the lines written by hand into `openstack.env` do not move.

`bin/backup` works like this:

- It runs a short bash program inside `cr-postgres` (`CR_STORE_EXEC`, default
  `docker exec -i cr-postgres bash -s`; the program goes in on stdin). The
  program writes `pg_dump -Fc` into a temporary file there, checks it with
  `pg_restore --list`, counts the rows of each table and streams the archive
  in 1 MiB chunks. It gives up only after 600 s with no data. The
  platform keeps serving: `pg_dump` reads one snapshot and blocks no writer.
- It keeps the archive as `backups/store-<UTC+9 time>.pgdump` only when it starts
  with the custom-format header and the store holds round data: a row in any
  table it counts other than `auth_user`, `training_wargame` and
  `training_wargameversion`, or more than the one account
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
  --rm --no-deps -T --user cr --entrypoint bash data -s`). The `data`
  service is the platform image over the `platformdata` volume, started only
  by these commands, so the backup works while `platform` is stopped. It keeps no Docker log: with one, a 305 MB archive wrote
  1 GB of log and the backup took 3 min 37 s (2026-12-25).
  When that archive is not taken, the store archive just kept is removed too
  and the backup fails, so the newest backup is never a store whose probes
  were lost. `--restore` puts the archive beside the store back into
  `/data/probes`; with none beside it (a backup taken before
  the probes were archived on 2026-12-10, or a file named by hand) it says so
  and leaves `/data/probes` as it was. `--keep` removes a probes archive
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
- When `CR_CERTIFICATES_EXEC` names a root shell on the platform VM (`bash -s`
  under sudo, as `up`, `down` and `cr-backup.service` give it), it also archives the VM's
  `/etc/letsencrypt` (the ACME account, the renewal settings and every
  certificate with its key) as `backups/certificates-<the same stamp>.tar`,
  0600; none when the VM holds no `/etc/letsencrypt`. When that archive is
  not taken, the store, probes and keys archives just kept are removed too and the
  backup fails, so the newest backup is never a store whose certificates were
  lost. `--restore` puts it back
  whole, without the lineage `range-sites` an archive from before 2026-12-27
  holds (the ranges' former public certificate, which nothing can renew), and
  runs the deploy hook `cr-tls-install` for every other lineage, so the
  platform's own certificate (§5.7) reaches the data volume again; without the
  variable it leaves the archive and says so. `--keep` removes it with its
  store.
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

The nightly backups lie in `/var/backups/cr`, on the VM alone, so README "백업과 복원" copies the last one off it every day. One
is restored on a VM that serves with `platform` stopped:

```bash
cd /opt/cr && sudo docker compose stop platform
sudo CR_CERTIFICATES_EXEC="bash -s" bin/backup --restore /var/backups/cr/store-<stamp>.pgdump
sudo docker compose start platform
```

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
`commands-N` is a plain index keeps it, unmanaged, until a new VM starts
Elasticsearch empty (`docs/DECISIONS.md` 2026-12-15 "Elasticsearch deletes
logs after 30 days").

A new bake reaches the range through `POST pool/` once `compute.images`
names it (a target image once `image` in its wargame's passed version does): the
stacks' digest changes, so every stack is stale: `POST pool/` rebuilds a free
stale stack from the new images while its wargame is short of its
ready count, then seeds its sensor, and deletes it otherwise (§6). A stack an allocation holds is deleted at
its close and built again only while its wargame is short of its count. By hand, signed in as in §5.6:

```bash
P=http://ADDRESS:8000/api/staff/range
curl -s -b jar -c jar -H "X-CSRFToken: $(awk '$6=="cr_csrf"{print $7}' jar)" -X POST $P/pool/   # builds up to each ready count, deletes free stale or surplus stacks
curl -s -b jar $P/            # slots[].refill.state: running, then idle (or failed with its reason)
curl -s -b jar $P/pool/       # each slot stack's servers, blocked and failures
```

### 5.5 What `DELETE leftovers/` removes

`bin/cloud up` sends it before `POST pool/`. It removes:

- range stacks numbered beyond a `compute.max_ranges` above 0
- image builders (servers carrying the `cr_image` metadata) an interrupted bake left, waiting until Nova has deleted them

Nothing here clears a cloud of the ranges before 2026-11-18 (the range host `cr-range`, its networks, its groups `cr-range`
and `cr-build`, its `cr_bundle` images): this cloud held none of them on 2026-12-24. A cloud that still runs one is taken
down with the `bin/cloud down` of the version that built it.

### 5.6 Sign-in and the stack's credentials

Every `/api/` endpoint but the sign-in routes and the main page's two lists
(`GET /api/problems/`, `GET /api/wargames/`) needs a signed-in session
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
`bots/signin.py` does this through `bots/rest.py` for
`bin/acceptance` and `test/` (`bin/cloud` needs no password, §5.2). They sign in
as `CR_ADMIN_USER` / `CR_ADMIN_PASSWORD`, by default `admin` / `123456`. With
curl:

```bash
curl -s -c jar http://$ADDRESS:8000/api/auth/csrf/ >/dev/null
T=$(awk '$6=="cr_csrf"{print $7}' jar)
curl -s -b jar -c jar -H "X-CSRFToken: $T" -H 'Content-Type: application/json' \
  -d '{"username": "admin", "password": "123456"}' http://$ADDRESS:8000/api/auth/login/
T=$(awk '$6=="cr_csrf"{print $7}' jar)   # the sign-in changed the token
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
   web server. The router forwards tcp 80 and 443 to the main web server and
   nothing to the platform VM: the main web server reaches its 8000 inside the
   network.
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
   from>]`, then run `bin/cloud up`. The platform's nginx takes
   the learner's address from `X-Forwarded-For` (`set_real_ip_from` each
   trusted proxy), so the rate limits, the sign-up and sign-in blocks and
   Turnstile's `remoteip` key on the learner, and passes `X-Forwarded-Proto`
   to Django only from a trusted proxy; from any other address both headers
   are ignored. Django takes the host and the CSRF origin from `public_url`
   and Kibana its public base URL; cookies set over https are Secure. Check:
   `curl -s https://<domain>/api/auth/csrf/` answers 200.
4. Turnstile: write `CR_TURNSTILE_SITE_KEY=<site key>` and `CR_TURNSTILE_SECRET=<secret key>` as two lines of
   `/opt/cr/openstack.env` on the platform VM, which `up` keeps, then `sudo docker compose -f /opt/cr/compose.yaml up -d
   platform`. `up` says so when either is missing. With both set, sign-up
   asks for the challenge and is open to every address unless
   `CR_SIGNUP_FROM` names networks. In the Turnstile widget settings, list
   the domain as its hostname.

**Alternative: TLS on the platform VM.** With no web server in front, the
platform's own nginx can end TLS; it stays off until a certificate is in
`/data/tls`, and `trusted_proxies` stays empty.

1. Point the domain's A record at the router's public address. Forward to
   the platform VM: tcp 80 and tcp 443. Do not forward 22, 2222 or
   8000.
2. Open tcp 80 and 443 in the platform VM's security group. certbot is installed, `cr-certbot.timer` runs `certbot renew` at
   00:00 and 12:00 (up to an hour later), and the deploy hook `/usr/local/sbin/cr-tls-install` copies the certificate into the
   data volume's `tls/` and reloads nginx when the platform runs. The
   container does not publish 80 and 443 by default (the main web server
   path needs neither); add `"${CR_PUBLISH:-127.0.0.1}:80:80"` and
   `"${CR_PUBLISH:-127.0.0.1}:443:443"` to the platform service's ports in
   `compose.yaml`.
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
   up`. 8000 keeps plain HTTP for the bots and internal use.
5. Turnstile as in step 4 above.

A new VM's `up` puts `/etc/letsencrypt` back from the backup's
`certificates-<stamp>.tar` and runs the deploy hook. A restore by hand (README "백업 복원") does it with
`CR_CERTIFICATES_EXEC="bash -s"` before `bin/backup`. Take the certificate again
with step 3 only when no such archive was restored.

### 5.8 The range sites' certificate

Every range's sites answer only over HTTPS, at the edge's nginx on cr-infra
(DECISIONS 2026-12-11). The platform signs their certificate itself, for
`*.<site domain>` (`platform.site_domain`, §4), and a deploy does nothing for
it (DECISIONS 2026-12-27).

```
platform container start: platform/range-certificate.sh
  -> data volume, range-tls/{ca,fullchain,privkey}.pem (0600, uid 10001)
  -> a range being built, at its configuration step; a ready range, when the platform starts
     1. ca.pem -> the system trust store of kali and of infra (update-ca-certificates)
     2. fullchain.pem and privkey.pem -> infra: edge-certificate (stdin) -> /etc/nginx/edge-tls -> nginx reload
```

The script keeps the certificate it finds when `ca.pem` signed it for the site
domain in force, and otherwise makes a new CA and certificate, both for ten years. The CA's own
key is deleted once it has signed that one certificate, so nothing else can be
signed in its name. A new platform VM makes a new pair, and the ranges that
stand take it when the platform starts. No backup holds it.

Kali's curl, wget and Python and Locust on infra check the
certificate against the system trust store. On a range's Kali, as `ubuntu`:

```sh
curl -sS -o /dev/null -w '%{http_code} %{ssl_verify_result}\n' https://w1.<site domain>/
```

The second number is 0 when the certificate was accepted.

| What you see | Why | What to do |
|---|---|---|
| `cr-platform` restarts again and again, and its log says `CR_SITE_DOMAIN` `is empty` | `/opt/cr/openstack.env` names no site domain | `platform.site_domain` in `cloud.yaml`, then `bin/cloud up` |
| a range's build fails with `was not set up in time: a box could not take the sites' CA` or `the edge router could not take the site certificate` | kali or infra refused it on every try until the build's time ran out | read the message after it, then build the range again |
| the platform logs `did not take the site certificate` for a ready range | the same, once, when the platform started | nothing at once: the edge serves the pair it had, and the range trusts that pair's CA too, because each CA is a file of its own there. `sudo docker restart cr-platform` with no round running tries again |

A platform VM made before 2026-12-27 keeps the former public certificate's renewal and the Cloudflare token for it. Remove
both once, on that VM, then delete the token in Cloudflare's dashboard:

```sh
sudo certbot delete --non-interactive --cert-name range-sites
sudo rm -f /root/.secrets/cloudflare.ini
```

## 6. The range (substrate openstack)

Everything goes through the platform's staff range API, as `fsl-range`; a
staff session calls it (`training/round/views.py`, tag `staff`).

- `GET /api/staff/range/` lists each slot, its wargame, the allocation that holds
  it and its refill state; `GET pool/` each slot stack's servers, what
  blocks it and its failures.
- `POST` makes the cloud match the plan: `fabric/` at once, `pool/` by
  owing a refill to each wargame short of its ready count and a
  delete to each free ready stack above it, which each slot's timer carries
  out; a stack an allocation holds is left as it is, and so is one being built
  unless its wargame's ready count is 0, and a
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
                                  # groups cr-reach/cr-mgmt/cr-senders/cr-outside, router cr-outside,
                                  # platform port cr-platform.mgmt
curl -s -b jar -H "X-CSRFToken: $T" -X DELETE $P/leftovers/ # stacks beyond max_ranges and left builders (§5.5)
curl -s -b jar -H "X-CSRFToken: $T" -X POST $P/pool/        # a wargame short of its ready count gets a free number built for it;
                                  # a free ready stack above its count is deleted; a stale or failed free stack
                                  # is built again for a wargame short of its count, deleted otherwise
curl -s -b jar $P/                # slots[].refill.state running, then idle, or failed with its reason
curl -s -b jar $P/pool/           # slots[].servers, blocked, failures
```

Notes:

- The platform finds the fabric's network by the tag `cr.segment.id=mgmt`, not
  by name. The fabric needs the Neutron `standard-attr-tag` extension, which is
  on by default. A network of any other segment is left alone.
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
  `slot-boot`; waf `slot-boot` and `nginx`; infra `slot-boot`, `sensor`
  and `nginx`),
  then touches `/var/lib/cr/ready`, or writes the units' status into
  `/var/lib/cr/failed`. The target touches `ready` once its site port answers
  TCP 2 s in a row, waiting up to 600 s, and writes the address and port into
  `failed` when it does not. The infra
  reports ready only once `suricatasc -c uptime` and the edge's
  `https://127.0.0.1:8443/healthz` both answer (its node's
  `answers:` in `deploy/range/topology.yaml`, tried for up to 300 s), because configure
  loads the baseline rules through that socket next. The platform asks each
  node over ssh and reports it
  `SETTING_UP` until one of the two exists. A node that wrote `failed` reads
  `SETUP_FAILED` in `GET pool/`, and a stack Heat reports `CREATE_FAILED`
  stands there under `failures` with Heat's reason. A refill
  (`sandbox/slot_builds.py`, advanced by the slot's timer) calls `ensure_slot` in
  `platform/sandbox/openstack.py`, which deletes a failed or stale stack, or
  one that runs another wargame than the pool assigns, and creates it again,
  then `configure_slot`, which seeds the sensor, has kali and the infra trust
  the sites' CA and hands the edge the site certificate (§5.8). Once kali, the WAF and the infra have sent `ready`, the refill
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
  stack is gone, until a build of that slot ends well. `POST pool/`
  skips every slot an open allocation holds; §6.4 has what fills the pool.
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
| `infra` | `cr-infra-bake1` (**(this cloud)** see §3.6): Ubuntu, nginx (the sites' TLS edge), nftables, Suricata (`jasonish/suricata`, pinned by digest), rsyslog, Locust for the normal traffic | the defence player as `analyst`, by the IDS terminal and its jump grant (§3.7) |
| `target` | the wargame's own image, `image` in its stored document (**(this cloud)** `w1-board-v9`, `w2-20261225-113211`), baked by `docs/WARGAME-GUIDE.md` | none |

- The subnets have DHCP off and no gateway, and no Neutron router stands on any
  of the stack's LANs. Every port has a fixed IP and keeps port security; the VMs boot with a config drive, whose
  `network_data.json` cloud-init configures the NICs from.
- Each node also has a control port on the fabric's `cr-mgmt`, in the group
  `cr-mgmt`; the infra's is also in `cr-senders`, the only group the collector
  takes tcp 5140 from (§3.5), and Kali's is also in `cr-outside`, its way to the Internet (§2.6). `cr-mgmt` and `cr-senders`
  send only to the platform's `cr-reach` and to DHCP, and `cr-outside` to no private or link-local address, so no range VM reaches the metadata address
  169.254.169.254 (§3.5).
- Each LAN's secured ports are in a security group that admits in from the
  LAN's subnets, from anywhere on a LAN where a port carries an address pair
  (`internet`, `dmz`), and on `mgmt` only tcp 514 from its subnet. Every stack
  uses the same addresses, so every stack has the same rule sets, and LANs with
  equal rules share a group. The adapter (`lan_groups` and `_lan_group_ids` in
  `platform/sandbox/openstack.py`) makes each group `cr-lan-<digest>` once, under
  a lock, before it creates a stack, and hands their ids to the stack; w1
  and w2 take the same three (§3.5). Since 2026-12-11 the edge sends into the dmz only from its own address,
  but its dmz port keeps the pair: without it the dmz LAN's group would differ from the internet's, and a fourth
  `cr-lan-` group would be one more to count against the quota (§3.2). The rules name CIDRs, not groups, and
  each stack's LANs are networks of its own, so a shared group opens nothing
  between stacks. Neutron enforces these outside the guest, so root in Kali or
  the WAF cannot change them. The pair `0.0.0.0/0` lets Kali send from any origin address; port
  security still binds Kali's port to the MAC Neutron gave it.
  `max_allowed_address_pair` is 10 on this cloud, so the 30 origin /24s cannot
  each be a pair.
- Kali's `slot-boot` adds the other origin addresses (30, one in each
  origin /24, the default origin's first) and a default route onlink via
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
  forwarded; ICMP is answered on `wan` and `mgmt`, and the only port taken from `mgmt` is tcp 514. Ping and traceroute from Kali to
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
  infra; the host has only the wrappers `suricatasc`, `suricata` and `tcpdump`.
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
version, read from the platform's store. Every
round's start loads them again and puts the image's WAF files back, or applies its problem's posture
where the problem sets one. Everything else a stack needs is in its images and its user data.

Secrets stay per round. w1's judge file `/opt/range/reset`, run at each
round's start, puts the customers' seed passwords back, gives every other
account a random one and prints every hash (`docs/WARGAME-GUIDE.md`
1.3). w2's restores the site's data from the copy in its image, keeps the
customers' passwords and prints a new hash for every member. A site made
with `image.yaml` alone gets new ones from its `rotate`.

The players' web terminals (`/vm-terminal/<side>/<round>/`, which nginx hands
to `platform/vm-terminal.sh cr-kali attack <round>`, `cr-waf defence
<round>` or `cr-infra ids <round>`) ssh to the VM's control address as the
management user and run `sudo -i -u kali` on Kali or `sudo -i -u analyst` on
the WAF or the infra, never a root
shell; the script opens only for a player whose round is running and which
holds a jump grant. When the round ends the platform revokes the grants and then
kills that round's tmux servers (`tmux -L <side>-<round> kill-server`,
`platform/sandbox/terminals.py`), which ends the shell and its ssh; nothing asks
again while a shell is open. An Agent's ssh goes through the jump in
the platform container (§3.5). The learner on Kali has passwordless sudo, so
the attack player is root there all the same.

### 6.1 Slot refill

A range is built when a learner presses a problem (`POST /api/allocations/`,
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
   wargame's ready range again on the next number left empty. A staff
   check and a try range take this step as a press for rounds does, their
   own wargame's idle range first. The number is held for the press,
   its build marked and its allocation written under the lock, before Heat
   is asked to delete the stack, so a fill that runs meanwhile cannot
   build on it.

When none is left it answers `503 range_quota_full` at once, or
`503 range_not_free_yet` with `retry_after` while a number nobody holds is
being deleted or built (the home page and the staff buttons that need a
range ask again for up to 5 minutes); `range_unavailable` stays for a short failure (the cloud not answering). Heat and Nova are read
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
groups after the stacks (`fabric.LAN_GROUP_PREFIX`).

### 6.3 Keypair drift

The fabric compares the keypair `cr-platform` with the platform's
`/data/ssh/id_ed25519`. A new VM without the kept key makes a new key. Then
`POST fabric/` answers `503 range_drifted`, naming `keypair cr-platform holds
another public key`. The keys archive of a backup carries the key to a new VM, and nothing drifts. With no backup, the ranges
that stand refuse the new platform: delete them and the keypair with the project's credentials, `openstack stack delete --yes
--wait $(openstack stack list --tags cr-range -f value -c ID)` and `openstack keypair delete cr-platform`, then run `up`. The public key is also in every stack's user data, so a
new key makes every stack stale.

### 6.4 The pool

`compute.max_ranges` is the most range stacks standing at once; it reaches the
platform as `CR_OPENSTACK_MAX_RANGES`. Left at 0, the platform reads it from
Nova's limits: the instances left after the platform and every other server
of the project that is no slot VM, divided by 4 (read again every 5 minutes;
24 instances with the platform and one other VM standing give 5). Nova's limits do not count the compute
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
numbers kept, and never one an allocation holds, including one a learner
presses meanwhile. One being built is left too, unless its wargame's count is 0. `bin/cloud up` calls `POST pool/` too and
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
ssh ubuntu@$ADDRESS 'cd /opt/cr && CR_PLATFORM_URL=http://'$ADDRESS':8000 .venv/bin/python bin/acceptance --only test_rule_changes'
```

`bin/acceptance` runs with the checkout's `.venv/bin/python`, which `uv run bin/cloud up` makes and syncs. The suite opens and closes its own allocations, each close replacing a
stack, and prunes them after a green run; it refuses to start while a round is
open.
`--only` names the modules a change reaches; all of them in one run need
`CR_FINAL_CHECK=1` (`CLAUDE.md`, "Verifying").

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
bake it with `bin/bake`, which names a role's new image in `compute.images` (a
target image goes in by its id in the `image` of a new version of the wargame), and with the new names
`bin/cloud up` (§5.2) finds every stack stale; each stack no allocation holds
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
- A member user cannot create flavors or change quotas. A range stack uses no admin-only Heat resource.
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
  one-VM trial holds one range: after README step 4 set `compute.max_ranges` to 1
  in `cloud.yaml`. None stands ready then, and the range is built when a learner
  presses; what one stack takes on `dba.small` is **[unverified]**. The sizes come from these
  figures:
  - The platform VM needs 8 GB of RAM and 60 GB of disk with the example
    flavor (§3.3), and each range stack four times its role flavors. Nova counts RAM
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

### 9.3 This repo's steps

Create the external network on the second adapter's network, with the plan's subnet and pool (§2.5), then run README
"설치" from its step 1 in that shell. The clouds.yaml entry's `auth_url` is `http://10.10.10.10:5000`. The browser that checks
the result is the host's: the external network makes the floating IP `bin/cloud up` prints reachable on the host's network.

## Sources

- [K1] Kolla-Ansible 2025.2 quickstart — https://docs.openstack.org/kolla-ansible/2025.2/user/quickstart.html
- [K9] kolla-ansible stable/2025.2 `ansible/post-deploy.yml` (writes `admin-openrc.sh` into `/etc/kolla`) and `ansible/roles/common/templates/admin-openrc.sh.j2` (the `OS_*` variables it exports) — https://opendev.org/openstack/kolla-ansible/src/branch/stable/2025.2/ansible/roles/common/templates/admin-openrc.sh.j2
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
- [U3] uv, Locking and syncing ("when `uv run` is used, the project is locked and synced before invoking the requested command"; `--frozen`: "To use the lockfile without checking if it is up-to-date"; "The `dev` group is special-cased and synced by default"; exact syncing removes unselected packages, "To retain extraneous packages, use the `--inexact` flag") — https://docs.astral.sh/uv/concepts/projects/sync/; Project configuration ("To target the system environment, set `UV_PROJECT_ENVIRONMENT` to the prefix of the Python installation", "on Debian-based systems, this is usually `/usr/local`") — https://docs.astral.sh/uv/concepts/projects/config/
