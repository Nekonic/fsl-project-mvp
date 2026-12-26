#!/bin/sh
set -eu

: "${CR_SITE_DOMAIN:?is empty; bin/cloud up writes it from platform.site_domain in cloud.yaml}"
held="${CR_RANGE_TLS_DIR:-/data/range-tls}"
openssl verify -no-CApath -no-CAstore -CAfile "$held/ca.pem" -verify_hostname "w1.$CR_SITE_DOMAIN" \
  "$held/fullchain.pem" >/dev/null 2>&1 && exit 0

umask 077
made="$(mktemp -d "$held.XXXXXX")"
trap 'rm -rf "$made"' EXIT
signed() {
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 3650 "$@"
}
signed -subj "/CN=range sites CA $(date +%s%N)" -addext keyUsage=critical,keyCertSign -keyout "$made/ca.key" -out "$made/ca.pem"
signed -subj "/CN=range sites" -addext "subjectAltName=DNS:*.$CR_SITE_DOMAIN" -addext basicConstraints=critical,CA:FALSE \
  -CA "$made/ca.pem" -CAkey "$made/ca.key" -keyout "$made/privkey.pem" -out "$made/fullchain.pem"
rm -rf "$made/ca.key" "$held"
mv "$made" "$held"
