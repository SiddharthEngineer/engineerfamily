---
description: Ship finished work in an interactive session, through the risk gate (merge, or PR plus preprod)
argument-hint: [agents/plans/<slug>.md]
---

Read the plan and AGENTS.md. Run scripts/validate.sh and review the final diff against the current origin/main. Run the repo risk gate when a plan exists.

For eligible direct changes, push the validated commit by fast-forward. If the base advances, reapply and validate again. Otherwise open a PR with the plan, validation, and browser test steps. Merge the approved head after independent review and green CI. Run browser acceptance checks against the tagged release batch.
