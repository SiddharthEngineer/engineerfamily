---
name: plan
description: Plan an Engineer Family feature or fix with the owner and write agents/plans/<slug>.md, including how it lands (direct to main, PR, or PR plus browser QC). Use when the owner asks to plan, spec or scope a change, or passes an issue number to plan.
argument-hint: <feature description | GitHub issue # | path to an RCA note>
---

# Plan: $ARGUMENTS

Planning is always done **with the owner**. The output is one plan file that a fresh session, on any machine (VPS, PC
or laptop), can implement with `/implement` without this conversation.

## 1. Ask how it lands, first
Before reading code, ask (AskUserQuestion, recommended option first):
- **Landing:**
  - `direct`: validated commits fast-forward onto `main`. For docs, plans, tests and small, reversible changes inside the
    limits in AGENTS.md "Landing changes". It's the fastest route, but nothing is on preprod until someone deploys it.
  - `pr`: a PR. The reviewer Action reviews it, and it merges after review and green CI.
  - `pr+qc`: a PR labelled `qc-requested`, so the next `/qc` run deploys it to preprod and tests it in the browser
    before it merges. The default for anything a user can see.
- **Merge:** for a PR, does the implementer merge once review, CI (and QC) are green (`auto`), or wait for the owner
  (`hold`)? Default `hold` for `review` risk, `auto` for `low`.
- **Preview now?** Should `/implement` put the branch on preprod as soon as it's pushed (`/preprod`), so the owner can
  look before QC? Default no.

Record the answers in the plan header (§4). `/implement` follows them without asking again.

## 2. Understand (ask, don't assume)
- If `$ARGUMENTS` is an issue number, read it: `gh issue view <n> --repo SiddharthEngineer/engineerfamily`.
- Search the code for the patterns you'll mirror and read only the files you need. For a wide search, use an Explore
  subagent and ask it for `file:line` answers, so the main context stays small. Don't read `agents/plans/done/` unless
  the owner points you at one.
- Ask until the goal, scope, edge cases and "done" are unambiguous. Give each question a recommended option.
- Child-app work (Strelitzia, Wordle, xmas-gifts) is planned in that repo. Plan here only the engineerfamily side
  (routing, compose, pins).

## 3. Risk and size
- `low`: docs, tests, small refactors, lint fixes, prompt tweaks. `review`: everything else, and whenever you're unsure.
- After writing the plan, run the gate: `make gate plan=agents/plans/<slug>.md plan_only=1` (no `make` on Windows:
  `uv run python scripts/agent/gate.py agents/plans/<slug>.md --plan`). It lists high-risk paths (`agents/gate.toml`)
  and size overruns. If a `low` plan comes back `review`, tell the owner which files caused it, then raise the risk or
  narrow the files. A non-empty `"split"` means split the plan.
- Budget per plan: **≤4 tasks, ≤12 files, ≤10 KB**. For anything bigger, propose a split along seams that each merge
  on their own (compose/config → nginx → app/static → docs), named `<slug>-1-<part>`, `<slug>-2-<part>`, each later part
  with `**Depends on:**`.
- Mark a task `Runs: interactive` if it needs the owner, prod, the `/srv` checkouts, secrets, or the real `.env` files.

## 4. Write `agents/plans/<slug>.md` (kebab-case)

```markdown
# Plan: <Title>
**Status:** ❌ Not started | 🔄 In progress | ✅ Complete (YYYY-MM-DD)
**Risk:** low | review (one-line reason)
**Landing:** direct | pr | pr+qc
**Merge:** auto | hold (PRs only)
**Preview:** no | yes (deploy the branch to preprod when pushed)
**Issue:** #n (optional)
**Depends on:** <slug> (optional)

## Goal
One paragraph: the user-facing outcome.

## Context
- `path/file.py:120-160`: pattern to mirror / code to change (why)
- Gotchas: library quirks, data shapes, things that look wrong but are intentional.

## Tasks
### Task N: <Title>
**Runs:** unattended | interactive (why)
**Files:** path (new|modify)
**What:** the specific approach, with signatures for any new functions
**Validate:** `exact command` → expected result (a failing-first test for bug fixes)
**Status:** ❌ | ✅ (YYYY-MM-DD, commit) | ⏸ (reason)

## Validation
- `scripts/validate.sh` passes.
- Feature-specific commands with expected output.

## Browser QC (preprod)
Numbered steps for `/qc`: URL, which account (dev test admin, non-admin, owner), what to do, what to see.
"None" for changes with nothing to see.

## Decisions
Numbered, one sentence each: the choice and why.
```

Success means a command printed something checkable, never "looks good". Each task is one committed, testable unit.
Never put personal data (resume text, contact details, DB rows) in a plan.

## 5. Register and hand off
1. Add a row to the **Active** table in `agents/ROADMAP.md` (ID, initiative, plan link, risk, landing, status ⏳).
2. Commit the plan and ROADMAP row and push them to `main` (a docs-only direct landing), so any machine can pick
   the plan up.
3. Ask: implement now in this session (`/implement agents/plans/<slug>.md`), or later from any machine? For split plans,
   say which part goes first.
