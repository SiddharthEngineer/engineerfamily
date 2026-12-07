# Plan: Nightly prod database backups
**Status:** 🟡 Code done 2026-12-07; R2 bucket, token and timer install are the owner's (scripts/vps/README.md)
**Risk:** review (new VPS timer that reads prod Postgres; restore runbook)

## Goal
Every night the VPS dumps the prod Postgres databases (`wishlists`, `engineerfamily`, `strelitzia`, `umami`) into
`~dev/backups/engineerfamily-db/<stamp>/` and keeps the 3 newest nights. Every night the same run uploads the set to a
private Cloudflare R2 bucket and rotates R2's copies: newest per day for 7 days, per week for 5 weeks, per month for 3
months. A
throwaway-container restore drill proves a dump restores, and `agents/DEPLOY.md` says how to restore for real.

## Context
- `scripts/init-wishlists-db.sh:33-35`: how scripts reach the prod `postgres-db` (superuser `umami`, local socket, no password).
- `Makefile:161-162`: `site-db-init` runs the clone's script against `/srv`; mirror it for `db-backup`.
- `scripts/validate.sh:46-49`: hermetic bash tests run as steps; add `tests/backup-test.sh`.
- Gotchas: the container is found by its compose labels (project `engineerfamily`, service `postgres-db`), never with
  `docker compose -p engineerfamily`, so nothing here can recreate prod. `dev` has no lingering yet: a user timer needs
  `loginctl enable-linger dev` (root). `strelitzia_test` and the `postgres` maintenance DB are not backed up.

## Tasks
### Task 1: Dump and restore-test scripts, make targets, test
**Runs:** unattended
**Files:** scripts/backup-db.sh (new), scripts/restore-db-test.sh (new), tests/backup-test.sh (new), scripts/validate.sh (modify), Makefile (modify)
**What:** `backup-db.sh [--dir D] [--keep N]` (default `~/backups/engineerfamily-db`, 3): flock, umask 077, `pg_dump -Fc`
per DB plus `pg_dumpall --globals-only --no-role-passwords` (`roles.sql`) into `.partial-<stamp>`, `pg_restore -l` each
dump, `SHA256SUMS`, rename to `<stamp>` (`YYYY-MM-DD_HHMMZ`, UTC), prune to N. `restore-db-test.sh <db> [<set dir>]`:
`postgres:16-alpine` with `--network none` and no volume, `roles.sql`, `pg_restore -C --exit-on-error`, prints restored
table row counts beside prod's (counts only), removes the container. `BACKUP_CONTAINER` overrides the container lookup.
**Validate:** `bash tests/backup-test.sh` → `ok` lines (dump, checksums, prune to 3, restore counts match).
**Status:** ✅ (2026-12-07, 598c413; backup-test 7/7 on the VPS)

### Task 2: systemd user timer
**Runs:** unattended (install is interactive, the owner's)
**Files:** scripts/vps/engineerfamily-db-backup.service (new), scripts/vps/engineerfamily-db-backup.timer (new), scripts/vps/README.md (modify)
**What:** oneshot service running `/srv/engineerfamily-prod/scripts/backup-db.sh`; timer `*-*-* 03:30:00 UTC`,
`Persistent=true`, `RandomizedDelaySec=10m`. README: install steps (linger, copy units, enable, check).
**Validate:** `systemd-analyze verify` on the VPS → no errors.
**Status:** ✅ (2026-12-07, 598c413; install pending, owner)

### Task 3: Restore runbook
**Runs:** unattended
**Files:** agents/DEPLOY.md (modify), agents/ROADMAP.md (modify)
**What:** "Database backups" section: what runs where, retention, `make db-backup`, `make db-restore-test db=<db>`, and a
real restore (stop the one service, drop and recreate its DB from the dump, start it), owner-only.
**Validate:** `scripts/validate.sh` passes.
**Status:** ✅ (2026-12-07, 598c413)

### Task 4: Drill on the VPS
**Runs:** interactive (reads prod Postgres)
**Files:** none
**What:** from `~/src/engineerfamily` on this branch: `make db-backup`, then `make db-restore-test db=wishlists`.
**Validate:** four `.dump` files + `roles.sql` + `SHA256SUMS` in the new set; restored wishlists counts match prod's.
**Status:** ✅ (2026-12-07: set 2026-12-07_1928Z; wishlists 9 tables, engineerfamily 2, strelitzia 19 restored, counts equal prod)

### Task 5: Off-site copies and their rotation in Cloudflare R2
**Runs:** unattended (bucket, token and the first live upload are interactive, the owner's)
**Files:** scripts/r2.py (new), tests/r2_test.py (new), scripts/backup-db.sh, scripts/restore-db-test.sh, tests/backup-test.sh, scripts/validate.sh, Makefile, scripts/vps/README.md, agents/DEPLOY.md (modify)
**What:** `r2.py offsite|put-set|prune|list|get-set|check` (stdlib SigV4, path-style, Content-MD5 on every PUT, SHA256SUMS
uploaded last and checked on download); `backup-db.sh` ends with `r2.py offsite` (note and exit 0 without `r2.env`);
`restore-db-test.sh <db> r2[:<stamp>]`; `make db-r2 [cmd=check|list]`. `offsite` = upload + `prune` (restic-style `retention()`: 7 daily, 5 weekly, 3 monthly, counted over periods that have
a set; incomplete sets over a day old go too; a set a bucket lock holds is kept with a warning). README: bucket, 6-day
lock, no lifecycle rule, token.
**Validate:** `python3 tests/r2_test.py` (AWS vectors, fake S3 that verifies signatures) and the R2 cases in
`tests/backup-test.sh`; live: `make db-r2` → `R2 ok`, `make db-restore-test db=wishlists set=r2` → `restore ok`.
**Status:** ✅ code (2026-12-07); live check after the owner's R2 setup

## Validation
- `scripts/validate.sh` passes (includes `backup-test` and `r2 test`).
- On the VPS: `make db-backup` prints the set and sizes; `make db-restore-test db=wishlists` prints `restore ok`.

## Human test steps (preprod)
None on preprod. On the VPS (scripts/vps/README.md): after the R2 setup, `make db-r2` prints `R2 ok` and
`make db-restore-test db=wishlists set=r2` prints `restore ok`; after the next prod release, install the timer, then
`systemctl --user list-timers engineerfamily-db-backup.timer` shows the next 03:30 UTC run.

## Decisions
1. Dumps stay on the VPS as `dev` in `~/backups` (not `/srv`), 3 nights; R2 holds the full history (owner, 2026-12-07:
   fully in the cloud, no PC and nothing in agent-runner; R2's free tier covers it, and it is a different provider).
6. `scripts/r2.py` speaks the S3 API with the standard library (SigV4, checked against AWS's published vectors): nothing
   to install on the VPS, and no third-party binary holds the token.
7. Rotation is the script's (owner, 2026-12-07): 7 daily, 5 weekly, 3 monthly, newest set per period. There is no
   lifecycle rule, which would cut the monthlies short. A 6-day bucket lock keeps the last week safe from a stolen token.
2. Custom-format dumps (`-Fc`) per database, so one database restores without touching the others.
3. Roles are dumped without passwords; a rebuild re-sets them from `.env` with the `init-*-db.sh` scripts.
4. The restore drill uses a throwaway container, so testing a backup never writes to prod.
5. A systemd user timer with `Persistent=true`, so a night missed during a reboot runs at boot.
