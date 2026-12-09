---
name: ship
description: Land finished Engineer Family work that has no running /implement, either a direct push to main or a PR (optionally queued for browser QC), or merge a PR that is ready. Use when the owner says ship, land, open a PR for this, or merge PR #n.
argument-hint: [agents/plans/<slug>.md | PR number]
---

# Ship $ARGUMENTS

**A PR number:** check that it can merge: `gh pr checks <n>` is green, it has the `review-ok` label (not `review-changes`),
and if it's labelled `qc-requested` it also has `qc-passed`. Show the owner what's missing, or merge with
`gh pr merge <n> --merge --delete-branch` once the owner says so (or the plan says `Merge: auto`).

**Work on a branch:**
1. Read the plan if there is one, and AGENTS.md "Landing changes". If the plan has no `**Landing:**` line, or there
   is no plan, ask: `direct`, `pr` or `pr+qc`, and `Merge: auto | hold`.
2. `scripts/validate.sh`, and review the final diff against `origin/main`. Run the gate when there's a plan (`make gate
   plan=<plan>`).
3. Land as `/implement` §3 describes. Report the commit or PR link and the next step.
