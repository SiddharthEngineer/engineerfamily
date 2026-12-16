# engineerfamily deploys

How engineerfamily releases and deploys work: versions and releases, the header's version text, preprod and prod deploys, the prod deploy script,
and the VPS layout. Moved here from `README.md` on 2026-10-19 (ef-agents-layout). Prod deploys are always the user's call.
Before a prod deploy, `make prod-changes` shows what will ship.

### Versions and releases

Versions come from `scripts/agent/versions.py` (repos and clones in `agents/release.toml`), not from hand-made tags.
The old `agent-runner run` cron tagged every merge. Tags are now made when a release is prepared (`make prod-release`
step 1 syncs all four repos; `make release-status` shows where each stands). VPS health and backup schedules run separately.

1. **A sync tags everything merged since the last tag as the next patch**, `v1.4.2` → `v1.4.3`, and the GitHub
   pre-release `v1.4` moves to it, its notes listing every patch and PR in the minor.
2. **`make prod-release` deploys a tag and promotes its release** (below): `v1.4` becomes a full, Latest release.
3. **The next merge starts the next minor**: `v1.5.0` and a new `v1.5` pre-release. Major bumps stay by hand
   (`python3 scripts/agent/versions.py promote … --next-major`).

Plan or doc commits pushed straight to `main` do not trigger a tag on their own. Deployable direct commits are tagged by the next sync once their push CI passed. The old `v*-preprod` tags and `release-v*` branches stay as
history; nothing creates them any more.

`prod` is the deployment state branch: it points to what prod runs, and `scripts/deploy-prod.sh` moves it. The `preprod`
branch is just the local branch name in `/srv/engineerfamily-preprod`; `git -C /srv/engineerfamily-preprod log -1` is
the source of truth for what preprod runs.

#### What the header shows

Every deploy writes `services/shared/version.json` (`{"label", "url"}`, gitignored) with `scripts/site-version.sh`, and
`<ef-profile>` in `services/shared/site-header.js` shows it in small muted text just left of the avatar (or Sign in), on
every page including the Strelitzia dashboard. It links to GitHub:

| Where | Shows | Links to |
|---|---|---|
| prod, at a tag | `v1.4` (the minor) | that tag's release |
| preprod, at a tag | `v1.4.2` | that tag's release |
| preprod, on a PR branch | `agent/site-version` | the branch's PRs |
| preprod, on `main` past a tag | `v1.4.2+3` (3 untagged commits) | the compare view from the tag |
| anything else | the short sha | the commit |

It shows as its own section of the avatar menu (signed in only), between the name/email and the links. No
`version.json` (local dev, or prod before the deploy script is reinstalled) means no version section. The header fetches
it once per page with `cache: 'no-store'`, so a deploy shows up on the next page load.

### Child repo pins (`components.toml`)

`components.toml` at the repo root pins each child repo (Strelitzia, Wordle, xmas-gifts) to a tag: `tag` is the version **prod**
runs. Prod deploys check each child out at its pin in `/srv/<Repo>-prod` before they build, so an engineerfamily tag names
one exact set of versions: deploying it deploys its pins, and rolling back rolls the children back too. A ref from before
the pins (no `components.toml`) leaves the child checkouts as they are.

- **Release pins.** For browser QC, group the intended pin changes in a PR before staging the batch.
  The unversioned `make prod-release` flow creates its own pins PR when it finds newer tags.
  `hold = "reason"` keeps that automatic flow from moving the component.
- **Preprod pins for QC.** `preprod-deploy pinned=1` uses each production pin. Without that option, the command defaults to
  the newest `vX.Y.Z` tags on GitHub and
  prints `→ <name> at <ref> (newest|override|preprod key)`. `strelitzia=<tag|branch>` / `wordle=<tag|branch>` override one
  child for one deploy (e.g. an engineerfamily branch with a child branch); an optional `preprod = "<tag|branch>"` key on a
  component freezes preprod on it.
