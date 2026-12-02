# Plan: Xmas Wishlists 1/2: `wishlists` service, DB, make targets, pins
**Status:** 🟡 2026-12-02: all tasks built, PR open; the user reinstalls `scripts/vps/engineerfamily-deploy` (root) before the next deploy
**Risk:** review (compose, Makefile, scripts)
**Depends on:** xmas-gifts [wishlists-10-web-admin](https://github.com/SiddharthEngineer/xmas-gifts/blob/main/agents/plans/wishlists-10-web-admin.md) (the app image is complete)
**Queue:** after xmas-gifts/wishlists-10-web-admin (queued by hand 2026-12-01)

## Goal
engineerfamily runs the Xmas Wishlists app (repo SiddharthEngineer/xmas-gifts, the third child after Strelitzia and
Wordle) as a `wishlists` container with its own Postgres DB, deployed like Wordle: preprod floats on xmas-gifts' newest
tag, prod follows a `components.toml` pin. No routing yet (plan 2/2). Prod stays off until the user's go-live.

## Context
- App spec: https://github.com/SiddharthEngineer/xmas-gifts/blob/main/agents/design.md §2 (one image, port 8000,
  everything under `/wishlists/`, `WISHLISTS_DATABASE_URL`, health `/wishlists/api/health`) and §3 (it trusts the
  `X-Auth-Request-*` headers, so only nginx may reach it).
- `docker-compose.preprod.yml:107-137` (strelitzia: DB URL, `depends_on` healthy postgres, `dashboard` network; wordle:
  build context `../Wordle-preprod`, `cpus`, `mem_limit`), `:6-22` (nginx `depends_on` and networks), `:88-100`
  (postgres-db networks), `:139-146` (networks). Prod: `docker-compose.prod.yml:3-24`, `:89-112`, `:113-153`.
- `scripts/init-strelitzia-db.sh` (whole file, 50 lines): the pattern for `scripts/init-wishlists-db.sh`.
- `Makefile:20-35` (dirs, `pin`), `:153-179` (prod child targets), `:183-206` (`preprod-deploy`), `:227-247` (preprod
  child targets), `:7-16` (`.PHONY`), `:60-95` (help).
- `scripts/preprod-pins.sh:30-36` (the `case` mapping a component to its `/srv/<Repo>-preprod` checkout),
  `scripts/prod-release.sh:43` (repos synced), `:113` (health list text), `scripts/prod-changes.sh:14-16,82`.
- `components.toml` (whole file), `.env.template:27-45`.
- Already on the VPS (setup, 2026-12-01): `/srv/xmas-gifts-preprod` and `/srv/xmas-gifts-prod` (detached at `v0.1.0`),
  `WISHLISTS_DB_PASSWORD_PREPROD` in `/srv/engineerfamily-preprod/.env`. Not yet: the prod password.
