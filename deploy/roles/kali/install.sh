#!/bin/sh
set -eu
cd "$(dirname "$0")"

ROUTER=121.134.88.42
PROXY_PORT=8081
TOOLS="nmap sqlmap nikto whatweb ffuf gobuster hydra netcat-traditional dnsutils jq dirb mitmproxy"
SYSTEM="ca-certificates curl wget iptables iproute2 sudo tzdata procps less nano iputils-ping traceroute python3 openssh-server wireguard-tools auditd rsyslog"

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

sites_named() {
  [ -f "$1" ] || return 0
  sed -i -e '/[[:space:]]board\.fsl\.aps\.or\.kr[[:space:]]*$/d' -e '/[[:space:]]corp\.fsl\.aps\.or\.kr[[:space:]]*$/d' "$1"
  printf '%s board.fsl.aps.or.kr\n%s corp.fsl.aps.or.kr\n' "$ROUTER" "$ROUTER" >> "$1"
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
  printf 'active = yes\ndirection = out\npath = %s\ntype = always\nargs = LOG_INFO\nformat = string\n' \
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

sealed_for_snapshot() {
  cloud-init clean --logs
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

install -m 0644 web-proxy.py /usr/local/lib/web-proxy.py
install -m 0755 set-origin /usr/local/sbin/set-origin
install -m 0755 slot-boot /usr/local/sbin/slot-boot
install -m 0755 set-peer /usr/local/sbin/set-peer
printf 'net.ipv4.ip_forward = 1\n' > /etc/sysctl.d/60-learner-tunnel.conf
sysctl --system >/dev/null
install -d -m 0711 /var/lib/session
install -m 0600 /dev/null /var/lib/session/active
commands_audited_for kali
printf 'export http_proxy="http://127.0.0.1:%s"\nexport HTTP_PROXY="http://127.0.0.1:%s"\n' "$PROXY_PORT" "$PROXY_PORT" > /etc/profile.d/proxy.sh

sites_named /etc/hosts
sites_named /etc/cloud/templates/hosts.debian.tmpl

install -m 0644 web-proxy.service slot-boot.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable ssh.service web-proxy.service slot-boot.service auditd.service rsyslog.service command-heartbeat.timer
systemctl restart web-proxy.service
systemctl is-active --quiet web-proxy.service
cloud_init_on_every_boot

sealed_for_snapshot
