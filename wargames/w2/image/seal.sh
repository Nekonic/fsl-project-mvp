#!/bin/bash
set -euo pipefail

rm -rf /tmp/w2 /etc/slot.env /var/lib/apt/lists/*
find /var/log/nginx -type f -exec truncate -s 0 {} +
sed -i '/^127\.0\.1\.1[[:space:]]/d' /etc/hosts
ldconfig
systemd-sysusers
journalctl --update-catalog
cloud-init clean --logs
truncate -s 0 /etc/machine-id
rm -f /root/.bash_history /home/ubuntu/.bash_history /home/ubuntu/.ssh/authorized_keys
fstrim /
systemd-run --on-active=3 systemctl poweroff
