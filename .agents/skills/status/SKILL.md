---
name: status
description: Show where Engineer Family work stands, in one phone-sized screen. Covers open PRs in the site and child repos with CI, review and QC state, the QC queue, what preprod is running, and the release position, then suggests what to start next. Use when the owner asks status, what's open, what's next, or what's on preprod.
---

# Status

1. Run `bash scripts/agent/status.sh` from the repo root (`--no-vps` if the VPS is unreachable). It's read-only.
2. Show its output as-is in a code block. It's already laid out for a phone.
3. Under it, at most four lines of **Next**, in this order, only where they apply:
   - PRs with `review-changes` or red CI: "fix #n" (`/implement` on its plan, or by hand).
   - `qc-failed`: "fix #n, then re-add `qc-requested`".
   - A non-empty QC queue: "`/qc` (N PRs)", noting it runs from the PC or laptop desktop app.
   - PRs that are ✓, `review-ok` and (if they asked for QC) `passed`, but not merged: "merge #n" (`/ship <n>`).
   - Preprod up with no `on-preprod` PR and no QC running: "`/preprod down`".
   - Commits on main since the newest tag that touch the site: "release candidate: `make prod-release` on the VPS".
4. Start nothing yourself. `/status` only reports.
