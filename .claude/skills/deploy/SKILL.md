---
name: deploy
description: "How to put a state of dev on the cloud in this repo: when a deploy is a refresh, a plain bin/cloud up, or a --replace rebuild of the platform VM. Use before any deploy."
---

# Deploying

While reviewing, a deploy refreshes the platform VM in place:
`uv run bin/cloud up --refresh --ref <ref>` moves its checkout to the ref,
pulls the ref's images and recreates the platform's containers, keeping the
store, the volumes and every file's owner. A changed role image, range
flavor, `compute.pool` or `compute.max_ranges` goes by a plain
`uv run bin/cloud up`, which writes them to the platform VM's
`/opt/cr/openstack.env` and recreates `platform`, and an idle
slot stack built from other images or flavors is built again. The deploy
that goes to gate 2, and a change of `deploy/openstack/platform.yaml` or the
platform flavor, rebuilds the VM: `bin/cloud up --replace`
(`bin/platform-rebuild`, then the pool converges; a slot stack rendered from
the same template, images and flavors stands through) (2026-12-02, the
user's ruling; 2026-12-08);
