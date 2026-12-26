#!/bin/sh
set -eu
cd "$(dirname "$0")"

UNUSED_PACKAGES="pollinate unattended-upgrades ubuntu-pro-client ubuntu-pro-client-l10n open-vm-tools open-iscsi lxd-installer lxd-agent-loader sysstat secureboot-db ufw apport apport-symptoms apport-core-dump-handler python3-apport fwupd fwupd-signed landscape-common plymouth plymouth-theme-ubuntu-text multipath-tools udisks2 lvm2 mdadm thin-provisioning-tools btrfs-progs xfsprogs cryptsetup cryptsetup-initramfs update-notifier-common motd-news-config needrestart byobu ubuntu-release-upgrader-core networkd-dispatcher tpm-udev finalrd"
IDLE_AT_BOOT="apport.service apport-autoreport.path apport-forward.socket udisks2.service multipathd.service multipathd.socket lvm2-monitor.service ubuntu-fan.service e2scrub_reap.service grub-initrd-fallback.service dpkg-db-backup.timer logrotate.timer apt-daily.timer apt-daily-upgrade.timer e2scrub_all.timer man-db.timer motd-news.timer update-notifier-download.timer update-notifier-motd.timer fwupd-refresh.timer console-setup.service keyboard-setup.service setvtrgb.service grub-common.service systemd-pstore.service dmesg.service"
SENSOR_IMAGE=jasonish/suricata@sha256:7ca2546f7f2735f621b981b6a5ec84fb962984636f7629a1a2fa6a324d4b6840
EVE_DIR=/var/log/suricata
RULES_DIR=/var/lib/suricata/rules
RULE_TEST_DIR=/var/lib/cr-ruletest
SHARE=/usr/local/share/slot
EDGE_ACCESS_LOG=/var/log/nginx/edge-access.json
EDGE_ERROR_LOG=/var/log/nginx/edge-error.log
EDGE_RECORD_LOG=/var/log/nginx/edge-record.json
CUSTOMERS_ACCOUNT=cr-users
CUSTOMERS_HOME=/var/lib/cr-users
CUSTOMERS_PROGRAM_DIR=/usr/local/lib/cr-users
LOCUST_DIR=/usr/local/lib/locust

export DEBIAN_FRONTEND=noninteractive
APT="apt-get -y -o DPkg::Lock::Timeout=600 -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold"

installed() {
  for attempt in 1 2 3 4 5 6 7 8 9 10; do
    $APT update || :
    $APT install "$@" && return 0
    [ "$attempt" -lt 10 ] || return 1
    sleep 15
  done
}

ubuntu_trimmed() {
  sed -i -e 's/^Components:.*/Components: main restricted universe/' -e 's#^URIs:.*#URIs: http://mirror.kakao.com/ubuntu/#' /etc/apt/sources.list.d/ubuntu.sources
  $APT purge snapd modemmanager $UNUSED_PACKAGES
  printf 'Package: snapd modemmanager\nPin: release *\nPin-Priority: -1\n' > /etc/apt/preferences.d/no-snapd-modemmanager
}

pulled() {
  for attempt in 1 2 3 4 5; do
    docker pull -q "$1" && return 0
    [ "$attempt" -lt 5 ] || return 1
    sleep 10
  done
}

rsyslog_may_read_the_eve_log() {
  sed -i 's/^\$RepeatedMsgReduction on$/$RepeatedMsgReduction off/' /etc/rsyslog.conf
  grep -qxF 'global(maxMessageSize="4m")' /etc/rsyslog.conf || sed -i '1i global(maxMessageSize="4m")' /etc/rsyslog.conf
  [ -f /etc/apparmor.d/usr.sbin.rsyslogd ] || return 0
  install -d /etc/apparmor.d/local
  printf '%s/eve.json r,\n%s r,\n%s r,\n%s r,\n' "$EVE_DIR" "$EDGE_ACCESS_LOG" "$EDGE_ERROR_LOG" "$EDGE_RECORD_LOG" \
    > /etc/apparmor.d/local/usr.sbin.rsyslogd
  systemctl reload apparmor
}

edge_installed() {
  rm -f /etc/nginx/sites-enabled/default
  install -d -m 0755 /etc/systemd/system/nginx.service.d
  printf '[Service]\nRestart=on-failure\nRestartSec=2\n' \
    > /etc/systemd/system/nginx.service.d/edge.conf
  install -m 0644 edge.conf "$SHARE/edge.conf"
  install -m 0755 edge-certificate /usr/local/sbin/edge-certificate
  install -d -m 0700 -o root -g root /etc/nginx/edge-tls
  nginx -t
}

