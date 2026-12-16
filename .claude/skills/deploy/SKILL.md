---
name: deploy
description: Put code that already exists (main, a tag, a branch) on Engineer Family prod or preprod, by a route the owner confirms first (fast, standard or careful). Writes no code. Use when the owner says deploy, ship to prod, push that release to production, put the latest on prod, roll back, or deploy X to preprod.
---

# Deploy: $ARGUMENTS

Deploying moves code that already exists. It never writes, fixes, merges or re-tags code. If what the owner wants
can't ship as it is, stop and say why (AGENTS.md "Routes").

## 1. Find out exactly what would ship (read-only)
- Prod: `ssh -o BatchMode=yes -o ConnectTimeout=8 vps 'git -C ~/src/engineerfamily pull --ff-only -q && make -C ~/src/engineerfamily prod-release dry=1 [v=<tag>] [qc=skip]'`.
  The `dry=1` preview lists what's on prod now, what moves (engineerfamily and each child pin), and the commands it
  would run. `make prod-changes` alone shows the same commit lists.
- Preprod: `/preprod` status, and the ref the owner named.
- Rollback: the tag prod runs now and the one to go back to (`git -C /srv/engineerfamily-prod describe --tags`).

## 2. Confirm the route (one message, then wait)
State it like this, filled in from step 1:

```
Route: fast (deploy only)
Will: make prod-release qc=skip. Moves wishlists v0.3.9 → v0.3.11 (release-pins PR, tagged v1.11.0), ships it.
Won't: write code, run browser QC, touch preprod.
Go?
```

| Owner wants | Route | Command (on the VPS) |
|---|---|---|
| latest code on prod, now | `fast` | `make prod-release qc=skip` |
| one tag on prod, no QC | `fast` / `standard` | `make prod-release v=<tag> qc=skip` |
| the QCed release | `careful` | `make prod-release v=<tag>` (needs the receipt; else `/qc release <tag>` first) |
| roll back | any | `make deploy-prod ref=<older tag>` |
| a branch/tag on preprod | any | `/preprod` with that ref |

If the owner's message already named the route and the target, post the block and go without waiting. Otherwise wait for
a yes. Without a route, propose the default from AGENTS.md "Routes".

## 3. Run it
One blocking call (AGENTS.md "Long-running commands"), answering the single y/N:

```sh
ssh -o BatchMode=yes -o ConnectTimeout=8 vps 'cd ~/src/engineerfamily && printf "y\n" | make prod-release qc=skip > /tmp/prod-release.log 2>&1; s=$?; tail -n 40 /tmp/prod-release.log; exit $s'
```

Use the timeout your tool allows; a release with a pins PR takes 5–15 minutes. Don't check on it while it runs.

## 4. When it stops
- **It worked**: it ends `✓ <tag> on prod: …`. Check from outside:
  `curl -s -o /dev/null -w "%{http_code}" https://engineerfamily.net/` (and the app paths you shipped). Report the tag,
  each pin, and "shipped without browser QC" when that applies.
- **It refused or failed** (no QC receipt, red CI, a failed health check, "Nothing to ship"): stop. Report the tail and
  offer options, such as "ship with `qc=skip`", "QC it first (`/qc release <tag>`)", "roll back to <tag>", or "fix it in
  a new session (`/plan`)". Don't take any of them until the owner picks one.
- A health-check failure promotes nothing and prints the rollback command. Show it; run it only if the owner says so.

## Never
Write, fix, push or merge code, or run `/qc`, inside `/deploy`. Never run `strelitzia-deploy`, `wordle-deploy` or
`-p engineerfamily` commands unless the owner names that command. Never deploy a bare sha.
