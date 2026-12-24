#!/bin/bash
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
SITE_BUNDLE=$HERE/site.tar.gz
[ -f "$SITE_BUNDLE" ] || { echo "give site.tar.gz to bin/bake after the folder" >&2; exit 1; }
ARCHIVE=https://snapshot.ubuntu.com/ubuntu/20240729T000000Z
WEB=/home/master/public_html
UNUSED_PACKAGES="snapd modemmanager lxd-agent-loader pollinate unattended-upgrades ubuntu-advantage-tools open-vm-tools open-iscsi sysstat secureboot-db ufw apport apport-symptoms python3-apport fwupd landscape-common plymouth multipath-tools packagekit packagekit-tools udisks2 lvm2 mdadm thin-provisioning-tools btrfs-progs xfsprogs cryptsetup cryptsetup-initramfs update-notifier-common motd-news-config needrestart byobu ubuntu-release-upgrader-core networkd-dispatcher"
IDLE_AT_BOOT="e2scrub_reap.service e2scrub_all.timer apt-daily.timer apt-daily.service apt-daily-upgrade.timer apt-daily-upgrade.service dpkg-db-backup.timer logrotate.timer man-db.timer motd-news.timer grub-common.service grub-initrd-fallback.service keyboard-setup.service console-setup.service setvtrgb.service systemd-pstore.service"
export DEBIAN_FRONTEND=noninteractive

cp /etc/apt/sources.list /etc/apt/sources.list.shipped
printf 'deb %s jammy main universe\ndeb %s jammy-updates main universe\ndeb %s jammy-security main universe\n' \
  "$ARCHIVE" "$ARCHIVE" "$ARCHIVE" > /etc/apt/sources.list
apt-get -o Acquire::Check-Valid-Until=false update
apt-get -y purge $(dpkg-query -W -f '${db:Status-Abbrev}${Package}\n' $UNUSED_PACKAGES 2>/dev/null | sed -n 's/^ii //p')
apt-get -y autoremove --purge
systemctl mask --now $IDLE_AT_BOOT
printf 'Package: snapd modemmanager lxd-installer\nPin: release *\nPin-Priority: -1\n' > /etc/apt/preferences.d/no-snapd-modemmanager
apt-get install -y --no-install-recommends nginx mariadb-server rsync \
  php8.1-fpm php8.1-mysql php8.1-gd php8.1-curl php8.1-mbstring php8.1-xml php8.1-zip php8.1-intl
mv /etc/apt/sources.list.shipped /etc/apt/sources.list
apt-get clean

install -m 0644 "$HERE/server/mariadb.cnf" /etc/mysql/mariadb.conf.d/99-range.cnf
install -m 0644 "$HERE/server/php.ini" /etc/php/8.1/fpm/conf.d/99-range.ini
install -m 0644 "$HERE/server/nginx.conf" /etc/nginx/sites-available/default

useradd --create-home --shell /bin/bash master
chmod 0755 /home/master
tar -xzf "$SITE_BUNDLE" -C /home/master
chown -R www-data:www-data "$WEB"
systemctl restart mariadb
password=$(openssl rand -hex 16)
mariadb -e "CREATE DATABASE wpdb CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
  CREATE USER wpuser@localhost IDENTIFIED BY '$password';
  GRANT SELECT, INSERT, UPDATE, DELETE ON wpdb.* TO wpuser@localhost;"
mariadb wpdb < /home/master/wpdb.sql
sed -i "s/define( *'DB_PASSWORD', *'[^']*' *)/define( 'DB_PASSWORD', '$password' )/" "$WEB/wp-config.php"
rm /home/master/wpdb.sql

install -d -m 0755 /opt/range
install -o root -g root -m 0700 "$HERE/range/check" "$HERE/range/reset" /opt/range/
mariadb < "$HERE/range/judge.sql"
{
  mariadb -N -e "SELECT CONCAT('DELETE FROM \`', table_name, '\`;') FROM information_schema.tables WHERE table_schema = 'wpdb'"
  mariadb-dump --single-transaction --no-create-info --skip-triggers --skip-add-locks --skip-disable-keys \
    --no-tablespaces --compact wpdb
} > /opt/range/first-state.sql
cp -a "$WEB/wp-content/uploads" /opt/range/uploads
chmod 0700 /opt/range/uploads /opt/range
chmod 0600 /opt/range/first-state.sql

install -m 0644 "$HERE/boot/site-ready.service" /etc/systemd/system/site-ready.service
systemctl daemon-reload
systemctl enable mariadb php8.1-fpm nginx site-ready.service
systemctl restart php8.1-fpm nginx

printf 'GRUB_CMDLINE_LINUX_DEFAULT="console=ttyS0 quiet fsck.mode=skip"\nGRUB_FORCE_PARTUUID=%s\n' \
  "$(blkid -s PARTUUID -o value "$(findmnt -no SOURCE /)")" > /etc/default/grub.d/60-boot-time.cfg
update-grub
install -m 0644 "$HERE/boot/cloud-init.cfg" /etc/cloud/cloud.cfg.d/91-boot-time.cfg
for nic in ens3 ens4; do
  install -d "/etc/systemd/network/10-netplan-$nic.network.d"
  printf '[Network]\nIPv6AcceptRA=no\n' > "/etc/systemd/network/10-netplan-$nic.network.d/no-router-wait.conf"
done
