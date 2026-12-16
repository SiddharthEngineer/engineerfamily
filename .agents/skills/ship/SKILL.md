---
name: ship
description: Land finished Engineer Family work that has no running /implement, either a direct push to main or a PR (optionally queued for browser QC), or merge a PR that is ready. Use when the owner says ship, land, open a PR for this, or merge PR #n.
---

# Ship $ARGUMENTS

**A PR number:** check that it can merge: `gh pr checks <n>` is green, it has the `review-ok` label (not `review-changes`),
and if it's labelled `qc-requested` it also has `qc-passed`. Show the owner what's missing, or merge with
`gh pr merge <n> --merge --delete-branch` once the owner says so (or the plan says `Merge: auto`).

**Work on a branch:**
1. Read the plan if there is one, and AGENTS.md "Routes" and "Landing changes". If the plan has no `**Route:**` line,
   or there is no plan, confirm the route first (`fast`, `standard` or `careful`, plus `Merge: auto | hold`), in one
   line with what you will and won't do. Landing never deploys unless the owner asked for that too (`/deploy`).
2. `scripts/validate.sh`, and review the final diff against `origin/main`. Run the gate when there's a plan (`make gate
   plan=<plan>`).
3. Land as `/implement` §3 describes, with the `Reviewers: claude|codex|both` line in the PR body (from the plan;
   with no plan, the agent that isn't you, or `both` on `careful`). Report the commit or PR link and the next step.
