#!/bin/sh
set -eu
cd "$(dirname "$0")"

IDLE_AT_BOOT="plocate-updatedb.timer phpsessionclean.timer dpkg-db-backup.timer e2scrub_all.timer logrotate.timer apt-daily.timer apt-daily-upgrade.timer"
ROUTER=121.134.88.42
TOOLS="nmap sqlmap nikto whatweb ffuf gobuster hydra netcat-traditional dnsutils jq dirb mitmproxy"
SYSTEM="ca-certificates curl wget iptables iproute2 sudo tzdata procps less nano iputils-ping traceroute python3 openssh-server auditd rsyslog"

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

key_only_login_for() {
  id -u "$1" >/dev/null 2>&1 || useradd -m -U -s /bin/bash -G adm,audio,cdrom,dialout,dip,floppy,plugdev,sudo,video "$1"
  usermod -s /bin/bash "$1"
  passwd -l "$1"
  printf '%s ALL=(ALL) NOPASSWD:ALL\n' "$1" > /etc/sudoers.d/90-default-user
  chmod 0440 /etc/sudoers.d/90-default-user
  visudo -cq
  home=$(getent passwd "$1" | cut -d: -f6)
  install -d -m 0700 -o "$1" -g "$(id -gn "$1")" "$home/.ssh"
  [ -f "$home/.ssh/authorized_keys" ] || install -m 0600 -o "$1" -g "$(id -gn "$1")" /dev/null "$home/.ssh/authorized_keys"
  printf 'PubkeyAuthentication yes\nPasswordAuthentication no\nKbdInteractiveAuthentication no\nPermitRootLogin no\n' > /etc/ssh/sshd_config.d/10-key-only.conf
  sshd -t
}

bashrc_for() {
  home=$(getent passwd "$1" | cut -d: -f6)
  [ -n "$home" ] && [ -d "$home" ] || return 0
  install -m 0644 -o "$1" -g "$(id -gn "$1")" bashrc "$home/.bashrc"
  install -m 0644 -o "$1" -g "$(id -gn "$1")" bash_logout "$home/.bash_logout"
}

cloud_init_on_every_boot() {
  install -d -m 0755 /etc/systemd/system-generators /etc/systemd/system/multi-user.target.wants
  ln -sfn /dev/null /etc/systemd/system-generators/systemd-sslh-generator
  ln -sfn /usr/lib/systemd/system/cloud-init.target /etc/systemd/system/multi-user.target.wants/cloud-init.target
}

commands_audited_for() {
  sed "s/@learner_uid@/$(id -u "$1")/" command-audit.rules > /etc/audit/rules.d/60-commands.rules
  chmod 0640 /etc/audit/rules.d/60-commands.rules
  install -d -m 0755 /usr/local/libexec
  install -m 0755 command-heartbeat /usr/local/libexec/command-heartbeat
  install -m 0755 command-mark /usr/local/libexec/command-mark
  printf 'active = no\ndirection = out\npath = %s\ntype = always\nargs = LOG_INFO\nformat = string\n' \
    "$(command -v audisp-syslog)" > /etc/audit/plugins.d/syslog.conf
  sed "s/@router@/$ROUTER/" command-shipper.conf > /etc/rsyslog.d/60-commands.conf
  sed -i 's/^\$RepeatedMsgReduction on$/$RepeatedMsgReduction off/' /etc/rsyslog.conf
  rsyslogd -N1 -f /etc/rsyslog.conf
  install -m 0644 command-heartbeat.service command-heartbeat.timer /etc/systemd/system/
  rm -f /usr/local/lib/shell-hook.sh /var/log/commands.log
  sed -i '\#^\. /usr/local/lib/shell-hook\.sh$#d' /etc/bash.bashrc
  grep -qF pam_loginuid.so /etc/pam.d/sudo-i \
    || printf 'session [success=1 default=ignore] pam_succeed_if.so user != %s quiet\nsession required pam_loginuid.so\n' \
      "$1" >> /etc/pam.d/sudo-i
}

kernel_line_quiet() {
  printf 'GRUB_CMDLINE_LINUX_DEFAULT="quiet"\n' > /etc/default/grub.d/60-boot-time.cfg
  update-grub
}

cloud_init_trimmed() {
  install -m 0644 cloud-init.cfg /etc/cloud/cloud.cfg.d/90-boot-time.cfg
}

dhcp_lease_without_waits() {
  while IFS= read -r line; do
    grep -qxF "$line" /etc/dhcpcd.conf || printf '%s\n' "$line" >> /etc/dhcpcd.conf
  done < dhcpcd-boot-time.conf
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

names_from_the_internet() {
  install -d -m 0755 /etc/systemd/resolved.conf.d
  install -m 0644 resolved.conf /etc/systemd/resolved.conf.d/outside.conf
}

sealed_for_snapshot() {
  cloud-init clean --logs
  rm -f /var/log/audit/audit.log /var/log/audit/audit.log.* /var/spool/rsyslog/imfile-state:*
  : > /etc/machine-id
}

installed kali-linux-headless $SYSTEM $TOOLS

settings=$(dpkg -L sqlmap 2>/dev/null | grep -m1 'lib/core/settings\.py$' || true)
[ -z "$settings" ] || touch "$settings"
install -d -m 0755 /usr/share/wordlists
[ -e /usr/share/wordlists/dirb ] || ln -s /usr/share/dirb/wordlists /usr/share/wordlists/dirb

ln -sf /usr/share/zoneinfo/Asia/Seoul /etc/localtime
echo Asia/Seoul > /etc/timezone
: > /etc/motd
touch /root/.hushlogin
install -d -m 0755 /etc/kali-motd
touch /etc/kali-motd/disable-all
sed -i '/pam_motd\.so/d' /etc/pam.d/sshd

install -m 0644 bashrc /root/.bashrc
install -m 0644 bashrc /etc/skel/.bashrc
install -m 0644 bash_logout /root/.bash_logout
install -m 0644 bash_logout /etc/skel/.bash_logout
usermod -s /bin/bash root
key_only_login_for kali
bashrc_for kali

install -m 0755 set-origin /usr/local/sbin/set-origin
install -m 0755 slot-boot /usr/local/sbin/slot-boot
commands_audited_for kali

install -m 0644 slot-boot.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable ssh.service slot-boot.service auditd.service rsyslog.service command-heartbeat.timer
cloud_init_on_every_boot

kernel_line_quiet
cloud_init_trimmed
dhcp_lease_without_waits
idle_units_masked
first_boot_updates_done
names_from_the_internet
sealed_for_snapshot
