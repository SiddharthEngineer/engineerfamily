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

## Routes: agree on one before acting, then never add to it
Every change or deploy follows a **route** the owner chose in chat. **Default route: `standard`** (the owner changes this
line, e.g. to `careful` while many people use the site).

| Route | Code lands | Review | Browser QC | Prod deploy |
|---|---|---|---|---|
| `fast` | direct push to `main`, any size (validate.sh must pass) | no | no | `make prod-release qc=skip` |
| `standard` | PR, merges on green CI + `review-ok` | yes | no | `make prod-release qc=skip` |
| `careful` | PR labelled `qc-requested` | yes | PR QC + release QC | `make prod-release v=<QCed tag>` |

Any step can be overridden ("standard, but QC the PR", "fast, but no deploy"). Deploy is `none`, `preprod` or `prod`.
- **Confirm first.** Before the first action that changes anything outside the working tree (push, PR, label, merge,
  tag, preprod, prod), reply with the route and the exact steps, and what you will *not* do:
  `Route: fast (deploy only). I'll run make prod-release v=v1.9.0 qc=skip on the VPS. No code changes, no QC. Go?`
  Then wait. Skip the wait only when the owner's message already names both the route and the target ("fast: ship
  v1.9.0 to prod"); still post the one-line route before starting.
- **Deploy requests ship code that already exists.** "Deploy", "push it to prod" or "ship that release" never authorize
  writing, fixing, merging or re-tagging code. If what's asked can't ship as is, stop and say why.