- **Reading them:** `python3 scripts/components.py list` (or `get <name> tag`, `newest <name>`); `check [--remote]` is the
  validation `scripts/validate.sh` runs (`--offline` skips checking the tags exist on GitHub). `set <name> tag <vX.Y.Z>` is
  prod-release's edit.
- **`make strelitzia-deploy` / `make wordle-deploy`** default to the pin in `/srv/engineerfamily-prod/components.toml`;
  `ref=` still overrides (e.g. `ref=origin/trunk` for a hand deploy of the head). Prod's pins never float.
- The root deploy script maps component names to `/srv` dirs itself and takes only a `vX.Y.Z` tag from the repo.

### Deploying

#### Preprod Deploy

Run on the VPS, from any directory (e.g. the dev clone):

```bash
make preprod-deploy ref=main                       # main
make preprod-deploy ref=agent/x                    # a pushed branch, before merging (origin/agent/x works too)
make preprod-deploy ref=v1.6.6                     # a tag
make preprod-deploy ref=agent/x strelitzia=agent/y # with one child on a branch instead of its newest tag
```

`ref=` is required and must be a `vX.Y.Z` tag or a branch on origin; a sha, `HEAD~1` or anything else is refused before
anything is checked out (`scripts/preprod-ref.sh`), and so are the child overrides, the `preprod` key and
`make preprod-wordle-deploy [ref=<tag|branch>]` (default: Wordle's newest tag). It checks the ref out in
`/srv/engineerfamily-preprod`, the children at their newest tags (or override, or `preprod` key), writes `version.json`
(the header shows the tag, the branch, or `vX.Y.Z+N` for main), rebuilds the stack (`up -d --build --remove-orphans`) and
recreates nginx. Push first, because it deploys what is on GitHub.

#### Browser QC for a release batch

Run `/qc release <tag>` from the desktop app. It deploys the pinned batch over `ssh vps`, tests it, and after a pass
runs `make qc-approve v=<tag> report=<issue url>` and `make qc-verify v=<tag>` in `~/src/engineerfamily` on the VPS.
Receipts live in `~/.local/state/engineerfamily/qc/`; the verifier also reads the ones the E19 pilot wrote to
`~/.local/state/agent-runner/qc/` (v1.9.0).

##### Release batch steps

After code review and merge, choose a single engineerfamily release tag for the batch. If the batch includes child
changes, open one engineerfamily PR that updates the relevant `components.toml` pins to their merged child tags.
Use the site tag for the merged pins PR. Review the release contents with `make prod-changes v=<site-tag>`.
Use a candidate at or after the first buildable Wishlists pin (`v0.2.11` in the site manifest). Earlier site
tags can pin the legacy Streamlit tag without a Dockerfile. The Wishlists production profile remains opt-in.

Run `/qc release <site-tag>` from the desktop app on the PC or laptop. Underneath, it runs
`make preprod-deploy ref=<site-tag> pinned=1` on the VPS. This checks out
the production pins from that site tag and rejects component overrides. Record the site tag and the component tags from
the deploy output with the QC results. Rebuild and validate the new candidate if the batch changes. Run
`make preprod-down` when active testing ends. This preserves the preprod database volumes.

When QC passes, `/qc` records the receipt on the VPS with `make qc-approve v=<site-tag> report=<issue url>`
(`scripts/agent/qc_receipt.py`: the commits preprod actually ran, in `~/.local/state/engineerfamily/qc/`). Then the owner can release the same batch from the VPS with `make prod-release v=<site-tag>`. Preview it
with `make prod-release v=<site-tag> dry=1`. The unversioned release command can select newer changes.

#### Prod Deploy

Prod deploys are always a tag, and always the owner's call (AGENTS.md "Routes"; agents use `/deploy` and confirm the route first):

```bash
make prod-changes            # read-only: what would ship (v=1.4.3 for another tag)
make prod-release dry=1      # the same preview, plus the commands prod-release would run; nothing deployed or promoted
make prod-release            # the children's newest tags via a release-pins PR, or the newest tag; or: v=1.4.3 as tagged
make prod-release qc=skip    # fast/standard: the same, but ship it without a browser QC receipt (recorded: qc_receipt.py skip)
```

One engineerfamily tag is the site's version: its `components.toml` pins say which Strelitzia and Wordle it runs, and one
prod deploy (`scripts/deploy-prod.sh`) builds them all. `make prod-release` (`scripts/prod-release.sh`):

1. `scripts/agent/versions.py sync` for engineerfamily, strelitzia, wordle and xmas-gifts (tags any merge not tagged yet). Exit 3 (waiting
   for a promote) or 4 (not set up for releases) stops it, with a pointer to ROADMAP M4.
2. Picks what ships. With no `v=`: each child without `hold` whose newest tag is newer than main's pin moves to that tag,
   and the target is main; if none moves, the newest engineerfamily tag. With `v=`: that tag and its pins as tagged (no
   moves). A target older than prod's tag (the newest full release) is refused: rollbacks are `deploy-prod`. If neither
   engineerfamily nor any pin moved: "Nothing to ship."
3. The preview (`scripts/prod-changes.sh [<tag>]`): engineerfamily from prod's tag to the target with PR links, then `not
   in it:` (what `origin/main` has after a target tag); for each child, the tag its `/srv/<Repo>-prod` checkout is on → its
   new pin (`newest tag, pinned by this release`) or the tag's pin, with its commits; `held: <reason>` for a held child.
   Then one `Ship … to prod? [y/N]`.
3b. When pins move, after the `y`: a `release/pins-<UTC time>` branch from `origin/main` (in a temporary worktree, so the
   dev clone isn't touched) with `components.py set` per move, one "Release pins: strelitzia vA, wordle vB" PR (label
   `release-pins`, made by your `gh` login), `gh pr checks --watch`, `gh pr merge --merge --delete-branch`, then
   `versions.py sync engineerfamily` tags the merge once its CI is green, and it stops: QC that candidate, then ship it with `v=`. Red CI or a failed merge stops here,
   naming the PR; nothing is deployed or promoted.
4. `scripts/deploy-prod.sh <tag>` on the VPS (below, **How a prod deploy works**). A failed deploy promotes nothing and
   prints `make deploy-prod ref=<prod's tag>`.
5. Health checks, 6 tries 10 s apart: `https://engineerfamily.net/healthz` → 200; Strelitzia's
   `/strelitzia/dashboard/api/health` inside its container (the dashboard is behind the Site gate); `/strelitzia/privacy`
   → 200; `/wordle/api/health` and `/wishlists/api/health` → `"ok": true`. A failure promotes nothing and prints `make deploy-prod ref=<prod's tag>`.
6. Only then `versions.py promote engineerfamily <tag>` (unless prod already ran it), and `versions promote
   <child> <pin>` for each child whose pin moved, so no Latest release names a version that isn't on prod. A failed
   promote prints the ones still to run. It ends with `✓ <tag> on prod: strelitzia <pin>, wordle <pin>`.

**Rollback:** `make deploy-prod ref=<older tag>`. It runs the same `scripts/deploy-prod.sh`, which checks the children
out at that tag's pins too, so they roll back with it; it promotes nothing, so the Latest releases keep naming the versions you rolled
back from until the next `prod-release`.

**Hand fixes:** `make strelitzia-deploy` / `make wordle-deploy` rebuild one child outside a release. They leave prod off
its pins until the next engineerfamily deploy puts the pins back; use them only for a fix that can't wait for a release.

Merging to `main` never ships prod: until the next `prod-release`, prod keeps running its tag. Check with
`git -C /srv/engineerfamily-prod describe --tags`, and compare with `git describe --tags origin/main`.
The `prod` branch in `/srv/engineerfamily-prod` (tracking `origin/prod`) belongs to the deploy script, which recreates it on
every deploy. Don't `git pull` there: it can only bring in what the last deploy pushed to `origin/prod`.

#### Wishlists go-live

Prod already has the `/wishlists/` nginx config and the "Xmas Wishlists" header tab, but until go-live its `wishlists`
service is off (compose profile `wishlists`). The release-pins PR for the go-live batch moved the `[wishlists]` pin to
the browser-QC'd xmas-gifts tag, dropped its `hold`, and added `$site/wishlists/api/health` (`json_ok`; prod's Everyone
has Site, so it passes the gate) to `scripts/prod-release.sh`'s health checks. So **any prod release from that tag on
needs the service up**: do steps 1 and 2 first, or the health check fails after the deploy.

