---
name: deploy
description: "How to put a state of dev on the cloud in this repo: git checkout and bin/cloud up on the platform VM, what it restarts, and what stops it. Use before any deploy."
---

# Deploying

A deploy runs on the platform VM, in `/opt/cr`, as for anyone who installed the product:

```bash
ssh -i ~/.ssh/fsl_claude ubuntu@192.168.2.247
cd /opt/cr
git fetch origin && git checkout --detach <ref>
uv run bin/cloud up
```

`<ref>` is a commit of `origin/dev` or a tag whose images `images.yml` has published; `up` refuses another and names
the newest one that has them. A changed `cloud.yaml`, role image or host file (`deploy/host/`) goes by the same `up`.
What it does, step by step, is `docs/OPENSTACK.md` §5.2.

- Run it in `tmux` on the VM, so that the end of the session does not cut it. A run that was cut is run again: it goes on
  from what is there.
- `git checkout` changes the platform's code under the running container (`./platform` is mounted), so check out and run `up`
  in one go, never the checkout alone.
- A new version or a changed setting restarts the platform: the site is out for about a minute, and every Agent round ends as
  상대 Agent 멈춤, since the launcher restarts. `up` reads the held ranges first and stops with nothing changed while there is
  one. After such a stop run the `git checkout` its message names and wait for the ranges to be returned (`/staff/range`); `--interrupt` goes on over them and is for ranges that are your own or that the user said to cut off.
- `up` deletes the builder of a bake that is running, so wait for `bin/bake`.
- Never `chown -R` or `git clean` in `/opt/cr`: the secret files are uid 10001's, and `cloud.yaml`, `backups/` and the env
  files are not in git.
