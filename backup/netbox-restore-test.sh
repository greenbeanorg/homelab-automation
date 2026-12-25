#!/usr/bin/env bash
# netbox-restore-test.sh - restore a NetBox dump into a throwaway PostgreSQL and compare
# it with the live database: rows in every table, plus triggers, functions, indexes,
# constraints and extensions. Run as root on the NetBox host.
#   netbox-restore-test.sh FILE.dump
#
# The live database is only read. The test container has no network and is removed at the
# end. Schema objects are compared because a dump can restore "successfully" without them:
# NetBox 4.7.0 lost triggers that way.
set -euo pipefail
umask 077
dump=${1:?usage: netbox-restore-test.sh FILE.dump}
live=netbox-app-postgres-1
test=netbox-restore-test
work=$(mktemp -d)
trap 'docker rm -fv "$test" >/dev/null 2>&1 || true; rm -rf "$work"' EXIT

docker run -d --name "$test" --network none -e POSTGRES_USER=netbox -e POSTGRES_DB=netbox \
  -e POSTGRES_PASSWORD="$(openssl rand -hex 16)" \
  "$(docker inspect -f '{{.Config.Image}}' "$live")" >/dev/null
# Over TCP: while the image sets itself up, its temporary server is on the socket only.
for _ in $(seq 60); do
  docker exec "$test" pg_isready -q -h 127.0.0.1 -U netbox && break
  sleep 1
done
docker exec "$test" pg_isready -q -h 127.0.0.1 -U netbox || { echo "test database did not start"; exit 1; }

docker exec -i "$test" pg_restore --exit-on-error -U netbox -d netbox < "$dump"
echo "restored $(basename "$dump") without errors"

fingerprint() {
  docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' "$1" \
    psql -v ON_ERROR_STOP=1 -At -U netbox -d netbox <<'SQL' | LC_ALL=C sort
select format('select %L, count(*) from %I.%I', 'rows ' || tablename, schemaname, tablename)
from pg_tables where schemaname = 'public' \gexec
select 'trigger', tgrelid::regclass, tgname, tgenabled from pg_trigger where not tgisinternal;
select 'function', p.oid::regprocedure, md5(p.prosrc) from pg_proc p where pronamespace = 'public'::regnamespace;
select 'index', indexname, md5(indexdef) from pg_indexes where schemaname = 'public';
select 'constraint', conrelid::regclass, conname from pg_constraint where connamespace = 'public'::regnamespace;
select 'extension', extname, extversion from pg_extension;
SQL
}
fingerprint "$live" > "$work/live"
fingerprint "$test" > "$work/restored"

for kind in rows trigger function index constraint extension; do
  printf '%-11s live %5d   restored %5d\n' "$kind" \
    "$(grep -c "^$kind" "$work/live" || true)" "$(grep -c "^$kind" "$work/restored" || true)"
done
if diff "$work/live" "$work/restored" > "$work/diff"; then
  echo "PASS: identical"
else
  echo "DIFFERENT ('<' live, '>' restored):"
  cat "$work/diff"
  exit 1
fi