- **Stop and ask, never expand.** Hitting a gate (a missing QC receipt, red CI, a failed health check), finding a bug, or
  needing any step outside the confirmed route: stop, report what you found, and offer two or three options (e.g. "ship
  anyway with `fast`", "QC first", "fix it in a new session with `/plan`"). Bugs found in QC or after a deploy are
  reported, never fixed in the same turn.
- **One job per session.** New work the owner raises mid-session (a fix, a feature) gets its own route confirmation; a
  code change starts a fresh session with `/plan` unless the owner says to do it here.

## Workflow (skills in `.claude/skills/`, mirrored to `.agents/skills/` for Codex by `scripts/sync-skills.sh`)
The owner starts workflow agents interactively on the VPS, PC or laptop. GitHub PRs, labels and comments form the queue.
The VPS health and backup schedules operate independently.
- `/plan` (with the owner; asks the route and `Merge: auto|hold`) → `/implement <plan>` → lands it. `/ship` lands loose
  work or merges a ready PR. `/deploy` puts existing code on preprod or prod after confirming the route. `/status`
  shows everything open.
- **Review:** `.github/workflows/review.yml` runs on the self-hosted `ef-review` runner on the VPS (not GitHub's
  machines; `agents/DEPLOY.md` "Review runner"). When a PR opens, Claude and/or Codex review it, per the body's
  `Reviewers: claude|codex|both` line (default both), through `scripts/agent/review.py` and `review-prompt.md`. Re-run
  with the label `review` (both), `review-claude` or `review-codex`. Each agent posts a review and labels
  `<agent>-ok|<agent>-changes`; the overall label is `review-changes` if any says changes, else `review-ok` once
  every requested agent is ok. A reviewer that fails (sign-in, usage limit) fails the job and sets no `review-ok`.
  A PR that moves `components.toml` pins also gets each moved child's code (old tag to new tag) reviewed. On
  `make prod-release`'s `release-pins` PR the verdict is only reported and a failed reviewer is a warning, not a gate.
- **QC:** `/qc`, run in the desktop app on the PC or laptop, deploys every PR labelled `qc-requested` to preprod, tests
  it in the built-in browser, comments a verdict, labels it `qc-passed` or `qc-failed`, and takes preprod down.
- Labels: `qc-requested`, `qc-passed`, `qc-failed`, `on-preprod` (what preprod runs now), `review`, `review-claude`,
  `review-codex` (requests), `review-ok`, `review-changes` (overall), `claude-ok`, `claude-changes`, `codex-ok`,
  `codex-changes` (per agent), `release-qc` (release QC issues).

## Deploys
- **Preprod:** one shared stack, deployed only by `/preprod` and `/qc` (any branch or tag, several PRs through a `qc/<stamp>`
  integration branch) and taken down by them when they finish. Underneath, `make preprod-deploy ref=<tag|branch>
  [strelitzia=|wordle=|wishlists=<branch>]` on the VPS (never a sha); `pinned=1` with a site tag stages a release
  batch with its production pins. Agents may deploy and take down preprod whenever the owner has started `/preprod` or
  `/qc` (owner's standing approval), or when a confirmed route's deploy is `preprod`.
- **Release QC** (`careful`): `make prod-release v=<tag>` deploys only a site tag whose pinned batch passed browser QC:
  `/qc release vX.Y.Z` records the approval with `make qc-approve v=<tag>` on the VPS (a `qc/release` commit
  status on the tag's commit, linking the QC report). `qc=skip` (`fast`, `standard`)
  ships without one, and records the skip so `make prod-changes` and `make qc-verify` show it.
- **Prod:** only when the owner's message in this session asks for it, on the tag and route you confirmed (an agent may
  then run it over `ssh vps`, answering the y/N with `printf 'y\n' |`). `make prod-release [v=X.Y.Z] [dry=1] [qc=skip]`
  ships a tag with its `components.toml` pins (one preview, one y/N), health-checks, then promotes the engineerfamily
  release and each child release whose pin moved. With no `v=` it first moves child pins to their newest tags (one
  release-pins PR, which gets the next tag); without `qc=skip` it then stops for release QC, with `qc=skip` it ships
  that tag. "Latest code on prod" is `make prod-release qc=skip`. Preview with `dry=1` first and show the owner.
  Rollback: `make deploy-prod ref=<previous tag>` (children follow its pins; promotes nothing).
  `make prod-changes` shows what will ship. `strelitzia-deploy`/`wordle-deploy` are for hand fixes only.
- After a deploy, check from outside, through Cloudflare: `curl -s -o /dev/null -w "%{http_code}" https://<host>/`. A check
  against `127.0.0.1:8080` doesn't prove the public hostname routes to the right nginx.

## Rules
- Public repo (`origin` = SiddharthEngineer/engineerfamily, base `main`, merge commits).
- Validate before claiming a config works: `scripts/validate.sh`.
- Never commit server-only files (`.env`, `services/nginx/ssl/`, `.htpasswd*`). Never print secrets.
- Never `chown`, force-push `main`, drop volumes or databases, or run as root.
- Prod moves only on the owner's word in this session: `make prod-release`, or `make deploy-prod ref=<tag>` for a
  rollback, on the confirmed tag and route. Never `strelitzia-deploy`/`wordle-deploy`, restart prod or run
  `-p engineerfamily` commands unless the owner names that exact command. Tags come only from `versions.py sync`.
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
after `review-ok`, green CI and, if it asked for QC, `qc-passed`. A merge deploys nothing. These are the defaults for
`standard` and `careful`. The `fast` route, or the owner saying so in chat ("push it direct, no review"), overrides
them for that change: repeat the override in the route confirmation and put `Route: fast (owner)` in the commit message.

## Review guidelines (read by both reviewers on the `ef-review` runner)
- Report only P0 (breaks prod, a security hole, data loss, a secret in the diff) and P1 (a real bug, a broken rule above,
  a missing migration or validation step). No style nits.
- Check the diff against its plan (`agents/plans/<slug>.md`, linked in the PR): nothing outside **Files**, and each
  task's Validate really proves it.
- Flag: weakened or deleted tests or asserts; anything that touches prod targets, `/srv` or volumes; nginx changes
  without the matching `nginx.{local,preprod,prod}.conf` changes; compose changes that `scripts/validate.sh` wouldn't catch.
- Name browser checks code review can't settle, so `/qc` runs them.
