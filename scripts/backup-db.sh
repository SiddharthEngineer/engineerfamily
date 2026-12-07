#!/usr/bin/env bash
# Dump the prod Postgres databases into one dated set and keep the newest few sets.
#
#   scripts/backup-db.sh [--dir <dir>] [--keep <n>]    (make db-backup; nightly from engineerfamily-db-backup.timer)
#
# <dir> defaults to ~/backups/engineerfamily-db and <n> to 3. Each set is <dir>/<YYYY-MM-DD_HHMMZ>/ (UTC) with one
# pg_dump custom-format file per database, roles.sql (pg_dumpall --globals-only --no-role-passwords) and SHA256SUMS.
# A set is written under .partial-<stamp> and renamed only when every dump is complete and readable (pg_restore -l),
# so a failed night leaves the older sets as they were. Read-only on the database: it never restarts a container.
# Then scripts/r2.py offsite uploads the set to Cloudflare R2 and rotates R2's copies (newest per day for 7 days, per
# week for 5 weeks, per month for 3 months); skipped, with a note, while ~/.config/engineerfamily/r2.env is missing.
# The container is found by its compose labels (project engineerfamily, service postgres-db); BACKUP_CONTAINER
# overrides it, BACKUP_DBS overrides the database list and BACKUP_STAMP the set name (tests).
set -euo pipefail

dir="$HOME/backups/engineerfamily-db"
keep=3
while [ $# -gt 0 ]; do
    case $1 in
        --dir) dir=$2; shift 2 ;;
        --keep) keep=$2; shift 2 ;;
        -h|--help) sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "usage: scripts/backup-db.sh [--dir <dir>] [--keep <n>]" >&2; exit 2 ;;
    esac
done
[[ $keep =~ ^[1-9][0-9]*$ ]] || { echo "--keep must be a positive number" >&2; exit 2; }
dbs=${BACKUP_DBS:-"wishlists engineerfamily strelitzia umami"}

container=${BACKUP_CONTAINER:-$(docker ps -q --filter label=com.docker.compose.project=engineerfamily \
    --filter label=com.docker.compose.service=postgres-db)}
if [ -z "$container" ] || [ "$(wc -w <<<"$container")" != 1 ]; then
    echo "expected one running engineerfamily postgres-db container, found: ${container:-none}" >&2
    exit 1
fi

umask 077
mkdir -p "$dir"
exec 9>"$dir/.lock"
flock -n 9 || { echo "another backup is running in $dir" >&2; exit 1; }

stamp=${BACKUP_STAMP:-$(date -u +%Y-%m-%d_%H%MZ)}
[[ $stamp =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{4}Z$ ]] || { echo "bad stamp $stamp" >&2; exit 2; }
[ ! -e "$dir/$stamp" ] || { echo "$dir/$stamp already exists" >&2; exit 1; }
rm -rf "$dir"/.partial-*
work="$dir/.partial-$stamp"
mkdir "$work"

# The superuser comes from the container's own POSTGRES_USER; the local socket needs no password.
in_db() { docker exec -i "$container" sh -c "$1" _ "${@:2}"; }
for db in $dbs; do
    in_db 'pg_dump -U "$POSTGRES_USER" -Fc -d "$1"' "$db" >"$work/$db.dump"
    in_db 'pg_restore -l' <"$work/$db.dump" >/dev/null
done
in_db 'pg_dumpall -U "$POSTGRES_USER" --globals-only --no-role-passwords' >"$work/roles.sql"
(cd "$work" && sha256sum -- *.dump roles.sql >SHA256SUMS)
mv "$work" "$dir/$stamp"

# Keep the newest $keep complete sets.
mapfile -t old < <(find "$dir" -mindepth 1 -maxdepth 1 -type d -name '????-??-??_????Z' -printf '%f\n' | sort | head -n "-$keep")
for name in "${old[@]}"; do rm -rf "${dir:?}/$name"; done

echo "backup set $dir/$stamp"
(cd "$dir/$stamp" && du -h -- *.dump roles.sql)
[ ${#old[@]} = 0 ] || echo "pruned: ${old[*]}"
python3 "$(dirname "$0")/r2.py" offsite "$dir/$stamp"
