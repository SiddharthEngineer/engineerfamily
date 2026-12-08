# Plan: Header version link gets an accessible name (portable-runner pilot)
**Status:** 📝 2026-12-07: approved by the owner as the agent-runner portable-runner pilot
**Risk:** low (one attribute in the shared header; no layout, routing or data change)
**Queue:** yes

## Goal
The account menu's version link (`Version v1.7.x`) is announced as "Deployed version v1.7.x" by assistive tech, so its
purpose is clear without the hover title. This is also the harmless end-to-end pilot for agent-runner's desktop
dispatch: intake, VPS build, independent review, CI, merge, tag, preprod staging and browser QC.

## Context
- `services/shared/site-header.js` `showVersion(version)` builds the link: `className = 'item version'`,
  `title = 'Deployed version'`, `textContent = \`Version ${version.label}\``.
- Signed out there is no menu and no version; nothing changes there.
- No other file changes. Don't touch nginx, compose, `components.toml` or the Wishlists hold.

## Tasks
### Task 1: aria-label on the version link
**Runs:** unattended
**Files:** services/shared/site-header.js (modify)
**What:** in `showVersion`, set `link.setAttribute('aria-label', \`Deployed version ${version.label}\`)` next to the
existing `title`. Keep the visible text, title, class, href and placement as they are.
**Validate:** `node --check services/shared/site-header.js && scripts/validate.sh` → PASS lines

## Validation
- `scripts/validate.sh` passes.
- Code review: the diff is the one attribute.

## Human test steps (preprod)
1. Signed in as the dev test account (regular site user), open `https://preprod.engineerfamily.net/` and open the
   account menu. Read the accessibility tree: the version item is a link named "Deployed version <tag>", where <tag> is
   the staged tag; its visible text is still "Version <tag>" and it links to that tag's release.
2. Switch to the owner's account (admin) and repeat step 1: same name and text.
3. At 390 px and at 1280 px the header stays on one row and the menu layout is unchanged.
4. Signed out: no account menu and no version text (unchanged).
