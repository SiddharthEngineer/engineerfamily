---
name: implement
description: Implement an Engineer Family plan task by task, validating after each, then land it the way the plan's Landing line says (direct push, PR, or PR queued for browser QC). Use when the owner says implement, build or do a plan in agents/plans/.
---

# Implement $ARGUMENTS

Runs in a session the owner can watch, on any machine with a clone (VPS, PC or laptop). Nothing runs on a timer.

## 0. Orient (keep context small)
- `git fetch -q origin && git status && git log --oneline -5`. Work on a branch `agent/<slug>` from `origin/main`
  (a worktree is fine). If commits for some tasks already exist, continue from the first task that isn't done.
- Read the plan in full, then only the files its **Context** and **Files** name.
  - Locate with `grep -n`, then read a line range. Read a whole file only when it's under ~150 lines or you're
    rewriting most of it. Trim output (`| tail -n 40`, `git diff --stat` before `git diff`).
  - For broad questions ("where is X used"), use an Explore subagent and ask for `file:line` answers.
- No `**Route:**` line (an older plan)? Ask the owner the questions in `/plan` §1 once, and write the answers into the
  plan header. An older `**Preview:** yes` means `**Deploy:** preprod`.
- Before the first push, restate the route in one line (AGENTS.md "Routes"): what you'll land, how, and what you'll
  deploy. The plan header is the owner's confirmation, so don't wait for another yes unless something differs.
- Do exactly the route. Anything it doesn't cover (a bug outside the plan, a gate, a failing check you can't fix inside
  the plan's **Files**): stop and ask.

## 1. Each task, in order
1. Implement exactly what the task says, mirroring the patterns it cites. If the plan is wrong or ambiguous, ask.
2. Run the task's **Validate** command, then `scripts/validate.sh`. Fix until both pass and show the real output.
   Never weaken a test, add a skip or delete an assert to get to green.
3. Commit (`<type>(<slug>): Task N <title>`) and set the task's **Status** to ✅ with the date in the same commit.
- `Runs: interactive` tasks: do them with the owner if they're here, otherwise list them under "Left for you".

## 2. Check before landing
1. `scripts/validate.sh` plus every command in the plan's **Validation** section. All must pass.
2. Fresh-eyes check: spawn a subagent (`general-purpose`) that hasn't seen this conversation. Give it the plan path and
   `git diff origin/main...HEAD`, and ask for a ≤10-line verdict on scope (anything outside **Files**?), acceptance
   (does each task's Validate really prove it?) and correctness bugs. Fix what's real, then re-validate.
3. Gate: `make gate plan=agents/plans/<slug>.md` (Windows: `uv run python scripts/agent/gate.py <plan> --base origin/main`).
   A `low` plan that comes back `review` can't land `direct`: switch to `pr` and tell the owner why.
4. Set the plan's **Status** and the ROADMAP row. Commit.

## 3. Land it (per the plan header)
- **`direct`:** rebase on `origin/main`, re-run `scripts/validate.sh`, then `git push origin HEAD:main` (a fast-forward;
  never force). If `main` moved, rebase and validate again.
- **`pr` / `pr+qc`:** `git push -u origin HEAD`, then
  `gh pr create --repo SiddharthEngineer/engineerfamily --base main` with: summary, plan link, validation output, the
  plan's **Browser QC** steps verbatim, a `Landing: <pr|pr+qc>, Merge: <auto|hold>` line, and a line of its own
  `Reviewers: <claude|codex|both>` from the plan header (no header line: the agent that isn't you, or `both` on
  `careful`). For `pr+qc`, add the label `qc-requested`. The `ef-review` runner reviews the PR when it opens.
- **`Deploy: preprod`:** after pushing, run `/preprod` with this branch and give the owner the URL.
- **`Merge: auto`:** wait for `gh pr checks <n> --watch --interval 60` (one blocking call, AGENTS.md "Long-running
  commands"), then check once for the `review-ok` label and, for `pr+qc`, the `qc-passed` label. A label that isn't
  there yet means stop and tell the owner; don't loop on it. On `review-changes`, fix the findings on the branch and re-run the reviewer that asked for changes
  (label `review-claude` or `review-codex`; `review` for both). A failed Review job means a reviewer didn't run
  (its error line says why): tell the owner, never merge without `review-ok`.
  Merge with `gh pr merge <n> --merge --delete-branch` only when all are green. **`Merge: hold`:** stop and tell the owner
  the PR is ready.
- **`Deploy: prod`:** once it's on `main` (and merged, for a PR), follow `/deploy` with the plan's route: for `fast` or
  `standard`, `make prod-release qc=skip` (it tags the merge first if needed); for `careful`, stop after merge and say
  the next step is `/qc release <tag>`.
- Otherwise a merge deploys nothing. Preprod changes only through `/preprod`, `/qc` or `/deploy`, and prod only when
  the plan or the owner's message says so.

## 4. Report
The PR link (or the pushed commit), what was validated, what's left for the owner, and what to run next: `/qc` for
`pr+qc`, or nothing.
