# VPS deploy script

Server-side half of prod deploys: `scripts/deploy-prod.sh` (`make deploy-prod`, `make prod-release`) runs
`sudo /usr/local/sbin/engineerfamily-deploy deploy prod`, then `status prod`. Install as root:

| File | Install to | Mode |
|---|---|---|
| `engineerfamily-deploy` | `/usr/local/sbin/` | `root:root 755` |
| `sshd-00-hardening.conf` | `/etc/ssh/sshd_config.d/00-hardening.conf` | check with `sshd -t` |

It deploys exactly what `origin/<env>` holds. Git runs as `deploy`, which owns the `/srv` checkouts (`deploy:srv`);
docker compose runs as root. `deploy` has no SSH access, sudo rights or docker group: it is only the checkouts' owner.

Until 2026-12-05 a GitHub workflow (`deploy.yml`) SSHed in as `deploy` through a ForceCommand wrapper. SSH became
tailnet-only, so that path and its wrapper, sudoers entry and GitHub secrets were removed (#104).

## Database backups

`engineerfamily-db-backup.{service,timer}` run `scripts/backup-db.sh` from the prod checkout every night at 03:30 UTC as
`dev` (a systemd user timer, so no root at run time). Dumps go to `~dev/backups/engineerfamily-db/`, 3 nights kept, and
every night the run also uploads the set to Cloudflare R2 and rotates R2's copies (the newest set of each of the last 7 days, 5 weeks (ISO) and 3 months (this month and the two before), about 13 sets).
Restore: `agents/DEPLOY.md`, "Database backups".

### Cloudflare R2 (once, in the Cloudflare dashboard)

About 13 sets of a few hundred KB each: a few MB, well inside R2's free tier (10 GB-month of Standard storage).

1. **R2 Object Storage → Create bucket:** name `engineerfamily-db-backups`, location Automatic, default storage class
   **Standard** (the free tier doesn't cover Infrequent Access). Keep it private: no public access, no custom domain.
2. **No object lifecycle rule:** `scripts/r2.py` does the rotation, and a lifecycle rule would delete the weekly and
   monthly copies early.
3. **Bucket → Settings → Bucket lock rules → Add rule:** prefix `engineerfamily-db/`, retain for **6 days**. Nobody, not
   even a stolen VPS token, can delete a set younger than that, so the last week survives. Keep it under 7 days: the
   rotation deletes daily sets once they are a week old, and a longer lock would make it skip them (it warns and keeps
   them).
4. **R2 Object Storage → Manage API tokens → Create API token:** permission **Object Read & Write**, applied to the
   `engineerfamily-db-backups` bucket only, no expiry. Copy the Access Key ID and Secret Access Key (shown once) and
   your Account ID (in the S3 endpoint `https://<account id>.r2.cloudflarestorage.com`).

On the VPS, as `dev`, put them in a file only `dev` can read (never in a repo or a `/srv` `.env`):

```bash
mkdir -p -m 700 ~/.config/engineerfamily
install -m 600 /dev/null ~/.config/engineerfamily/r2.env
nano ~/.config/engineerfamily/r2.env
#   R2_ACCOUNT_ID=…
#   R2_ACCESS_KEY_ID=…
#   R2_SECRET_ACCESS_KEY=…
#   R2_BUCKET=engineerfamily-db-backups
cd ~/src/engineerfamily && git pull --ff-only   # on main, once the backups PR has merged
make db-r2                                      # R2 ok: bucket engineerfamily-db-backups, 0 sets
make db-backup                                  # … R2: uploaded <stamp> (… KiB) to engineerfamily-db-backups
make db-restore-test db=wishlists set=r2        # restore ok: wishlists (9 tables), from R2's copy
```

Rotating the token: create a new one, edit `r2.env`, `make db-r2`, then delete the old token in the dashboard.

### Timer

Install once, after the first prod release that ships `scripts/backup-db.sh`:

```bash
sudo loginctl enable-linger dev        # user timers run with nobody logged in
mkdir -p ~/.config/systemd/user
cp /srv/engineerfamily-prod/scripts/vps/engineerfamily-db-backup.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now engineerfamily-db-backup.timer
systemctl --user list-timers engineerfamily-db-backup.timer   # NEXT shows tonight's 03:30 UTC (+ up to 10 min)
systemctl --user start engineerfamily-db-backup.service        # optional: one run now
journalctl --user -u engineerfamily-db-backup -n 20            # "backup set …" and the dump sizes
```

Copy the units again only when these files change; the script itself updates with every prod release.

## Health timer

`engineerfamily-health.{service,timer}` run `scripts/vps/health.py tick` from the prod checkout every 15 minutes as `dev`.
A tick runs the routine cleanup rules once a day (Docker build cache over 3 GB, exited containers, stale `/tmp`) and the
pressure rules only while disk is over 80% (all build cache, images unused 7 days, uv and pip caches, old Playwright
builds). It never touches Docker volumes, `/srv` or `~/backups` (`scripts/backup-db.sh` rotates those). Then it opens
an issue labelled `vps-health` in this repo per problem (disk 80%/90%, under 400 MB memory available, over 2 GB swap,
15-minute load over 2 per CPU for 15 minutes), comments daily while it lasts and closes it on recovery. Memory
notices list the open Claude sessions.

When a new problem opens (at most every 6 hours), the tick runs **Codex with full access** (`codex exec --sandbox
danger-full-access`, `dev`'s ChatGPT login) on `scripts/vps/health-diagnose.md`: it finds what uses the space or
memory, and may run safe cleanup (caches, unused images, build cache, old `/tmp`). Its reply (what it ran and what's
left for you) can name processes and paths, so it stays on the VPS (`~/.local/state/engineerfamily/diagnoses/`, mode
0600, newest 20); once the issue is open, a comment on it says where, and `python3 /srv/engineerfamily-prod/scripts/vps/health.py report` prints it. The prompt forbids volumes, databases, `/srv`, `~/backups`, repos, logins, sudo and
stopping anything, but full access means those are rules it follows, not limits it can't cross. If Codex is missing,
signed out or fails, the issue has no note. Disk issues also list the largest directories. Read-only views: `python3 scripts/vps/health.py
check`, `… clean --dry-run`, `… sessions`, `… report`; `… diagnose --force` runs the Codex diagnosis now.

Config (optional), a file only `dev` reads: `~/.config/engineerfamily/health.env` with `NTFY_TOPIC=…` (GitHub sends no
push for issues your own account opens), `HEALTH_REPO=owner/name`, and threshold overrides (`DISK_CLEAN_PCT=85`, …;
see the script's docstring). State and log: `~/.local/state/engineerfamily/health.{json,log}`.

Install once, after the first prod release that ships `scripts/vps/health.py`, replacing agent-runner's cron line:

```bash
install -m 600 /dev/null ~/.config/engineerfamily/health.env
grep '^NTFY_TOPIC=' ~/.config/agent-runner/env >> ~/.config/engineerfamily/health.env   # keep the same push topic
python3 /srv/engineerfamily-prod/scripts/vps/health.py clean --dry-run                  # what a cleanup would free
crontab -l | grep -v 'agent-runner health tick' | crontab -                             # drop the old tick
cp /srv/engineerfamily-prod/scripts/vps/engineerfamily-health.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now engineerfamily-health.timer
systemctl --user start engineerfamily-health.service && journalctl --user -u engineerfamily-health -n 20
```

Close any open `[vps]` issues left in the agent-runner repo by hand; the new tick tracks only its own.
