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
`dev` (a systemd user timer, so no root at run time). Dumps go to `~dev/backups/engineerfamily-db/`, 3 nights kept; the
owner's PC pulls a weekly copy (agent-runner coordinator, `--backup-dir`). Restore: `agents/DEPLOY.md`, "Database backups".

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