- Gotchas: `v0.1.0` (the pin's starting tag) is the old Streamlit app with no Dockerfile, so the **prod** service sits
  behind the compose profile `wishlists` (prod's `.env` turns it on at go-live) and is not in prod nginx's `depends_on`
  (a profiled-out dependency fails `config`). The init script's password must be alphanumeric. Agents can't run `make`:
  check with `scripts/validate.sh` (compose `config -q` for every env, `bash -n`).

## Tasks
### Task 1: Compose services and env template
**Runs:** unattended
**Files:** docker-compose.preprod.yml (modify), docker-compose.prod.yml (modify), .env.template (modify)
**What:** a `wishlists` service in both: `build.context: ../xmas-gifts-preprod` / `../xmas-gifts-prod`,
`restart: unless-stopped`, `WISHLISTS_DATABASE_URL=postgresql+psycopg://wishlists:${WISHLISTS_DB_PASSWORD_PREPROD}@postgres-db:5432/wishlists_preprod`
(prod: `${WISHLISTS_DB_PASSWORD}`, DB `wishlists`), `depends_on: postgres-db: condition: service_healthy`,
`mem_limit: 256m`, and a new network `wishlists` shared only by nginx, postgres-db and wishlists (comment why, like
`dashboard`). Preprod nginx `depends_on` gains `wishlists`; prod's doesn't. Prod service: `profiles: ["wishlists"]`.
`.env.template`: a Wishlists section with both passwords (empty) and `COMPOSE_PROFILES` note.
**Validate:** `scripts/validate.sh` → every compose `config -q` PASS
**Status:** ✅ 2026-12-02 (this commit)

### Task 2: DB init script and make targets
**Runs:** unattended
**Files:** scripts/init-wishlists-db.sh (new), Makefile (modify)
**What:** `init-wishlists-db.sh [prod|preprod]`: role `wishlists`, DB `wishlists` (prod) / `wishlists_preprod`
(preprod), passwords `WISHLISTS_DB_PASSWORD` / `WISHLISTS_DB_PASSWORD_PREPROD`, idempotent, same checks as the
Strelitzia one. Makefile: `XMAS_PROD_DIR ?= /srv/xmas-gifts-prod`, `XMAS_PREPROD_DIR ?= /srv/xmas-gifts-preprod`;
`wishlists-db-init`, `wishlists-deploy` (like `wordle-deploy`, using the `wishlists` pin, `$(PROD) --profile wishlists
up …`), `wishlists-logs`, `preprod-wishlists-db-init`, `preprod-wishlists-deploy`, `preprod-wishlists-logs`,
`preprod-wishlists-seed member=<email>` (runs `python scripts/seed_demo.py --member $(member)` in the preprod
container). `preprod-deploy`: accept `wishlists=` like `wordle=`, export `XMAS_PREPROD_DIR`, and before `up` run the
init script for preprod when `WISHLISTS_DB_PASSWORD_PREPROD` is in the preprod `.env` (print a skip line otherwise).
Help text and `.PHONY` for every new target.
**Validate:** `bash -n scripts/init-wishlists-db.sh && scripts/validate.sh` → PASS lines
**Status:** ✅ 2026-12-02 (this commit)

### Task 3: Pins and release scripts
**Runs:** unattended
**Files:** components.toml (modify), scripts/preprod-pins.sh (modify), scripts/prod-release.sh (modify), scripts/prod-changes.sh (modify)
**What:** `components.toml`: `[wishlists]` with `repo = "SiddharthEngineer/xmas-gifts"`, `tag = "v0.1.0"`,
`service = "wishlists"`, `hold = "go-live after the user's preprod review (xmas-gifts ROADMAP X3)"`. `preprod-pins.sh`:
`wishlists) dir=${XMAS_PREPROD_DIR:-/srv/xmas-gifts-preprod}`. `prod-release.sh`: sync `xmas-gifts` too (it has
`[release]`); no prod health check for it yet (comment: added at go-live). `prod-changes.sh`: map `wishlists` to
`/srv/xmas-gifts-prod` and `~/src/xmas-gifts` (its checkout names don't follow `<Repo>` from the component name).
**Validate:** `bash -n scripts/*.sh && scripts/validate.sh` → PASS lines
**Status:** ✅ 2026-12-02 (this commit; also maps `wishlists` in `scripts/vps/engineerfamily-deploy`, which refuses unknown components)

### Task 4: Docs
**Runs:** unattended
**Files:** README.md (modify), agents/ROADMAP.md (modify)
**What:** README: a `wishlists` row in the subdomain table ("engineerfamily.net/wishlists/, Xmas Wishlists, FastAPI +
React, `wishlists` container from `/srv/xmas-gifts-<env>`, sign-in required, families gate it"), the architecture list,
and the make targets. ROADMAP: set this plan's row.
**Validate:** `scripts/validate.sh` → PASS lines
**Status:** ✅ 2026-12-02 (this commit)

## Validation
- `scripts/validate.sh` passes.
- On preprod (runner's preprod stage, `make preprod-deploy ref=origin/agent/wishlists-1-service`): the deploy log shows
  `→ wishlists at v0.x.y (newest)` and `created database wishlists_preprod` (or `exists`); `docker compose -p
  engineerfamily-preprod ps wishlists` is healthy.

## Human test steps (preprod)
None (no route yet; plan 2/2 has the checks).

## Decisions
1. A separate `wishlists` network, so only nginx can send it identity headers.
2. Prod service behind a profile and the pin on hold until the user's go-live, so a prod release can't build the old
   Streamlit tag or start an unreviewed app.
