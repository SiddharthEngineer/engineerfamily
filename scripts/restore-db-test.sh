#!/usr/bin/env bash
# Restore drill: restore one database from a backup set into a throwaway container and compare row counts with prod.
#
#   scripts/restore-db-test.sh <db> [<set dir> | r2 | r2:<stamp>]    (make db-restore-test db=<db> [set=…])
#
# The set defaults to the newest in ~/backups/engineerfamily-db; `r2` downloads R2's newest off-site copy (`r2:<stamp>`
# a given one) into a temp dir with scripts/r2.py, which checks it on the way. Checks SHA256SUMS, starts postgres:16-alpine
# with no network and no volume, loads roles.sql, runs pg_restore -C --exit-on-error, then prints each table's row
# count beside the live prod count (counts only, never rows; prod may have moved on since the dump). The container is
# removed on exit. Never writes to prod. BACKUP_CONTAINER overrides the prod container lookup; RESTORE_COMPARE=0 skips it.
set -euo pipefail

db=${1:-}
[[ $db =~ ^[a-z_][a-z0-9_]*$ ]] || { echo "usage: scripts/restore-db-test.sh <db> [<set dir> | r2 | r2:<stamp>]" >&2; exit 2; }
set_dir=${2:-}
work=""
name="ef-restore-test-$$"
cleanup() { docker rm -f "$name" >/dev/null 2>&1 || true; [ -z "$work" ] || rm -rf "$work"; }
trap cleanup EXIT
case $set_dir in
    r2|r2:*)
        which=${set_dir#r2}; which=${which#:}
        work=$(mktemp -d)
        set_dir=$(python3 "$(dirname "$0")/r2.py" get-set "${which:-latest}" "$work")
        ;;
esac
if [ -z "$set_dir" ]; then
    root="$HOME/backups/engineerfamily-db"
    newest=$(find "$root" -mindepth 1 -maxdepth 1 -type d -name '????-??-??_????Z' -printf '%f\n' 2>/dev/null | sort | tail -n 1)
    [ -n "$newest" ] || { echo "no backup sets in $root" >&2; exit 1; }
    set_dir="$root/$newest"
fi
[ -f "$set_dir/$db.dump" ] || { echo "no $db.dump in $set_dir" >&2; exit 1; }
(cd "$set_dir" && sha256sum -c --quiet SHA256SUMS) || { echo "checksum mismatch in $set_dir" >&2; exit 1; }
echo "restoring $db from $set_dir"

superuser=${RESTORE_SUPERUSER:-umami}
docker run -d --rm --name "$name" --network none -e POSTGRES_USER="$superuser" \
    -e POSTGRES_HOST_AUTH_METHOD=trust postgres:16-alpine >/dev/null
# The image runs a temporary server during init; wait for the real one.
for _ in $(seq 120); do
    if docker logs "$name" 2>&1 | grep -q 'init process complete' &&
        docker exec "$name" pg_isready -q -U "$superuser" -d postgres; then
        ready=1; break
    fi
    sleep 0.5
done
[ "${ready:-}" = 1 ] || { echo "scratch postgres did not start" >&2; exit 1; }

# roles.sql recreates the owners (without passwords); its CREATE ROLE for the superuser fails harmlessly.
docker exec -i "$name" psql -q -U "$superuser" -d postgres <"$set_dir/roles.sql" >/dev/null 2>&1 || true
docker exec -i "$name" pg_restore -U "$superuser" -d postgres -C --exit-on-error <"$set_dir/$db.dump"

counts="select table_schema || '.' || table_name || ' ' ||
  (xpath('/row/c/text()', query_to_xml(format('select count(*) as c from %I.%I', table_schema, table_name),
   false, true, '')))[1]::text
from information_schema.tables
where table_type = 'BASE TABLE' and table_schema not in ('pg_catalog', 'information_schema') order by 1"
restored=$(docker exec "$name" psql -U "$superuser" -d "$db" -Atc "$counts")
[ -n "$restored" ] || { echo "restore produced no tables" >&2; exit 1; }

prod=""
if [ "${RESTORE_COMPARE:-1}" != 0 ]; then
    container=${BACKUP_CONTAINER:-$(docker ps -q --filter label=com.docker.compose.project=engineerfamily \
        --filter label=com.docker.compose.service=postgres-db)}
    if [ -n "$container" ] && [ "$(wc -w <<<"$container")" = 1 ]; then
        prod=$(docker exec "$container" sh -c 'psql -U "$POSTGRES_USER" -d "$1" -Atc "$2"' _ "$db" "$counts")
    fi
fi

printf '%-40s %10s %10s\n' table restored prod
same=1
while read -r table n; do
    p=$(awk -v t="$table" '$1 == t { print $2 }' <<<"$prod")
    printf '%-40s %10s %10s\n' "$table" "$n" "${p:--}"
    [ -z "$prod" ] || [ "$p" = "$n" ] || same=0
done <<<"$restored"
[ "$same" = 1 ] || echo "note: some counts differ from prod (writes since the dump?)"
echo "restore ok: $db ($(wc -l <<<"$restored") tables)"
