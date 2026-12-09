---
name: preprod
description: Put one or more Engineer Family branches or PRs (including child-app PRs) on the shared preprod, check what preprod is running, or take it down. Use when the owner says deploy to preprod, put PR #n on preprod, what's on preprod, or preprod down. Never touches prod.
argument-hint: <PR#|branch|vX.Y.Z> [more PRs…] | status | down
---

# Preprod: $ARGUMENTS

Preprod is one shared stack on the VPS (`https://preprod.engineerfamily.net/`, behind Google sign-in). Only this skill
and `/qc` deploy it, and only when someone starts them. It runs one thing at a time, so a deploy replaces whatever was
there.

## Running commands on the VPS
Every `make` target acts on the `/srv` checkouts on the VPS. From the PC or laptop, wrap each command in `ssh vps '…'`;
on the VPS, run it directly. Always use the dev clone, after a pull, so the Makefile is current:
`ssh vps 'cd ~/src/engineerfamily && git pull -q --ff-only && make <target> …'`

## status
1. `ssh vps 'cd ~/src/engineerfamily && make preprod-ps && git -C /srv/engineerfamily-preprod log -1 --format="%h %D %s" && cat /srv/engineerfamily-preprod/services/shared/version.json 2>/dev/null'`
2. `gh pr list --repo SiddharthEngineer/engineerfamily --label on-preprod` (and the same for the child repos in
   `components.toml`). Report what runs, which PRs it carries, and since when.

## Deploy
1. **Check who's there.** Run `status`. If preprod is up with PRs you didn't deploy in this session, tell the owner
   what's there and ask before replacing it (unless they already said to).
2. **Pick the ref.**
   - A tag: `ref=vX.Y.Z` (add `pinned=1` for a release batch with its production child pins).
   - One branch or PR: `ref=origin/<head branch>` (`gh pr view <n> --json headRefName`).
   - **Several PRs:** build an integration branch in a scratch worktree:
     `git worktree add <tmp> -b qc/<YYYYMMDD-HHMM> origin/main`, then `git merge --no-ff --no-edit origin/<head>` for each
     PR, oldest first. If one conflicts, `git merge --abort`, leave it out and report it (it needs a rebase, which is the
     implementer's job). Push the branch with `git push -u origin qc/<stamp>`.
   - **Child-app PRs** (Strelitzia, Wordle, xmas-gifts): same rule in that repo's clone. One PR: its branch; several:
     a `qc/<stamp>` branch there. Pass it as `strelitzia=<branch>`, `wordle=<branch>` or `wishlists=<branch>`. Children
     you don't name float on their newest tag.
3. **Deploy:** `make preprod-deploy ref=<ref> [strelitzia=…] [wordle=…] [wishlists=…]` on the VPS. It builds and starts
   the stack and returns when the containers are up (a few minutes on a full build). Stream it; don't background it.
4. **Verify it's really what you asked for.** These checks have to pass before anyone tests:
   - `git -C /srv/engineerfamily-preprod rev-parse HEAD` (and each child's `/srv/<Repo>-preprod`) equals the commit you
     pushed.
   - Through Cloudflare (signed out): `https://preprod.engineerfamily.net/healthz`, `/privacy` and
     `/strelitzia/privacy` return 200 (`curl -s -o /dev/null -w "%{http_code}"`).
   - On the VPS, through nginx's health server: `curl -s 127.0.0.1:8080/strelitzia/dashboard/api/health` and
     `/wordle/api/health` return `ok` JSON.
   If a check fails, read `make preprod-logs` (tail 100) and report. Don't hand a broken preprod to QC.
5. **Mark it:** add the `on-preprod` label to every PR you deployed, and remove it from PRs that are no longer there.
   Tell the owner the URL, the commits and the PRs.

## down
`make preprod-down` on the VPS, remove `on-preprod` from every PR that has it, and delete any `qc/*` branches you pushed
(`git push origin --delete qc/<stamp>`, in each repo). Preprod's databases are volumes and stay. Never drop them.

## Never
Touch prod (`-p engineerfamily`, `prod-release`, `deploy-prod`), edit inside `/srv`, deploy a bare sha, or drop volumes.
