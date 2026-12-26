#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
values=$1 rotate=${2-}

mkdir -p /opt/range
for judge in reset check; do
  [ ! -f "range/$judge" ] || install -o root -g root -m 0700 "range/$judge" "/opt/range/$judge"
done
if [ -n "$values" ]; then
  install -o root -g root -m 0700 .image/reset /opt/range/reset
  printf '%s\n' "$values" > /opt/range/values
  chmod 0600 /opt/range/values
fi
if [ -n "$rotate" ]; then
  printf '%s\n' "$rotate" > /opt/range/rotate
  chmod 0600 /opt/range/rotate
fi

if [ -f compose.yaml ]; then
  install -m 0644 .image/site.service /etc/systemd/system/site.service
  systemctl enable site.service
fi
[ -f /etc/systemd/system/site-ready.service ] || install -m 0644 .image/site-ready.service /etc/systemd/system/site-ready.service
systemctl daemon-reload
systemctl enable site-ready.service