1. In `/srv/engineerfamily-prod/.env`: `WISHLISTS_DB_PASSWORD=` a fresh `openssl rand -hex 24`, and `wishlists` added to
   `COMPOSE_PROFILES`.
2. `make wishlists-db-init` (creates the `wishlists` role and DB with that password).
3. `make prod-release v=<tested site tag>`, and check `curl -s https://engineerfamily.net/wishlists/api/health` from
   outside.

#### Backup timer (ROADMAP E18): after the next prod release

**Still to do.** R2, `~/.config/engineerfamily/r2.env` and linger are set up (2026-12-08), and the first R2 copy is in.
The nightly timer runs `/srv/engineerfamily-prod/scripts/backup-db.sh`, which prod gets with its first release after
PR #111. After that `make prod-release`, as `dev` on the VPS:

1. Check prod has the script: `ls /srv/engineerfamily-prod/scripts/backup-db.sh`.
2. Install the timer (the `scripts/vps/README.md` steps; skip `enable-linger`, already on):
   ```bash
   mkdir -p ~/.config/systemd/user
   cp /srv/engineerfamily-prod/scripts/vps/engineerfamily-db-backup.{service,timer} ~/.config/systemd/user/
   systemctl --user daemon-reload && systemctl --user enable --now engineerfamily-db-backup.timer
   systemctl --user list-timers engineerfamily-db-backup.timer   # NEXT: 03:30 UTC
   ```
