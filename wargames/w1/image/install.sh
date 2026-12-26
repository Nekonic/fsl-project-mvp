#!/bin/sh
set -eu
cd /opt/site

docker compose -f compose.yaml -f compose.init.yaml up -d --wait --wait-timeout 600 board-db
docker compose run --rm board sh -c 'python manage.py migrate --noinput && python manage.py seed'
