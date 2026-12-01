#!/bin/sh
set -eu
cd "$(dirname "$0")"

ROUTER=121.134.88.42
PROXY_PORT=8081
TOOLS="nmap sqlmap nikto whatweb ffuf gobuster hydra netcat-traditional dnsutils jq dirb mitmproxy pipx"
LEARNER_GROUPS="audio,cdrom,dialout,dip,floppy,plugdev,video"
LEARNER_SUDOERS=/etc/sudoers.d/90-default-user
APT_CLI=/usr/bin/apt
PACKAGE_NAMES='^install( -y)?( [a-z0-9][a-z0-9+.-]*)+$'
RAW_SOCKET_TOOLS="/usr/lib/nmap/nmap tcpdump masscan arp-scan hping3 netdiscover nping"
MSFDB=/usr/bin/msfdb
LOW_PORTS=/etc/sysctl.d/60-learner-low-ports.conf
SYSTEM="ca-certificates curl wget iptables iproute2 sudo libcap2-bin tzdata procps less nano iputils-ping traceroute python3 openssh-server wireguard-tools auditd rsyslog"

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
  sed -i -e '/[[:space:]]board\.com[[:space:]]*$/d' -e '/[[:space:]]corp\.com[[:space:]]*$/d' "$1"
  printf '%s board.com\n%s corp.com\n' "$ROUTER" "$ROUTER" >> "$1"
}

key_only_login_for() {
  id -u "$1" >/dev/null 2>&1 || useradd -m -U -s /bin/bash -G "$LEARNER_GROUPS" "$1"
  usermod -s /bin/bash -G "$LEARNER_GROUPS" "$1"
  passwd -l "$1"
  installs_only_for "$1"
  printf 'system_info:\n  default_user:\n    name: %s\n    lock_passwd: true\n    groups: [%s]\n    sudo: false\n    shell: /bin/bash\n' \
    "$1" "$(echo "$LEARNER_GROUPS" | sed 's/,/, /g')" > /etc/cloud/cloud.cfg.d/99-learner.cfg
  home=$(getent passwd "$1" | cut -d: -f6)
  install -d -m 0700 -o "$1" -g "$(id -gn "$1")" "$home/.ssh"
  [ -f "$home/.ssh/authorized_keys" ] || install -m 0600 -o "$1" -g "$(id -gn "$1")" /dev/null "$home/.ssh/authorized_keys"
  printf 'PubkeyAuthentication yes\nPasswordAuthentication no\nKbdInteractiveAuthentication no\nPermitRootLogin no\n' > /etc/ssh/sshd_config.d/10-key-only.conf
  sshd -t
}

installs_only_for() {
  metasploit_db=
  [ ! -x "$MSFDB" ] || metasploit_db=", $MSFDB init, $MSFDB start"
  printf '%s ALL=(root) NOPASSWD: %s update, %s %s%s\n' "$1" "$APT_CLI" "$APT_CLI" "$PACKAGE_NAMES" "$metasploit_db" \
    > "$LEARNER_SUDOERS.new"
  chmod 0440 "$LEARNER_SUDOERS.new"
  visudo -cf "$LEARNER_SUDOERS.new"
  mv "$LEARNER_SUDOERS.new" "$LEARNER_SUDOERS"
  rm -f /etc/sudoers.d/90-cloud-init-users
  printf 'Dpkg::Options { "--force-confdef"; "--force-confold"; };\n' > /etc/apt/apt.conf.d/60-no-conffile-prompt
  [ ! -f /etc/apt/listchanges.conf ] || sed -i 's/^frontend=.*/frontend=none/' /etc/apt/listchanges.conf
  visudo -cq
}

low_ports_and_hosts_for() {
  printf 'net.ipv4.ip_unprivileged_port_start = 0\n' > "$LOW_PORTS"
  chgrp "$1" /etc/hosts
  chmod 0664 /etc/hosts
}

raw_sockets_without_sudo() {
  for tool in $RAW_SOCKET_TOOLS; do
    found=$(command -v "$tool" 2>/dev/null) || continue
    real=$(readlink -f "$found")
    head -c 4 "$real" | grep -q 'ELF' || continue
    setcap cap_net_raw,cap_net_admin+eip "$real"
  done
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
  rsyslogd -N1 -f /etc/rsyslog.conf
  install -m 0644 command-heartbeat.service command-heartbeat.timer /etc/systemd/system/
  rm -f /usr/local/lib/shell-hook.sh /var/log/commands.log
  sed -i '\#^\. /usr/local/lib/shell-hook\.sh$#d' /etc/bash.bashrc
  grep -qF pam_loginuid.so /etc/pam.d/sudo-i \
    || printf 'session [success=1 default=ignore] pam_succeed_if.so user != %s quiet\nsession required pam_loginuid.so\n' \
      "$1" >> /etc/pam.d/sudo-i
}

sealed_for_snapshot() {
  rm -f /etc/sudoers.d/90-cloud-init-users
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
raw_sockets_without_sudo
low_ports_and_hosts_for kali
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
