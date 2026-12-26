# GeoIP databases (durable home)

Elasticsearch reads its ingest-geoip databases from this directory, with the
managed downloader turned off (`ingest.geoip.downloader.enabled: false` in
`compose.yaml`): the cloud's Elasticsearch cannot reach the download CDN
through the VPN, and a database kept here survives a container recreate.

The `.mmdb` files are not committed (`.gitignore`). Populate this directory
before `docker compose up`:

```bash
bin/fetch-geoip
```

It fetches `GeoLite2-City.mmdb` from `geoip.elastic.co` (the same source the
managed downloader uses), checks its MD5, writes it to a hidden `.part` file
and renames it to `GeoLite2-City.mmdb`, and records the release's MD5 in
`GeoLite2-City.tgz.md5`; a run that finds the same MD5 in the manifest
downloads nothing. The `geoip` pipeline looks up the City database three
times, each into `src_geo`: Suricata's `src_ip`, ModSecurity's
`transaction.client_ip`, and the nginx access log's `client_ip`
(`deploy/elastic/ingest-pipeline.json`).

## Refresh

On the platform VM `cr-geoip.timer` (`deploy/host/etc/systemd/system/`) runs
`bin/fetch-geoip` once a week as `ubuntu`, so a new release replaces the old
within 30 days as the licence below asks; a monthly run could leave 31.
Elasticsearch picks the new file up without a restart: Elastic's guide to
managing your own databases says to place uncompressed `.mmdb` files in each
node's `ingest-geoip` config directory
(<https://www.elastic.co/docs/reference/enrich-processor/geoip-processor>,
"Manually update your IP geolocation databases"), and the module that reads
that directory, `ConfigDatabases` in Elasticsearch 8.19.26
(`modules/ingest-geoip/src/main/java/org/elasticsearch/ingest/geoip/ConfigDatabases.java`),
says: "This directory is monitored and files updates are picked up and may
cause databases being loaded or removed at runtime." It logs
`database file changed [...], reloading database...` when it does. The rename
is why a half-written file is never seen under the `.mmdb` name. To check on
the VM: `systemctl list-timers cr-geoip.timer` and
`journalctl -u cr-geoip.service`.

This product includes GeoLite data created by MaxMind, available from
<https://www.maxmind.com>. GeoLite2 is distributed under MaxMind's End User
Licence Agreement: keep the attribution above, and replace an old database
within 30 days of a new release. The licence is reviewed before this moves to
the production repository.
