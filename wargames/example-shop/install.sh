#!/bin/sh
set -eu
apt-get install -y apache2 php php-mysql mariadb-server
rm /var/www/html/index.html
cp -r site/. /var/www/html/
mariadb < site.sql
