#!/bin/sh
set -eu
cd "$(dirname "$0")"

IDLE_AT_BOOT="e2scrub_reap.service apt-daily.timer apt-daily.service apt-daily-upgrade.timer apt-daily-upgrade.service motd-news.timer fwupd-refresh.timer man-db.timer unattended-upgrades.service"
export DEBIAN_FRONTEND=noninteractive
APT="apt-get -y -o DPkg::Lock::Timeout=600"

boot_trimmed() {
  $APT purge snapd modemmanager lxd-installer
  $APT autoremove --purge
  printf 'Package: snapd modemmanager lxd-installer\nPin: release *\nPin-Priority: -1\n' > /etc/apt/preferences.d/no-snapd-modemmanager
  systemctl mask $IDLE_AT_BOOT
  printf 'GRUB_CMDLINE_LINUX_DEFAULT="console=ttyS0 quiet fsck.mode=skip"\nGRUB_FORCE_PARTUUID=%s\n' \
    "$(blkid -s PARTUUID -o value "$(findmnt -no SOURCE /)")" > /etc/default/grub.d/60-boot-time.cfg
  update-grub
  install -m 0644 boot/cloud-init.cfg /etc/cloud/cloud.cfg.d/91-boot-time.cfg
  install -m 0644 boot/cloud-*.service /etc/systemd/system/
  install -d -m 0755 /etc/systemd/system/cloud-init.target.wants
  ln -sfn /etc/systemd/system/cloud-init-main.service /etc/systemd/system/cloud-init.target.wants/cloud-init-main.service
  install -m 0644 boot/60-vda-read-ahead.rules /etc/udev/rules.d/60-vda-read-ahead.rules
}

docker_installed() {
  sed -i 's#^URIs:.*#URIs: http://mirror.kakao.com/ubuntu/#' /etc/apt/sources.list.d/ubuntu.sources
  $APT update
  $APT install docker.io docker-compose-v2
  mtu=$(cat "/sys/class/net/$(ip route show default | awk '{ print $5; exit }')/mtu")
  printf '{"mtu": %s, "default-network-opts": {"bridge": {"com.docker.network.driver.mtu": "%s"}}, "log-driver": "local", "log-opts": {"max-size": "10m", "max-file": "2"}}\n' \
    "$mtu" "$mtu" > /etc/docker/daemon.json
  systemctl enable docker
  systemctl restart docker
}

board_filled() {
  install -d -m 0755 /opt/board
  install -m 0644 compose.yaml compose.init.yaml /opt/board/
  (
    cd /opt/board
    docker compose config --images | xargs -r -n1 docker pull -q
    docker compose -f compose.yaml -f compose.init.yaml up -d --wait --wait-timeout 600 board-db
    docker compose run --rm board sh -c 'python manage.py migrate --noinput && python manage.py seed'
    docker compose up -d --wait --wait-timeout 600
  )
  install -m 0644 boot/board-up.service /etc/systemd/system/board-up.service
  systemctl daemon-reload
  systemctl enable board-up.service
}

boot_trimmed
docker_installed
board_filled
install -d -m 0755 /opt/range
install -o root -g root -m 0700 range/reset /opt/range/reset
