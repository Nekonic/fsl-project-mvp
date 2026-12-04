#!/bin/sh
set -e
out="$1"
: > "$out/nginx-trusted-proxies.conf"
: > "$out/nginx-trusted-proxy-addresses.conf"
for proxy in $(printf '%s' "${CR_TRUSTED_PROXIES:-}" | tr ',' ' '); do
  case "$proxy" in
    *[!0-9./]*|'')
      echo "CR_TRUSTED_PROXIES holds $proxy, which is not an IPv4 address or network" >&2
      exit 1
      ;;
  esac
  printf 'set_real_ip_from %s;\n' "$proxy" >> "$out/nginx-trusted-proxies.conf"
  printf '%s 1;\n' "$proxy" >> "$out/nginx-trusted-proxy-addresses.conf"
done
