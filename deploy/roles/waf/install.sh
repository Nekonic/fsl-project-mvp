#!/bin/sh
set -eu
cd "$(dirname "$0")"

UNUSED_PACKAGES="pollinate unattended-upgrades ubuntu-pro-client ubuntu-pro-client-l10n open-vm-tools open-iscsi lxd-installer lxd-agent-loader sysstat secureboot-db ufw apport apport-symptoms apport-core-dump-handler python3-apport fwupd fwupd-signed landscape-common plymouth plymouth-theme-ubuntu-text multipath-tools udisks2 lvm2 mdadm thin-provisioning-tools btrfs-progs xfsprogs cryptsetup cryptsetup-initramfs update-notifier-common motd-news-config needrestart byobu ubuntu-release-upgrader-core networkd-dispatcher tpm-udev finalrd"
IDLE_AT_BOOT="apport.service apport-autoreport.path apport-forward.socket udisks2.service multipathd.service multipathd.socket lvm2-monitor.service e2scrub_reap.service grub-initrd-fallback.service dpkg-db-backup.timer logrotate.timer apt-daily.timer apt-daily-upgrade.timer e2scrub_all.timer man-db.timer motd-news.timer update-notifier-download.timer update-notifier-motd.timer fwupd-refresh.timer console-setup.service keyboard-setup.service setvtrgb.service grub-common.service systemd-pstore.service dmesg.service"
MODSECURITY=3.0.16
MODSECURITY_SHA256=739be3c71b1939f14e91afe1eeae654acbd440da11bd29790458840bc315b4c0
CONNECTOR=1.0.4
CONNECTOR_SHA256=6bdc7570911be884c1e43aaf85046137f9fde0cfa0dd4a55b853c81c45a13313
NGINX=1.24.0
NGINX_SHA256=77a2541637b92a621e3ee76776c8b7b40cf6d707e69ba53a940283e30ff2f55d
CRS=4.25.1
CRS_SHA256=e314bc5b64a268ae4264822bc93db24eb93c5eb648ff80aed96b23f3fce2c701
RELEASES=https://github.com/owasp-modsecurity
CRS_RELEASES=https://github.com/coreruleset/coreruleset/releases/download

BUILD=/var/tmp/waf-build
BUILT=/var/lib/waf-build/modsecurity-$MODSECURITY-connector-$CONNECTOR-nginx-$NGINX-crs-$CRS
MODSEC_DIR=/etc/nginx/modsecurity
EXCLUSIONS=$MODSEC_DIR/crs/rules/REQUEST-900-EXCLUSION-RULES-BEFORE-CRS.conf
AFTER_EXCLUSIONS=$MODSEC_DIR/crs/rules/RESPONSE-999-EXCLUSION-RULES-AFTER-CRS.conf
DEFENCE_DIR=/etc/nginx/defence
AUDIT_LOG=/var/log/modsecurity/audit/audit.log
ACCESS_LOG=/var/log/nginx/access.json
ERROR_LOG=/var/log/nginx/error.log
PROBE_SHARE=/usr/local/share/cr
CRS_TEST_DIR=/var/lib/cr-crstest
SHARE=/usr/local/share/slot
SLOT_NGINX=/etc/nginx/slot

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

fetched() {
  curl -fsSLo "$BUILD/$1" "$2"
  echo "$3  $BUILD/$1" | sha256sum -c -
  tar -xzf "$BUILD/$1" -C "$BUILD"
}

modsecurity_built() {
  rm -rf "$BUILD"
  mkdir -p "$BUILD"
  fetched modsecurity.tar.gz "$RELEASES/ModSecurity/releases/download/v$MODSECURITY/modsecurity-v$MODSECURITY.tar.gz" "$MODSECURITY_SHA256"
  fetched connector.tar.gz "$RELEASES/ModSecurity-nginx/releases/download/v$CONNECTOR/ModSecurity-nginx-v$CONNECTOR.tar.gz" "$CONNECTOR_SHA256"
  fetched nginx.tar.gz "https://nginx.org/download/nginx-$NGINX.tar.gz" "$NGINX_SHA256"
  fetched crs.tar.gz "$CRS_RELEASES/v$CRS/coreruleset-$CRS-minimal.tar.gz" "$CRS_SHA256"
  (
    cd "$BUILD/modsecurity-v$MODSECURITY"
    ./configure --prefix=/usr/local/modsecurity --disable-doxygen-doc --disable-examples
    make -j"$(nproc)"
    make install
  )
  echo /usr/local/modsecurity/lib > /etc/ld.so.conf.d/modsecurity.conf
  ldconfig
  (
    cd "$BUILD/nginx-$NGINX"
    MODSECURITY_INC=/usr/local/modsecurity/include MODSECURITY_LIB=/usr/local/modsecurity/lib \
      ./configure --with-compat --add-dynamic-module="$BUILD/ModSecurity-nginx-v$CONNECTOR"
    make modules
    install -D -m 644 objs/ngx_http_modsecurity_module.so /usr/lib/nginx/modules/ngx_http_modsecurity_module.so
  )
  install -d "$MODSEC_DIR"
  rm -rf "$MODSEC_DIR/crs"
  mv "$BUILD/coreruleset-$CRS" "$MODSEC_DIR/crs"
  cp "$MODSEC_DIR/crs/crs-setup.conf.example" "$MODSEC_DIR/crs/crs-setup.conf"
  install -m 644 "$BUILD/modsecurity-v$MODSECURITY/unicode.mapping" "$MODSEC_DIR/unicode.mapping"
  rm -rf "$BUILD"
  install -d "$(dirname "$BUILT")"
  touch "$BUILT"
}