3. The next morning: `journalctl --user -u engineerfamily-db-backup -n 20` and `make db-r2 cmd=list` show the new set.
4. Delete this section, mark E18 ✅ in `agents/ROADMAP.md`, and close issue #113.

#### Site permissions setup (ROADMAP M2)

The site permissions (README.md, **Site permissions**) need their DB and `.env` values in each env. Until then the app
runs in env-only mode, and with no admin anywhere everyone keeps Site, so nothing locks up; but nobody can grant
anything. Real addresses go only in the `/srv` `.env` files, never in the repo, an issue or a PR.

1. Preprod, in `/srv/engineerfamily-preprod/.env`: `SITE_DB_PASSWORD_PREPROD=` (`openssl rand -hex 24`) and
   `SITE_ADMIN_EMAILS=` (comma-separated), then `make preprod-site-db-init` and `make preprod-deploy ref=main`.
2. Prod, **before the first prod deploy containing site-perms parts 1-3** (the nginx gate ships in part 3): in
   `/srv/engineerfamily-prod/.env` `SITE_DB_PASSWORD=`, `SITE_ADMIN_EMAILS=` and `SITE_MEMBER_EMAILS=`, then
   `make site-db-init` from the dev clone at `origin/main` (`git pull` first). It runs the clone's
   `scripts/init-site-db.sh` with prod's `.env` and compose files, so it works while prod still runs a tag from before
   the script (v1.4.0); it only creates the role and database in the running `postgres-db`. The emails seed an empty DB
   once, when the new app first starts; after that `/users/` decides. List every current Strelitzia user in
   `SITE_MEMBER_EMAILS` (members get every page, Strelitzia included): once the gate is live, anyone not listed loses
   the dashboard. Prod's Everyone row starts with Site, so the public site stays open.
