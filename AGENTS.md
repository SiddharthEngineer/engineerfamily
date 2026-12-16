# AGENTS.md (auto-loaded every session through CLAUDE.md; keep it short)

engineerfamily: the Docker stack on the Hetzner VPS behind Cloudflare. nginx routes by hostname and path to Flask (`app`), the
Strelitzia dashboard (`engineerfamily.net/strelitzia/dashboard/`) and, behind opt-in compose profiles, Streamlit and Umami.
Layout and routing are in `README.md`; how deploys work is in `agents/DEPLOY.md`.

## Map
- `services/`: `app/` (Flask home page and site auth), `nginx/` (`nginx.{local,preprod,prod}.conf`), `strelitzia/` and
  `shared/` (static files nginx serves), `streamlit/`.
- `docker-compose.base.yml` + `docker-compose.{local,preprod,prod}.yml`; `.env.template` (the real `.env` files live in `/srv`).
- `components.toml`: the child tags prod runs (`scripts/components.py` reads it). Group pin updates for browser QC in a release pins PR.
- `Makefile`: dev, preprod and prod targets (they act on the `/srv` checkouts wherever make runs); `make prod-changes`.
- `scripts/`: `validate.sh`, `prod-changes.sh`, `site-version.sh` (header version), DB setup, `vps/` (deploy user and SSH hardening).
- `agents/ROADMAP.md`: the only status tracker. `agents/plans/<slug>.md`: one spec per change (`done/` holds the archive).

## Validate (run before claiming a config works)
`scripts/validate.sh`: `bash -n` on the scripts, compose `config -q` for local/preprod/prod with `.env.template`, and `nginx -t`
for each conf. CI runs the same on every PR.

## Workflow (skills in `.claude/skills/`, mirrored to `.agents/skills/` for Codex by `scripts/sync-skills.sh`)
The owner starts workflow agents interactively on the VPS, PC or laptop. GitHub PRs, labels and comments form the queue.
The VPS health and backup schedules operate independently.
- `/plan` (with the owner; asks how it lands: `direct`, `pr` or `pr+qc`, `Merge: auto|hold`) → `/implement <plan>` → lands
  it. `/ship` lands loose work or merges a ready PR. `/status` shows everything open.
- **Review:** `.github/workflows/review.yml` reviews every PR when it opens (re-run: add the `review` label) and labels it
  `review-ok` or `review-changes`.
- **QC:** `/qc`, run in the desktop app on the PC or laptop, deploys every PR labelled `qc-requested` to preprod, tests
  it in the built-in browser, comments a verdict, labels it `qc-passed` or `qc-failed`, and takes preprod down.
- Labels: `qc-requested`, `qc-passed`, `qc-failed`, `on-preprod` (what preprod runs now), `review`, `review-ok`,
  `review-changes`, `release-qc` (release QC issues).

## Deploys
- **Preprod:** one shared stack, deployed only by `/preprod` and `/qc` (any branch or tag, several PRs through a `qc/<stamp>`
  integration branch) and taken down by them when they finish. Underneath, `make preprod-deploy ref=<tag|branch>
  [strelitzia=|wordle=|wishlists=<branch>]` on the VPS (never a sha); `pinned=1` with a site tag stages a release
  batch with its production pins. Agents may deploy and take down preprod whenever the owner has started `/preprod` or
  `/qc` (owner's standing approval). Prod stays the owner's.
- **Release QC:** `make prod-release` deploys only a site tag whose pinned batch passed browser QC: `/qc release vX.Y.Z`
  records the receipt with `make qc-approve v=<tag>` on the VPS.
- **Prod:** only with the user's explicit go-ahead, every time. `make prod-release [v=X.Y.Z] [dry=1]` ships the newest tag
  with its `components.toml` pins (one preview, one y/N), health-checks, then promotes the engineerfamily release and each
  child release whose pin moved. Rollback: `make deploy-prod ref=<previous tag>` (children follow its pins; promotes nothing).
  `make prod-changes` shows what will ship. `strelitzia-deploy`/`wordle-deploy` are for hand fixes only.
- After a deploy, check from outside, through Cloudflare: `curl -s -o /dev/null -w "%{http_code}" https://<host>/`. A check
  against `127.0.0.1:8080` doesn't prove the public hostname routes to the right nginx.

## Rules
- Public repo (`origin` = SiddharthEngineer/engineerfamily, base `main`, merge commits).
- Validate before claiming a config works: `scripts/validate.sh`.
- Never commit server-only files (`.env`, `services/nginx/ssl/`, `.htpasswd*`). Never print secrets.
- Never `chown`, force-push `main`, drop volumes or databases, or run as root.
- Prod is the user's: never tag, deploy or restart prod (`prod-release`, `deploy-prod`, `strelitzia-deploy`, `-p engineerfamily`).
- Make targets act on the `/srv` checkouts wherever they run. Never edit, commit or merge inside `/srv` by hand.
- Browser testing uses only the Google accounts the owner signed into the QC browser: two admins (the dev test account
  and the owner's own) and one non-admin. Use the dev test account by default, the non-admin for permission checks, and
  the owner's own account only when a step names it. Never sign in, sign out or type a password yourself.
- When a plan task finishes: set its Status in the plan and the ROADMAP row. Git history and PRs are the changelog.

## Long-running commands (builds, deploys, `npm ci`, test suites, CI)
Every check on a running command is a model call that resends the whole conversation: a 40 s poll loop on a 200k-token
session burned most of a 5-hour Codex limit in 38 minutes (2026-12-16). So the waiting happens in the shell, not the model:
- Run it as **one** blocking call with the longest timeout the tool allows (Claude Code: Bash `timeout` up to 600000 or
  `run_in_background` and wait for the notification; Codex: one `exec_command` with a long timeout). Send the output to a
  log and return only its tail: `<cmd> > /tmp/<job>.log 2>&1; s=$?; tail -n 40 /tmp/<job>.log; exit $s`.
- CI: `gh pr checks <n> --watch --interval 60` or `gh run watch <id> --exit-status --interval 60`, as that one call.
- Never poll: no empty `write_stdin`, `wait` or `sleep` loops, no repeated `gh pr checks` or log reads to see how it's
  going. If the tool hands back before the job ends, wait again for the longest time it allows, not seconds.
- Still not done after ~20 minutes: stop, tell the owner what's running and how to check it, and end the turn.

## Landing changes
Base `main`. `direct` (a fast-forward push after validation) is for docs, plans, ROADMAP, tests and small reversible
fixes: at most two substantive files and 25 changed lines (plan bookkeeping excluded) that the gate (`make gate`) passes
as `low`. Auth, permissions, data, CI, deploys, release controls and agent tooling always go through a PR. A PR merges
after `review-ok`, green CI and, if it asked for QC, `qc-passed`. A merge deploys nothing.

## Review guidelines (read by the review Action and Codex review)
- Report only P0 (breaks prod, a security hole, data loss, a secret in the diff) and P1 (a real bug, a broken rule above,
  a missing migration or validation step). No style nits.
- Check the diff against its plan (`agents/plans/<slug>.md`, linked in the PR): nothing outside **Files**, and each
  task's Validate really proves it.
- Flag: weakened or deleted tests or asserts; anything that touches prod targets, `/srv` or volumes; nginx changes
  without the matching `nginx.{local,preprod,prod}.conf` changes; compose changes that `scripts/validate.sh` wouldn't catch.
- Name browser checks code review can't settle, so `/qc` runs them.