slot_placeholders() {
  install -d -m 0755 "$SLOT_NGINX"
  printf 'upstream site {\n    server 127.0.0.1:9;\n}\n' > "$SLOT_NGINX/upstream.conf"
  printf 'server_name _;\n' > "$SLOT_NGINX/server_name.conf"
  printf 'map $scheme $forwarded_proto {\n    default $scheme;\n}\nmap $scheme $forwarded_for {\n    default $proxy_add_x_forwarded_for;\n}\n' > "$SLOT_NGINX/edge.conf"
  printf 'proxy_pass http://site;\n' > "$SLOT_NGINX/proxy.conf"
}

rsyslog_may_read_the_waf_logs() {
  sed -i 's/^\$RepeatedMsgReduction on$/$RepeatedMsgReduction off/' /etc/rsyslog.conf
  grep -qxF 'global(maxMessageSize="4m")' /etc/rsyslog.conf || sed -i '1i global(maxMessageSize="4m")' /etc/rsyslog.conf
  [ -f /etc/apparmor.d/usr.sbin.rsyslogd ] || return 0
  install -d /etc/apparmor.d/local
  printf '%s r,\n%s r,\n%s r,\n' "$AUDIT_LOG" "$ACCESS_LOG" "$ERROR_LOG" > /etc/apparmor.d/local/usr.sbin.rsyslogd
  systemctl reload apparmor
}

rules_included_by_name() {
  conf="$MODSEC_DIR/modsecurity.conf"
  glob="Include $MODSEC_DIR/crs/rules/*.conf"
  grep -qxF "$glob" "$conf"
  while IFS= read -r line; do
    if [ "$line" = "$glob" ]; then
      for rule in "$MODSEC_DIR"/crs/rules/*.conf; do printf 'Include %s\n' "$rule"; done
    else
      printf '%s\n' "$line"
    fi
  done < "$conf" > "$conf.new"
  chmod 0644 "$conf.new"
  mv "$conf.new" "$conf"
}

logs_emptied() {
  install -m 0644 -o www-data -g adm /dev/null "$AUDIT_LOG"
  install -m 0644 -o www-data -g adm /dev/null "$ACCESS_LOG"
  install -m 0644 -o www-data -g adm /dev/null "$ERROR_LOG"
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
installed ca-certificates curl python3 netcat-openbsd nftables iproute2 nano less nginx rsyslog build-essential pkg-config libpcre2-dev zlib1g-dev libxml2-dev \
  libyajl-dev libcurl4-openssl-dev liblmdb-dev libmaxminddb-dev
nginx -V 2>&1 | grep -q "nginx/$NGINX "
nginx -V 2>&1 | grep -q -- "--with-compat"

[ -f "$BUILT" ] || modsecurity_built
echo "load_module /usr/lib/nginx/modules/ngx_http_modsecurity_module.so;" > /etc/nginx/modules-enabled/50-mod-http-modsecurity.conf
[ -f "$EXCLUSIONS" ] || install -m 0644 /dev/null "$EXCLUSIONS"
[ -f "$AFTER_EXCLUSIONS" ] || install -m 0644 /dev/null "$AFTER_EXCLUSIONS"
install -d -m 0755 "$DEFENCE_DIR"
for site in http.conf server.conf; do
  [ -f "$DEFENCE_DIR/$site" ] || install -m 0644 /dev/null "$DEFENCE_DIR/$site"
done

install -m 0644 modsecurity.conf "$MODSEC_DIR/modsecurity.conf"
rules_included_by_name
install -m 0644 sites.conf /etc/nginx/conf.d/sites.conf
slot_placeholders
rm -f /etc/nginx/sites-enabled/default
install -d -o www-data -g adm -m 750 /var/log/modsecurity /var/log/modsecurity/audit
install -d -o www-data -m 700 /var/cache/modsecurity

install -d -m 0755 "$SHARE"
install -m 0644 log-shipper.conf "$SHARE/log-shipper.conf"
install -m 0755 slot-boot /usr/local/sbin/slot-boot
install -m 0755 nginx /usr/local/sbin/nginx
install -d -m 0755 /etc/systemd/system/nginx.service.d
install -m 0644 nginx-reload.conf /etc/systemd/system/nginx.service.d/reload-snapshot.conf
install -m 0644 slot-boot.service /etc/systemd/system/slot-boot.service
rsyslog_may_read_the_waf_logs

install -d -m 0755 "$PROBE_SHARE"
install -m 0644 probe.conf "$PROBE_SHARE/probe.conf"
install -m 0755 probe-upstream.py "$PROBE_SHARE/probe-upstream.py"
install -d -m 0700 "$CRS_TEST_DIR"

logs_emptied
./analyst.sh
nginx -t
systemctl daemon-reload
systemctl enable nginx.service rsyslog.service slot-boot.service
systemctl restart nginx.service
systemctl stop nginx.service
logs_emptied

kernel_line_trimmed
cloud_init_trimmed
cloud_init_in_one_process
idle_units_masked
first_boot_updates_done
sealed_for_snapshot
