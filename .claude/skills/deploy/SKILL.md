---
name: deploy
description: "How to put a state of dev on the cloud in this repo: when a deploy is a refresh, a plain bin/cloud up, or a --replace rebuild of the platform VM. Use before any deploy."
---

# Deploying

While reviewing, a deploy refreshes the platform VM in place:
`uv run bin/cloud up --refresh --ref <ref>` moves its checkout to the ref,
pulls the ref's images and recreates the platform's containers, keeping the
store, the volumes and every file's owner. A changed role image, range
flavor or `compute.max_ranges` goes by a plain
`uv run bin/cloud up`, which writes them to the platform VM's
`/opt/cr/openstack.env` and recreates `platform`, and an idle
slot stack built from other images or flavors is built again. The deploy
that goes to gate 2, and a change of `deploy/openstack/platform.yaml` or the
platform flavor, rebuilds the VM: `bin/cloud up --replace`
(`bin/platform-rebuild`, then the pool converges; a slot stack rendered from
the same template, images and flavors stands through) (2026-12-02, the
user's ruling; 2026-12-08). `<ref>` is a branch, a tag or a full 40-digit commit.

Start a replace with `setsid nohup ... &` and a log file, so that the end of the
session does not cut it. A replace points the floating IP at the new VM before
it restores the store: on 2026-12-25 cr-dev went down between the two, and for 7
hours the public address served an empty platform with the first account's
default password. Since then the new VM listens on loopback until it has the
store, so a cut leaves the site shut. After any cut replace, before anything else, see whether
both `cr-platform` and `cr-platform-b` stand and follow `docs/OPENSTACK.md`
§5.3: when the new VM has no `/opt/cr/openstack-password`, the old one holds the
store and gets the address and its management port back.

A refresh cuts the site for about a minute and ends every Agent round as 상대
Agent 멈춤, since the launcher restarts; a replace is out for more than 10
minutes. Both, `down`, and a plain `up` that changes `platform.site_domain`
read `GET /api/staff/range/` first: while a range is held they name it and stop with nothing changed. Wait for the ranges to be
returned (`/staff/range`); `--interrupt` goes on over them and is for ranges
that are your own or that the user said to cut off. A platform that does not
answer stops neither.

After a refresh, check whether its second `docker compose up -d` recreated
`postgres` or `elasticsearch`, as any refresh that changes their part of
`compose.yaml` does. Why: the refresh recreates the platform first, and Compose
does not restart it when a service it depends on is recreated after it, so
its startup sweep ran against the old store. How far: it is
one restart of the platform with no round running, `sudo docker compose -f
/opt/cr/compose.yaml restart platform` on the VM; the check and its command
are in `docs/OPENSTACK.md` (the `up --refresh` paragraph). When unsure
whether they were recreated, restart it; what goes wrong when it is skipped
was not checked.
