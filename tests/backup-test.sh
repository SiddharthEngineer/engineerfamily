#!/usr/bin/env bash
# scripts/backup-db.sh and scripts/restore-db-test.sh against a throwaway postgres:16-alpine standing in for prod
# (BACKUP_CONTAINER), with a temp backup dir. Never touches the real containers or ~/backups. Needs Docker.
# One `ok` line per case; exits non-zero on the first failure.
set -euo pipefail
cd "$(dirname "$0")/.."
tmp=$(mktemp -d)
pg="ef-backup-test-$$"
trap 'docker rm -f "$pg" >/dev/null 2>&1 || true; rm -rf "$tmp"' EXIT
fail() { echo "FAIL $*" >&2; exit 1; }

docker run -d --rm --name "$pg" --network none -e POSTGRES_USER=umami -e POSTGRES_HOST_AUTH_METHOD=trust \
    postgres:16-alpine >/dev/null
for _ in $(seq 120); do
    docker logs "$pg" 2>&1 | grep -q 'init process complete' && docker exec "$pg" pg_isready -q -U umami && break
    sleep 0.5
done
sql() { docker exec -i "$pg" psql -q -v ON_ERROR_STOP=1 -U umami "$@"; }
sql -d umami -c "CREATE ROLE wishlists LOGIN PASSWORD 'testonly'" -c "CREATE DATABASE wishlists OWNER wishlists" \
    -c "CREATE DATABASE engineerfamily" -c "CREATE DATABASE strelitzia"
sql -d wishlists -c "CREATE TABLE items (id int); ALTER TABLE items OWNER TO wishlists; INSERT INTO items VALUES (1),(2),(3)"

export BACKUP_CONTAINER=$pg
export R2_ENV_FILE=$tmp/no-r2.env  # never the VPS's real R2 credentials
out="$tmp/backups"
for stamp in 2026-12-01_0330Z 2026-12-02_0330Z 2026-12-03_0330Z 2026-12-04_0330Z; do
    BACKUP_STAMP=$stamp bash scripts/backup-db.sh --dir "$out" >"$tmp/log"
done
set_dir="$out/2026-12-04_0330Z"
for f in wishlists.dump engineerfamily.dump strelitzia.dump umami.dump roles.sql SHA256SUMS; do
    [ -s "$set_dir/$f" ] || fail "missing $f"
done
echo "ok   dump set has every database, roles.sql and SHA256SUMS"
grep -q 'R2: off-site copy not configured' "$tmp/log" || fail "no R2 note without r2.env"
echo "ok   without r2.env the backup is local only"
(cd "$set_dir" && sha256sum -c --quiet SHA256SUMS) || fail "checksums"
echo "ok   checksums verify"
grep -q testonly "$set_dir/roles.sql" && fail "roles.sql holds a password"
grep -q 'CREATE ROLE wishlists' "$set_dir/roles.sql" || fail "roles.sql lacks the wishlists role"
echo "ok   roles.sql has roles, no passwords"
[ "$(ls "$out")" = "$(printf '2026-12-02_0330Z\n2026-12-03_0330Z\n2026-12-04_0330Z')" ] || fail "prune: $(ls "$out")"
[ -z "$(find "$out" -maxdepth 1 -name '.partial-*')" ] || fail "partial left behind"
echo "ok   keeps the 3 newest sets"
BACKUP_STAMP=2026-12-04_0330Z bash scripts/backup-db.sh --dir "$out" >/dev/null 2>&1 && fail "overwrote a set"
echo "ok   refuses to overwrite a set"
BACKUP_DBS="wishlists nosuchdb" BACKUP_STAMP=2026-12-05_0330Z bash scripts/backup-db.sh --dir "$out" >/dev/null 2>&1 &&
    fail "a failed dump succeeded"
[ ! -e "$out/2026-12-05_0330Z" ] && [ -d "$out/2026-12-02_0330Z" ] || fail "a failed dump changed the sets"
echo "ok   a failed dump leaves the old sets"

# Off-site: the same backup with R2 configured, against the fake S3 server from tests/r2_test.py (127.0.0.1 only).
python3 - "$tmp/port" <<'PY' &
import http.server, sys
sys.path.insert(0, "tests")
import r2_test
server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), r2_test.FakeS3)
open(sys.argv[1] + ".tmp", "w").write(str(server.server_port))
__import__("os").replace(sys.argv[1] + ".tmp", sys.argv[1])
server.serve_forever()
PY
s3=$!
trap 'kill "$s3" 2>/dev/null; docker rm -f "$pg" >/dev/null 2>&1 || true; rm -rf "$tmp"' EXIT
for _ in $(seq 50); do [ -s "$tmp/port" ] && break; sleep 0.1; done
cat >"$tmp/r2.env" <<EOF
R2_ENDPOINT=http://127.0.0.1:$(cat "$tmp/port")
R2_BUCKET=ef-test
R2_ACCESS_KEY_ID=test-key-id
R2_SECRET_ACCESS_KEY=test-secret-never-printed
EOF
chmod 600 "$tmp/r2.env"
export R2_ENV_FILE=$tmp/r2.env
BACKUP_STAMP=2026-12-06_0330Z bash scripts/backup-db.sh --dir "$out" >"$tmp/log"
grep -q '^R2: uploaded 2026-12-06_0330Z' "$tmp/log" || { cat "$tmp/log"; fail "R2 upload"; }
grep -q test-secret "$tmp/log" && fail "secret printed"
BACKUP_STAMP=2026-12-07_0330Z bash scripts/backup-db.sh --dir "$out" >"$tmp/log"
grep -q '^R2: uploaded 2026-12-07_0330Z' "$tmp/log" && grep -q '^R2: 2 sets kept, 2026-12-06_0330Z to 2026-12-07_0330Z' "$tmp/log" ||
    { cat "$tmp/log"; fail "R2 nightly upload"; }
echo "ok   R2: every night's set goes up and R2 reports what it keeps"
bash scripts/restore-db-test.sh wishlists r2 >"$tmp/restore"
grep -q 'from /tmp/.*/2026-12-07_0330Z' "$tmp/restore" && grep -Eq '^public\.items +3 +3$' "$tmp/restore" ||
    { cat "$tmp/restore"; fail "restore from R2"; }
echo "ok   restore drill from R2's newest copy"
export R2_ENV_FILE=$tmp/no-r2.env

sql -d wishlists -c "INSERT INTO items VALUES (4)"
bash scripts/restore-db-test.sh wishlists "$set_dir" >"$tmp/restore"
grep -Eq '^public\.items +3 +4$' "$tmp/restore" || { cat "$tmp/restore"; fail "restore counts"; }
grep -q '^restore ok: wishlists' "$tmp/restore" || fail "restore verdict"
echo "ok   restore drill restores the dump and compares with prod"
