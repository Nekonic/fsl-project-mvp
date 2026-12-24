#!/bin/sh
exec >/dev/console 2>&1
set -eu
SITE='@site@'
FIRST_PAGE="curl -fsL -m 10 -o /dev/null --retry 120 --retry-delay 1 --retry-all-errors http://127.0.0.1/"
step=start
trap '[ $? = 0 ] || { docker logs --tail 5 site || :; echo "cr-bake-failed $step"; }' EXIT

systemctl disable --now nginx rsyslog sensor slot-boot
docker system prune -af >/dev/null
printf '{"mtu": %s, "log-driver": "local", "log-opts": {"max-size": "10m", "max-file": "2"}}\n' \
  "$(cat "/sys/class/net/$(ip route show default | awk '{ print $5; exit }')/mtu")" > /etc/docker/daemon.json
systemctl restart docker

step=pull
docker pull -q "$SITE"

step=answer
ports="$(docker image inspect -f '{{range $port, $_ := .Config.ExposedPorts}}{{$port}} {{end}}' "$SITE" | tr ' ' '\n' | sed -n 's#/tcp$##p') 80"
docker run -d --name site "$SITE"
address=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' site)
found=
for try in $(seq 120); do
  for port in $ports; do
    curl -fsL -m 5 -o /dev/null "http://$address:$port/" && found=$port && break 2
  done
  sleep 1
done
[ -n "$found" ]
docker rm -f site
docker run -d --name site --restart always -p "80:$found" "$SITE"
$FIRST_PAGE

step=flag
install -d -m 0700 /opt/range
cat > /opt/range/reset <<'EOF'
#!/bin/sh
set -eu
umask 022
value="FLAG{$(openssl rand -hex 16)}"
printf '%s\n' "$value" > /run/flag
docker cp -q /run/flag site:/flag.txt >&2
printf '{"values": {"flag": "%s"}}\n' "$value"
EOF
chmod 0700 /opt/range/reset
/opt/range/reset
if curl -fs -m 10 http://127.0.0.1/flag.txt | grep -q 'FLAG{'; then exit 1; fi

step=seal
install -d /etc/systemd/system/docker.service.d
printf '[Service]\nExecStartPost=/usr/bin/%s\n' "$FIRST_PAGE" > /etc/systemd/system/docker.service.d/site.conf
docker stop -t 60 site
docker start site
systemd-run sh -c 'cloud-init status --wait; cloud-init clean --logs; : > /etc/machine-id; echo cr-bake-done >/dev/console; sleep 30; poweroff'
