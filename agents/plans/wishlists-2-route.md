# Plan: Xmas Wishlists 2/2: nginx `/wishlists/`, the header tab, preprod review
**Status:** ✅ 2026-12-02: built; preprod review and go-live are the user's
**Risk:** review (nginx confs; identity headers)
**Depends on:** [wishlists-1-service](wishlists-1-service.md)
**Queue:** after engineerfamily/wishlists-1-service (queued by hand 2026-12-01)

## Goal
`preprod.engineerfamily.net/wishlists/` serves the Xmas Wishlists app behind the site sign-in, with the visitor's
identity passed to it, and an "Xmas Wishlists" tab in the site header. The runner's preprod stage leaves it there for the
user's review. Prod gets the same config, inert until the user's go-live.

## Context
- App spec: https://github.com/SiddharthEngineer/xmas-gifts/blob/main/agents/design.md §3 (headers it reads:
  `X-Auth-Request-Email`, `-User`, `-Preferred-Username`, `-Admin`) and §11 (the SPA under `/wishlists/`, assets under
  `/wishlists/assets/`).
- `services/nginx/nginx.preprod.conf:191-232` (the Strelitzia dashboard location: `auth_request_set` + `proxy_set_header`
  for every identity header, and an `assets/` sub-location that blanks them), `:22-27` (server-level `auth_request
  /_auth_site`), `:127-137` (`/_auth_site`), `:320-345` (the 127.0.0.1 health server). Prod: the same blocks in
  `services/nginx/nginx.prod.conf` (find them with `grep -n`).
- `services/shared/site-header.js:302-305` (the nav links), `services/shared/README.md`, `README.md` (Site permissions).
- Gotchas: use the **site** check (`auth_request /_auth_site`), not a new page key: family membership is the app's gate,
  and Everyone already has Site on prod. Signed-out visitors on prod still reach the app (it shows "Sign in"), so the
  email header must be **set to the empty value** when signed out, never passed through from the client: set every
  identity header with `proxy_set_header` in every location that proxies to `wishlists`. `set $upstream_wishlists
  http://wishlists:8000;` + `proxy_pass $upstream_wishlists;` so nginx starts even while the prod container is off.
  `location = /wishlists { return 301 /wishlists/; }`. `client_max_body_size 1m`.

## Tasks
### Task 1: nginx on preprod and prod
**Runs:** unattended
**Files:** services/nginx/nginx.preprod.conf (modify), services/nginx/nginx.prod.conf (modify)
**What:** in the main vhost of each: `location = /wishlists` (301) and `location /wishlists/` with
`auth_request /_auth_site`, `auth_request_set` for email, user, preferred username and admin, `proxy_set_header` of the
four (plus Host and X-Forwarded-*), and a nested `location /wishlists/assets/` with `auth_request off` and the four
identity headers set to `""`. In each 127.0.0.1 health server: `location = /wishlists/api/health` with no identity.
**Validate:** `scripts/validate.sh` → `nginx -t` PASS for every conf
**Status:** ✅ 2026-12-02 (this commit). Prod has no 127.0.0.1 health server, so the health location is preprod-only.

### Task 2: Header tab and docs
**Runs:** unattended
**Files:** services/shared/site-header.js (modify), services/shared/README.md (modify), README.md (modify), agents/DEPLOY.md (modify)
**What:** a nav link `<a href="/wishlists/" data-section="wishlists">Xmas Wishlists</a>` after Wordle; `active` accepts
`wishlists`; check the header still fits on one row (the header README's widths). README: routing row and the
"open without Site" list unchanged. DEPLOY.md: a "Wishlists go-live" section: prod password in `.env`
(`WISHLISTS_DB_PASSWORD`, `openssl rand -hex 24`), `COMPOSE_PROFILES` gains `wishlists`, `make wishlists-db-init`,
drop the `hold` in `components.toml` and move the pin to the reviewed tag, add a prod health check for
`/wishlists/api/health` to `scripts/prod-release.sh`, then `make prod-release`; until then don't run a prod release
of engineerfamily (it would ship the tab with no app behind it).
**Validate:** `node --check services/shared/site-header.js && scripts/validate.sh` → PASS lines
**Status:** ✅ 2026-12-02 (this commit). Four links overflowed at 390 px signed out, so under 420 px the tab reads
"Wishlists" and the nav scrolls sideways (active link kept in view).

## Validation
- `scripts/validate.sh` passes.
- Preprod (runner's preprod stage): `curl -s http://127.0.0.1:8080/wishlists/api/health` → `{"ok":true}`;
  `curl -s -o /dev/null -w '%{http_code}' https://preprod.engineerfamily.net/wishlists/` → 401 signed out (preprod's
  Everyone has no Site), and signed in as the dev test account the page loads and shows the "not in a wishlist family"
  message; `/wishlists/assets/*` load; the header shows the "Xmas Wishlists" tab, active.

## Human test steps (preprod)
1. Open `https://preprod.engineerfamily.net/wishlists/` signed in as yourself (site admin): you see "You're not in a
   wishlist family yet" and an Admin link.
2. Admin → New family "Test Family"; Add by email: your own email. Back on the dashboard you're in it, alone.
3. On the VPS: `make preprod-wishlists-seed member=<your email>`. Reload: Demo Family's people and Demo Kid appear,
   with grey/yellow/green statuses for you.
4. Open a demo person: claim an item; it shows "Claimed by you"; it appears on your shopping list; tick Delivered
   (all three boxes tick) and the person's pill turns dark green once all your claims for them are delivered.
5. "Me": add a gift by pasting a product link (title/image/price pre-fill where the shop allows), drag to reorder,
   delete one. No "Claimed" text anywhere on your own list.
6. "+ Add a kid", add a co-parent email; switch between Me and the kid in the editor.
7. Admin → the family: copy the invite link, open it in a private window signed in as another account, Join; Rotate the
   link and check the old one says "isn't active".
8. Check at phone width (390 px) and desktop (1280 px).

## Decisions
1. The site's Site check gates the path; the app's families gate the content.
2. Prod gets the config now but stays inert (profile off, pin on hold) until the go-live steps in DEPLOY.md.
