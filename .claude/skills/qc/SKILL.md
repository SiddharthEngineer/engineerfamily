---
name: qc
description: Browser QC for Engineer Family. Deploys the open PRs labelled qc-requested (or named PRs, or a release tag) to preprod, tests them in the desktop app's built-in browser with the signed-in test accounts, comments a verdict on each PR, then takes preprod down. Use when the owner says run QC, test the QC queue, QC PR #n, or QC release vX.Y.Z.
---

# Browser QC: $ARGUMENTS

Run this in the **Claude or Codex desktop app on the PC or laptop**. Use the local shell with `ssh vps` for preprod
commands and the app's built-in browser for QC. If origin access is denied, mark QC blocked and tear down the session.
If the browser needs a QC Google account, hand off sign-in to the owner inside the app's browser.

You own preprod for the whole run: deploy, test, report, take it down. Ask nothing the owner already decided. Ask
before replacing a preprod someone else is using (`/preprod` covers that).

QC only reports. Never fix code, push, re-tag or re-pin what you test, even a one-line fix: a failure goes in the
report and to the owner, who picks the next route (AGENTS.md "Routes"). QC never deploys prod.

## 1. Pick the batch
- **No arguments:** every open PR labelled `qc-requested`, in engineerfamily and in the child repos named in
  `components.toml` (`gh pr list --repo <repo> --label qc-requested --json number,title,headRefName,url`). Drop drafts
  and PRs whose CI is red (`gh pr checks <n>`), and say which you dropped and why. Nothing left: say so and stop.
- **PR numbers:** those PRs (`<repo>#<n>` for child repos).
- **`release vX.Y.Z`:** a release batch. See §5.
- Read each PR's body for its **Browser QC** steps (copied from its plan), plus its plan file and any browser checks
  the reviewer deferred. A PR with no steps gets a short smoke check of the pages its diff touches.

## 2. Deploy
Follow `/preprod` "Deploy" with the whole batch at once: one integration branch per repo if there's more than one PR,
merging oldest first. A PR that conflicts drops out: comment on it ("conflicts with #m on main/in this batch; rebase")
and continue with the rest. Every check in `/preprod` step 4 has to pass before you open the browser.

## 3. Test
Group the steps by account and by shared setup so each flow is done once. Record each step as
passed / failed / blocked / left_for_you, with a reproducible observation and the PR it belongs to.

**Before the first step**
- Check who you are: each app has a "me" endpoint (Wishlists: `GET /wishlists/api/me`). Record the role, never the
  address.
- Check that writes work: a same-origin `POST` from the page console to a path that doesn't exist should return the
  app's own 404. A 403 means every write will fail. That's one finding, not one per step.
- Wishlists demo data: `make preprod-wishlists-seed member=<the dev test account's address>` on the VPS, when a step
  needs it. Never write the address into a report.

**In the browser**
- Read pages as text (accessibility tree) first. Screenshot only for layout, colour or images.
- Accounts: two admins (the dev test account, the owner's own) and one non-admin. Use the dev test account by default,
  the non-admin for permission boundaries and invite joins, and the owner's own only when a step names it. To switch,
  sign out of the site and pick another already-signed-in account in Google's chooser. Never sign an account out of
  Google itself. In reports, name accounts by role.
- Type only synthetic data: the dev test account's own address where a step says "your email", `example.com`
  addresses for anyone else, and names starting `QC` (`QC Kid`, `QC Gift B`).
- Layout at 390 px and 1280 px: the header stays on one row with no overlap, the active tab is marked, and
  `document.documentElement.scrollWidth` equals the width. Reset the viewport afterwards.
- Many shops block link previews. Use a page with Open Graph tags (`https://github.com/`) to prove previews fill the
  form, and treat a shop's empty preview as allowed.
- Drag-to-reorder: focus the handle, then Space, an arrow key, Space. Reload to prove the order was saved.
- "Couldn't copy" in the pane is a clipboard limitation, not a failure: mark Copy buttons `left_for_you`.
- Steps that need a phone, email, money or a second person are `left_for_you`. Say exactly what the owner does.
- Never infer a browser pass from HTTP checks or code review.

## 4. Report, label, tear down
Before reporting, check preprod still runs the commits you deployed (`/preprod` status). If it changed, the results
are void: say so.

Post **one comment per PR** with only that PR's steps:

```markdown
## Browser QC: <verdict>
**Deployed:** engineerfamily <sha7>[, Strelitzia <sha7> …] via `<ref>` with PRs <repo>#<n>, …
**Signed in as:** dev test account (admin) [, non-admin]

| Step | Result | Observation |
|---|---|---|

**Findings:** what, where, severity (blocks merge | cosmetic), suspected file.
**Left for you:** exact actions.
**Test data left on preprod:** what you created.
```

Then, per PR: `approve` → remove `qc-requested`, add `qc-passed`. `changes` (a step failed because of this PR) →
remove `qc-requested`, add `qc-failed`, and say what the implementer must fix. `blocked` (preprod, an account or a
fixture was unavailable) → leave `qc-requested` and say why. When the fix is pushed, the implementer re-adds
`qc-requested`.

Finally run `/preprod down`, unless the owner said to leave it up. Summarise for the owner: one line per PR with its
verdict and link.

## 5. Release batches (before prod)
`make prod-release` deploys only a site tag whose exact pinned batch passed browser QC.
1. `ssh -o BatchMode=yes -o ConnectTimeout=8 vps 'make -C ~/src/engineerfamily prod-changes v=<tag>'` previews the batch.
   Read the PRs the preview lists and their QC comments
   (steps that already passed on a PR need only a smoke check here, unless the pins changed underneath them).
2. Deploy over SSH using `/preprod` and `make preprod-deploy ref=<tag> pinned=1`. Record all four deployed commits.
3. Test as in §3. Recheck the deployed commits before reporting. Report on an issue titled `Release QC vX.Y.Z`
   with the label `release-qc`. Use the same table and add a **Batch** line listing every repo's commit.
4. **Approve** only if every step passed or is `left_for_you`. Before taking preprod down, run `make qc-approve
   v=<tag> report=<issue url>` and then `make qc-verify v=<tag>` over SSH (the approval is a `qc/release` commit
   status on the tag's commit). Close the issue after verification succeeds.
5. Use `/preprod down` over SSH after a pass, failure or blocker. For an approved batch, tell the owner to ship with
   `make prod-release v=<tag>`.
