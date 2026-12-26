#!/bin/sh
set -eu

mtu="$1" management="$2" password="$(cat)"
host="$(cd "$(dirname "$0")" && pwd)"
cd "$host/../.."
staged="$(mktemp)"
trap 'rm -f "$staged"' EXIT

put() {
  cat > "$staged"
  new=
  cmp -s "$staged" "$1" || { install -D -m "$2" "$staged" "$1"; new=1; }
}

restart_when_new() {
  if [ -n "$new" ] && systemctl is-active --quiet "$1"; then systemctl restart "$1"; fi
}

for path in $(find "$host/etc" -type f -printf '%P\n'); do
  put "/etc/$path" 644 < "$host/etc/$path"
done
put /usr/local/sbin/cr-tls-install 755 < "$host/cr-tls-install"
put /etc/chrony/conf.d/cr-range.conf 644 <<EOF
allow $management
local stratum 10
EOF
restart_when_new chrony.service
put /etc/docker/daemon.json 644 <<EOF
{"mtu": $mtu, "default-network-opts": {"bridge": {"com.docker.network.driver.mtu": "$mtu"}}}
EOF
restart_when_new docker.service

if [ -z "$(swapon --show --noheadings)" ]; then
  fallocate -l 4G /var/swapfile
  chmod 600 /var/swapfile
  mkswap /var/swapfile
  grep -q '^/var/swapfile ' /etc/fstab || echo '/var/swapfile none swap sw 0 0' >> /etc/fstab
  swapon /var/swapfile
fi

packages="docker.io docker-compose-v2 chrony certbot"
tries=0
export DEBIAN_FRONTEND=noninteractive
until states="$(dpkg-query -W -f '${db:Status-Status}\n' $packages 2> /dev/null)" &&
  ! echo "$states" | grep -qvx installed; do
  tries=$((tries + 1))
  [ "$tries" -le 10 ] || { echo "apt-get did not install $packages in 10 tries" >&2; exit 1; }
  [ "$tries" = 1 ] || sleep 15
  dpkg --configure -a || true
  apt-get update -q || true
  apt-get install -f -y -q -o DPkg::Lock::Timeout=600 || true
  apt-get install -y -q -o DPkg::Lock::Timeout=600 $packages || true
done
usermod -aG docker ubuntu

sysctl -q --system
networkctl reload
systemctl daemon-reload
systemctl try-reload-or-restart ssh.service
systemctl stop apt-daily.timer
systemctl mask --now apt-daily.timer
systemctl disable --now certbot.timer
systemctl restart apt-daily-upgrade.timer
systemctl enable cr-platform.service
systemctl enable --now cr-geoip.timer cr-certbot.timer cr-backup.timer

[ -e openstack-password ] || install -m 600 -o 10001 /dev/null openstack-password
[ -e claude-oauth-token ] || install -m 600 -o 10001 /dev/null claude-oauth-token
[ -s bots-launcher-key ] || {
  install -m 600 -o 10001 /dev/null bots-launcher-key
  head -c 32 /dev/urandom | base64 > bots-launcher-key
}
[ -s store-password ] || {
  install -m 640 -o 10001 -g 999 /dev/null store-password
  head -c 32 /dev/urandom | base64 > store-password
}
[ "$password" = "$(cat openstack-password)" ] || printf '%s' "$password" > openstack-password
[ -e deploy/elastic/ingest-geoip/GeoLite2-City.mmdb ] || systemctl start cr-geoip.service ||
  echo "the GeoIP database was not downloaded; cr-geoip.timer tries again within a week"