locust_installed() {
  python3 -m venv "$LOCUST_DIR"
  for attempt in 1 2 3 4 5; do
    "$LOCUST_DIR/bin/pip" install -q --require-hashes --only-binary :all: -r locust.txt && return 0
    [ "$attempt" -lt 5 ] || return 1
    sleep 10
  done
}

customers_installed() {
  id -u "$CUSTOMERS_ACCOUNT" >/dev/null 2>&1 \
    || useradd --system --no-create-home --shell /usr/sbin/nologin "$CUSTOMERS_ACCOUNT"
  install -d -m 0750 -o "$CUSTOMERS_ACCOUNT" -g "$CUSTOMERS_ACCOUNT" "$CUSTOMERS_HOME"
  install -d -m 0750 -g "$CUSTOMERS_ACCOUNT" "$CUSTOMERS_PROGRAM_DIR"
  install -m 0644 locustfile.py "$CUSTOMERS_PROGRAM_DIR/locustfile.py"
  "$LOCUST_DIR/bin/python" -m py_compile "$CUSTOMERS_PROGRAM_DIR/locustfile.py"
  install -m 0644 cr-customers.service /etc/systemd/system/
}

kernel_line_trimmed() {
  printf 'GRUB_CMDLINE_LINUX_DEFAULT="console=ttyS0 quiet fsck.mode=skip"\nGRUB_FORCE_PARTUUID=%s\n' \
    "$(blkid -s PARTUUID -o value "$(findmnt -no SOURCE /)")" > /etc/default/grub.d/60-boot-time.cfg
  update-grub
}

cloud_init_trimmed() {
  install -m 0644 cloud-init.cfg /etc/cloud/cloud.cfg.d/90-boot-time.cfg
}

cloud_init_in_one_process() {
  install -m 0644 cloud-init-main.service cloud-init-local.service cloud-init.service cloud-config.service cloud-final.service /etc/systemd/system/
  install -d -m 0755 /etc/systemd/system/cloud-init.target.wants
  ln -sfn /etc/systemd/system/cloud-init-main.service /etc/systemd/system/cloud-init.target.wants/cloud-init-main.service
}

idle_units_masked() {
  install -d -m 0755 /etc/systemd/system
  for unit in $IDLE_AT_BOOT; do
    ln -sfn /dev/null /etc/systemd/system/$unit
  done
}

first_boot_updates_done() {
  ldconfig
  systemd-sysusers
  journalctl --update-catalog
  /usr/lib/systemd/systemd-update-done
}

sealed_for_snapshot() {
  cloud-init clean --logs
  : > /etc/machine-id
}

ubuntu_trimmed
installed netcat-openbsd nftables conntrack tcpdump iproute2 ethtool rsyslog docker.io python3 python3-venv curl acl nginx openssl ca-certificates

printf 'net.ipv4.ip_forward = 1\nnet.ipv4.conf.all.rp_filter = 0\nnet.ipv4.conf.default.rp_filter = 0\n' > /etc/sysctl.d/60-edge.conf
sysctl --system >/dev/null

install -d -m 0755 /etc/docker
install -m 0644 daemon.json /etc/docker/daemon.json
systemctl enable docker.service
systemctl restart docker.service
pulled "$SENSOR_IMAGE"

install -d -m 0755 /etc/suricata "$RULES_DIR" "$SHARE"
install -m 0644 suricata.yaml /etc/suricata/suricata.yaml
install -m 0644 local.rules "$RULES_DIR/local.rules"
install -d -m 2750 -g adm "$EVE_DIR"
install -d -m 0700 "$RULE_TEST_DIR"
docker run --rm --pull never -e PGID=4 \
  -v /etc/suricata/suricata.yaml:/etc/suricata/suricata.yaml \
  -v "$RULES_DIR:$RULES_DIR" \
  "$SENSOR_IMAGE" -T -c /etc/suricata/suricata.yaml

install -m 0755 suricatasc /usr/local/bin/suricatasc
install -m 0755 suricata /usr/local/bin/suricata
install -m 0755 tcpdump /usr/local/sbin/tcpdump
install -m 0644 edge.nft log-relay.conf "$SHARE/"
install -m 0755 slot-boot /usr/local/sbin/slot-boot
install -m 0644 slot-boot.service sensor.service /etc/systemd/system/
edge_installed
rsyslog_may_read_the_eve_log
locust_installed
customers_installed
./analyst.sh

systemctl daemon-reload
systemctl enable rsyslog.service slot-boot.service sensor.service nginx.service

kernel_line_trimmed
cloud_init_trimmed
cloud_init_in_one_process
idle_units_masked
first_boot_updates_done
sealed_for_snapshot
