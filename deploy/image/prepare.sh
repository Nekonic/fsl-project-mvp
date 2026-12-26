#!/bin/sh
set -eu
cd "$(dirname "$0")/.."

IDLE_AT_BOOT="e2scrub_reap.service e2scrub_all.timer apt-daily.timer apt-daily.service apt-daily-upgrade.timer apt-daily-upgrade.service dpkg-db-backup.timer logrotate.timer man-db.timer motd-news.timer fwupd-refresh.timer unattended-upgrades.service grub-common.service grub-initrd-fallback.service keyboard-setup.service console-setup.service setvtrgb.service systemd-pstore.service"
SLOW_AT_BOOT="snapd modemmanager lxd-installer lxd-agent-loader"
BOOT=.image/boot
export DEBIAN_FRONTEND=noninteractive
APT="apt-get -y -o DPkg::Lock::Timeout=600"

boot_trimmed() {
  $APT purge $(dpkg-query -W -f '${db:Status-Abbrev}${Package}\n' $SLOW_AT_BOOT 2>/dev/null | sed -n 's/^ii //p')
  $APT autoremove --purge
  printf 'Package: snapd modemmanager lxd-installer\nPin: release *\nPin-Priority: -1\n' > /etc/apt/preferences.d/no-snapd-modemmanager
  systemctl mask --now $IDLE_AT_BOOT
  printf 'GRUB_CMDLINE_LINUX_DEFAULT="console=ttyS0 quiet fsck.mode=skip"\nGRUB_FORCE_PARTUUID=%s\n' \
    "$(blkid -s PARTUUID -o value "$(findmnt -no SOURCE /)")" > /etc/default/grub.d/60-boot-time.cfg
  update-grub
  install -m 0644 "$BOOT/60-vda-read-ahead.rules" /etc/udev/rules.d/60-vda-read-ahead.rules
  install -m 0644 "$BOOT/cloud-init.cfg" /etc/cloud/cloud.cfg.d/91-boot-time.cfg
  if cloud-init --help | grep -q -- --all-stages; then
    install -m 0644 "$BOOT"/cloud-*.service /etc/systemd/system/
    install -d -m 0755 /etc/systemd/system/cloud-init.target.wants
    ln -sfn /etc/systemd/system/cloud-init-main.service /etc/systemd/system/cloud-init.target.wants/cloud-init-main.service
  fi
  for nic in ens3 ens4; do
    install -d "/etc/systemd/network/10-netplan-$nic.network.d"
    printf '[Network]\nIPv6AcceptRA=no\n' > "/etc/systemd/network/10-netplan-$nic.network.d/no-router-wait.conf"
  done
}

packages_near() {
  for listed in /etc/apt/sources.list /etc/apt/sources.list.d/ubuntu.sources; do
    [ ! -f "$listed" ] || sed -i -E 's#https?://([a-z0-9.-]*archive|security)\.ubuntu\.com/ubuntu/?#http://mirror.kakao.com/ubuntu/#' "$listed"
  done
  $APT update
}

containers_pulled() {
  $APT install docker.io docker-compose-v2 rsync
  mtu=$(cat "/sys/class/net/$(ip route show default | awk '{ print $5; exit }')/mtu")
  printf '{"mtu": %s, "default-network-opts": {"bridge": {"com.docker.network.driver.mtu": "%s"}}, "log-driver": "local", "log-opts": {"max-size": "10m", "max-file": "2"}}\n' \
    "$mtu" "$mtu" > /etc/docker/daemon.json
  systemctl enable docker
  systemctl restart docker
  install -d -m 0755 /opt/site
  tar -cf - --exclude=./.image --exclude=./install.sh --exclude=./image.yaml --exclude=./range . | tar -C /opt/site --no-same-owner -xf -
  (cd /opt/site && docker compose pull -q --ignore-buildable && docker compose build -q)
}

boot_trimmed
packages_near
[ ! -f compose.yaml ] || containers_pulled