3. Check from outside: signed out, `https://preprod.engineerfamily.net/` answers 401 (the "Sign in to continue" page),
   and `/privacy`, `/strelitzia/privacy`, `/healthz` and `/shared/site-header.js` answer 200.

#### How a prod deploy works

Connect to the VPS over tailnet SSH, then run the deploy from the development checkout. The GitHub workflow now
runs CI only (#104).
`make deploy-prod ref=<tag|branch>` and `make prod-release` step 4 run `scripts/deploy-prod.sh` from the dev clone:

1. Resolves `ref` as a tag, else a branch, on origin (never a bare sha).
2. Force-pushes that commit to `origin/prod`, the deployment state branch, from the dev clone.
3. `sudo /usr/local/sbin/engineerfamily-deploy deploy prod` (`scripts/vps/engineerfamily-deploy`, as root): fetch,
   `checkout -B prod origin/prod`, `reset --hard`, the children at their pins, `site-version.sh` (git as `deploy`), `up -d
   --build --remove-orphans`, then recreate nginx (its conf is a single-file bind mount).
4. Checks `/srv/engineerfamily-prod` is at that commit, then `engineerfamily-deploy status prod`. Any failure exits non-zero.

#### Database backups

Prod's `postgres-db` holds `wishlists`, `engineerfamily` (site permissions), `strelitzia` and `umami`. Each night at
03:30 UTC the `engineerfamily-db-backup` user timer (`scripts/vps/README.md`) runs `scripts/backup-db.sh` as `dev`: one
`pg_dump -Fc` per database, `roles.sql` (roles without passwords) and `SHA256SUMS` in
`~/backups/engineerfamily-db/<YYYY-MM-DD_HHMMZ>/`, newest 3 kept on the VPS for quick restores. The same run then
uploads the set to Cloudflare R2 (`scripts/r2.py`, objects `engineerfamily-db/<stamp>/…`, SHA256SUMS last) and rotates
R2's copies. R2 holds the full history: the newest set of each of the last 7 days, 5 weeks (ISO) and 3 months (this month and the two before), about 13 sets. Counts are of periods that have a set, so a
gap in backups never deletes the last good sets. The script does all deleting (no R2 lifecycle rule). A 6-day R2 bucket
lock stops a stolen VPS token from wiping the last week. R2 setup and credentials: `scripts/vps/README.md`.

- **Run one now:** `make db-backup` (from `~/src/engineerfamily`; read-only on prod).
- **Check a set restores:** `make db-restore-test db=wishlists [set=<dir>|r2|r2:<stamp>]` restores into a throwaway `postgres:16-alpine`
  (no network, no volume) and prints each table's row count beside prod's. Run it after any change to the backup
  scripts, and now and then as a drill. It never writes to prod.
- **Last night's run:** `journalctl --user -u engineerfamily-db-backup -n 20`; `ls ~/backups/engineerfamily-db`.
- **Off-site copies:** `make db-r2` (credentials work, newest copy); `make db-r2 cmd=list` (each set and the rule that
  keeps it: daily, weekly, monthly); `make db-r2 cmd=prune` / `cmd="prune --dry-run"` to rotate by hand. `set=r2`
  restores R2's newest copy, so a drill from R2 proves the off-site copy too.

**Restoring prod (owner only).** One database at a time; the others keep running. Services: `wishlists` → `wishlists`
(profile `wishlists`), `engineerfamily` → `app`, `strelitzia` → `strelitzia`, `umami` → `umami` (profile `umami`).

1. Pick the set. The last 3 nights are under `~/backups/engineerfamily-db/`. For an older one (or a new VPS), fetch it
   from R2: `python3 scripts/r2.py get-set <stamp|latest> ~/backups/restore` (checks SHA256SUMS; `make db-r2 cmd=list`
   lists the stamps). A new VPS needs `~/.config/engineerfamily/r2.env` first (`scripts/vps/README.md`). Run
   `make db-restore-test db=<db> set=<dir>` on it.
2. Stop that service: `docker compose -p engineerfamily --project-directory /srv/engineerfamily-prod -f
   /srv/engineerfamily-prod/docker-compose.base.yml -f /srv/engineerfamily-prod/docker-compose.prod.yml
   --profile wishlists stop wishlists` (the `$(PROD)` command in the Makefile).
3. Keep the damaged database instead of dropping it, then restore a fresh one with its original owner:
   ```bash
   c=$(docker ps -q --filter label=com.docker.compose.project=engineerfamily --filter label=com.docker.compose.service=postgres-db)
   docker exec "$c" psql -U umami -d postgres -c 'ALTER DATABASE wishlists RENAME TO wishlists_damaged_20261208'
   docker exec -i "$c" pg_restore -U umami -d postgres -C --exit-on-error < <set dir>/wishlists.dump
   ```
4. Start the service again (`… up -d wishlists`, same compose flags) and check it from outside, e.g.
   `curl -s https://engineerfamily.net/wishlists/api/health`.
5. When it is right, drop the renamed copy (`DROP DATABASE wishlists_damaged_…`).

Lost the whole volume? Recreate `postgres-db` with `make up` (the `umami` superuser comes from `.env`), load
`roles.sql` (`docker exec -i "$c" psql -U umami -d postgres < roles.sql`; the error for `umami` is expected), restore each dump as
in step 3, then reset each app role's password from `.env` (`ALTER ROLE wishlists PASSWORD '…'`; `roles.sql` has none).

---

### Review runner (`ef-review`)

PR review (`.github/workflows/review.yml`) runs on a self-hosted GitHub Actions runner on the VPS, as the user
`ghrunner`, with the owner's Claude and ChatGPT subscriptions: no API keys and no repo secret. GitHub triggers it;
`scripts/agent/review.py` (always from engineerfamily `main`) runs Claude Code (`claude -p --model claude-opus-5-5`,
read-only tools) and Codex (`codex exec --sandbox read-only`, its default model) on the PR checkout, without a GitHub
token, and is the only thing that posts: one review per agent and the labels `claude-ok|claude-changes`,
`codex-ok|codex-changes` and the overall `review-ok|review-changes`. Request labels: `review` (both),
`review-claude`, `review-codex`. A new or ready PR uses its body's `Reviewers: claude|codex|both` line (default both).

`ghrunner` is not in `docker`, `srv` or `sudo`, is denied `/srv` and the other home directories by ACL, has no SSH
keys and no deploy keys, and gets only the job's `GITHUB_TOKEN` (pull-requests and issues write). Fork PRs never reach
it: the job's `if` skips them before dispatch, and outside contributors' workflows need approval. A PR can still run
code there (`gate.py` from its checkout), so keep the runner on same-repo PRs only.

Setup, once, by the owner (`scripts/review-runner-setup.sh --help`; agents never run these):
1. `sudo scripts/review-runner-setup.sh user`: creates `ghrunner` and its isolation.
2. `sudo scripts/review-runner-setup.sh clis`: installs `claude` and `codex` in `~ghrunner/.local/bin`.
3. `sudo -iu ghrunner codex login --device-auth`: sign Codex in with ChatGPT.
4. `sudo -iu ghrunner claude setup-token`, then `sudo scripts/review-runner-setup.sh save-claude-token` and paste the
   token (saved to `~ghrunner/.config/ef-review/env`, mode 600; the driver refuses a looser file).
5. On the PC (the VPS's `gh` isn't a repo admin): `bash scripts/review-runner-setup.sh repo-settings
   SiddharthEngineer/engineerfamily`: outside contributors' workflows need approval, default `GITHUB_TOKEN` read-only.
6. On the PC, one repo per call: `gh api -X POST repos/SiddharthEngineer/engineerfamily/actions/runners/registration-token
   --jq .token | ssh vps 'sudo bash ~/src/engineerfamily/scripts/review-runner-setup.sh install SiddharthEngineer/engineerfamily'`.
   One runner per repo (a personal account can't share one), labels `self-hosted,ef-review`, a systemd service each;
   the token goes over stdin, never on screen. Repeat for a child repo when it gets a review workflow.
7. `sudo scripts/review-runner-setup.sh check`: every line PASS.
8. Delete the old `CLAUDE_CODE_OAUTH_TOKEN` repo secret: `gh secret delete CLAUDE_CODE_OAUTH_TOKEN --repo SiddharthEngineer/engineerfamily`.

When a review fails, the job's error line says why (`Claude review did not run: ...`). Not signed in or expired: redo
step 3 or 4. Usage limit: wait, then re-add the request label. Dry run on any machine signed in to both:
`python3 scripts/agent/review.py --repo <owner/repo> --pr <n> --dry-run` from a checkout of the PR (prints, posts nothing).

### VPS Layout

| Path | Role |
|---|---|
| `~dev/src/{engineerfamily,Strelitzia,…}` | Development clones. All editing and commits happen here. |
| `/srv/engineerfamily-prod` | Prod checkout (branch `prod`, compose project `engineerfamily`). |
| `/srv/engineerfamily-preprod` | Preprod checkout (branch `preprod`, compose project `engineerfamily-preprod`, port 8080). |
| `/srv/Strelitzia-prod` | Prod dashboard build context, detached at its pinned tag (every prod deploy, `make strelitzia-deploy`). |
| `/srv/Strelitzia-preprod` | Preprod dashboard build context, at the site tag's pin for browser QC or the ref resolved by a floating preprod deploy. |
| `/srv/Wordle-prod` | Prod Wordle solver build context, detached at its pinned tag (every prod deploy, `make wordle-deploy [ref=<sha>]`). |
| `/srv/Wordle-preprod` | Preprod Wordle solver build context, at its newest tag after `preprod-deploy` (`make preprod-wordle-deploy [ref=<tag|branch>]`). |

`/srv` checkouts are `deploy:srv`, setgid and group-writable, and are never edited by hand. Compose project names are
pinned with `-p` (Makefile, deploy script) and `COMPOSE_PROJECT_NAME` in each checkout's `.env`, so a directory rename
never changes container or volume names.

Every prod and preprod `make` target acts on these `/srv` checkouts, so it can be run from the dev clone.
`make up` in `~/src/engineerfamily` restarts what is deployed in `/srv/engineerfamily-prod`, not your local edits.
Edits reach preprod with `make preprod-deploy` and prod with `make prod-release`, or for
Strelitzia with `make strelitzia-deploy`, and for the Wordle solver with `make wordle-deploy [ref=<sha>]`
(preprod: `make preprod-wordle-deploy [ref=<tag|branch>]`). `prod-release`, `deploy-prod` and `preprod-deploy` build `wordle` too, so
`/srv/Wordle-prod` and `/srv/Wordle-preprod` must exist first. Use `make local-up` to run the dev tree.

### Production approval

**`fast` / `standard` (no browser QC):** `make prod-release qc=skip` moves the pins, tags and ships in one run, or `make prod-release v=<tag> qc=skip` ships a tag as is. The skip is recorded in `~/.local/state/engineerfamily/qc/skipped-<tag>.json`; `make prod-changes` notes it while that tag is on prod, and `make qc-verify v=<tag>` names it.

**`careful`:** run `make prod-release` without a version to prepare a candidate with updated child pins when needed. Once base CI is green and the site tag exists, run `/qc release <tag>` to stage and test that tag with its pins. After it records approval (`make qc-approve`), run `make prod-release v=<approved-tag>`. The VPS checks the stored approval against the site tag and all pinned child commits before deploying. Prepare a new candidate and repeat QC if the pins move.
