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
