# Makefile – common dev and deploy helpers
# Usage: make <target>


.PHONY: help run-app run-streamlit \
	local-up local-down local-build local-logs local-ps \
	up down build restart logs ps site-db-init strelitzia-db-init strelitzia-up strelitzia-deploy strelitzia-logs \
	wordle-deploy wordle-logs wishlists-db-init wishlists-deploy wishlists-logs \
	preprod-deploy preprod-up preprod-down preprod-build preprod-logs preprod-ps \
	preprod-site-db-init preprod-strelitzia-db-init preprod-strelitzia-up preprod-strelitzia-logs \
	preprod-wordle-deploy preprod-wordle-logs \
	preprod-wishlists-db-init preprod-wishlists-deploy preprod-wishlists-logs preprod-wishlists-seed \
	applypilot-db-init applypilot-up applypilot-deploy applypilot-logs \
	preprod-applypilot-db-init preprod-applypilot-up preprod-applypilot-logs \
	shell-app shell-streamlit \
	prod-release deploy-prod check-github-cli \
	prod-changes db-backup db-restore-test db-r2 \
	qc-approve qc-verify release-status gate

# Prod and preprod targets always act on the deploy checkouts in /srv, wherever make runs from (e.g. the dev clone
# in ~/src). Those checkouts hold the untracked .env and htpasswd files and sit next to the pinned Strelitzia
# checkouts. Edits in a dev clone reach them only through a deploy (preprod-deploy, prod-release, strelitzia-deploy, wordle-deploy).
# Compose project names are pinned, not taken from the checkout's directory name: the project name
# prefixes container and volume names, so a renamed checkout would otherwise start with empty volumes.
PROD_DIR ?= /srv/engineerfamily-prod
PREPROD_DIR ?= /srv/engineerfamily-preprod
STRELITZIA_PROD_DIR ?= /srv/Strelitzia-prod
WORDLE_PROD_DIR ?= /srv/Wordle-prod
STRELITZIA_PREPROD_DIR ?= /srv/Strelitzia-preprod
WORDLE_PREPROD_DIR ?= /srv/Wordle-preprod
XMAS_PROD_DIR ?= /srv/xmas-gifts-prod
XMAS_PREPROD_DIR ?= /srv/xmas-gifts-preprod
PROD = docker compose -p engineerfamily --project-directory $(PROD_DIR) \
	-f $(PROD_DIR)/docker-compose.base.yml -f $(PROD_DIR)/docker-compose.prod.yml
PREPROD = docker compose -p engineerfamily-preprod --project-directory $(PREPROD_DIR) \
	-f $(PREPROD_DIR)/docker-compose.base.yml -f $(PREPROD_DIR)/docker-compose.preprod.yml

# A component's tag as pinned in the prod checkout: the default ref of strelitzia-deploy and wordle-deploy.
pin = $$(python3 $(PROD_DIR)/scripts/components.py get $(1) tag || { echo "no $(1) pin in $(PROD_DIR) (a ref before components.toml?); pass ref=" >&2; exit 1; })

# Make does not load interactive shell configuration, so also check the
# standard Homebrew locations used on macOS.
GH ?= $(shell command -v gh 2>/dev/null || { \
	for path in /opt/homebrew/bin/gh /usr/local/bin/gh; do \
		if [ -x "$$path" ]; then echo "$$path"; break; fi; \
	done; \
})

help:
	@echo ""
	@echo "  Engineer Family – make targets"
	@echo ""
	@echo "  Local dev (no Docker):"
	@echo "    run-app          Run Flask app locally on :5000"
	@echo "    run-streamlit    Run Streamlit app locally on :8501"
	@echo ""
	@echo "  Local (Docker):"
	@echo "    local-up         Start app in Docker for localhost (COMPOSE_PROFILES=streamlit adds Streamlit)"
	@echo "    local-down       Stop local Docker stack"
	@echo "    local-build      Rebuild local images"
	@echo "    local-logs       Tail logs for local containers"
	@echo "    local-ps         Show local container status"
	@echo ""
	@echo "  Production (acts on $(PROD_DIR), from any directory):"
	@echo "    up               Start all prod containers"
	@echo "    down             Stop all prod containers"
	@echo "    build            Rebuild all images"
	@echo "    restart          Rebuild + restart changed services"
	@echo "    logs             Tail logs for all containers"
	@echo "    ps               Show container status"
	@echo "    site-db-init     Create the engineerfamily role + DB (site permissions) in postgres-db (idempotent)"
	@echo "    strelitzia-db-init Create the strelitzia role + DBs in postgres-db (idempotent)"
	@echo "    strelitzia-up    Rebuild + restart only the Strelitzia dashboard (from /srv/Strelitzia-prod as checked out)"
	@echo "    strelitzia-deploy Check out Strelitzia at its pin (or ref=<sha|tag|origin/trunk>) in /srv/Strelitzia-prod, then strelitzia-up"
	@echo "    strelitzia-logs  Tail the Strelitzia dashboard logs"
	@echo "    wordle-deploy    Check out Wordle at its pin (or ref=<sha|tag|origin/main>) in $(WORDLE_PROD_DIR), rebuild only wordle"
	@echo "    wordle-logs      Tail the Wordle solver logs"
	@echo "    wishlists-db-init Create the wishlists role + DB in postgres-db (idempotent)"
	@echo "    wishlists-deploy Check out xmas-gifts at its pin (or ref=<sha|tag|origin/main>) in $(XMAS_PROD_DIR), rebuild only wishlists"
	@echo "    wishlists-logs   Tail the Xmas Wishlists logs"
	@echo "    db-backup        Dump the prod databases to ~/backups/engineerfamily-db, keep 3 sets (to=<dir> keep=<n>)"
	@echo "    db-restore-test  db=<name> [set=<dir>|r2|r2:<stamp>]: restore a dump into a throwaway container, compare row counts"
	@echo "    db-r2            cmd=check|list|prune|\"prune --dry-run\": the off-site copies in Cloudflare R2"
	@echo "    (applypilot-* names still work as deprecated aliases)"
	@echo ""
	@echo "  Preprod (acts on $(PREPROD_DIR), from any directory):"
	@echo "    preprod-deploy   ref=<tag|branch> (required) in $(PREPROD_DIR), the children at their newest tags (strelitzia=/wordle=/wishlists= override), rebuild, reload nginx"
	@echo "                     ref=<site tag> pinned=1 tests the production release with its component pins"
	@echo "    preprod-up       Start preprod containers"
	@echo "    preprod-down     Stop preprod containers"
	@echo "    preprod-build    Rebuild preprod images"
	@echo "    preprod-logs     Tail logs for preprod containers"
	@echo "    preprod-ps       Show preprod container status"
	@echo "    preprod-site-db-init       Create the engineerfamily role + engineerfamily_preprod DB (idempotent)"
	@echo "    preprod-strelitzia-db-init Create the strelitzia role + strelitzia_preprod DB (idempotent)"
	@echo "    preprod-strelitzia-up      Rebuild + restart only the preprod dashboard (from /srv/Strelitzia-preprod)"
	@echo "    preprod-strelitzia-logs    Tail the preprod dashboard logs"
	@echo "    preprod-wordle-deploy      Check out Wordle's newest tag (or ref=<tag|branch>) in $(WORDLE_PREPROD_DIR), rebuild only wordle"
	@echo "    preprod-wordle-logs        Tail the preprod Wordle solver logs"
	@echo "    preprod-wishlists-db-init  Create the wishlists role + wishlists_preprod DB (idempotent; preprod-deploy runs it)"
	@echo "    preprod-wishlists-deploy   Check out xmas-gifts' newest tag (or ref=<tag|branch>) in $(XMAS_PREPROD_DIR), rebuild only wishlists"
	@echo "    preprod-wishlists-logs     Tail the preprod Xmas Wishlists logs"
	@echo "    preprod-wishlists-seed     member=<email>: seed the preprod Wishlists demo data for that member"
	@echo ""
	@echo "  Releases:"
	@echo "    prod-release     Ship the newest tag (or v=X.Y.Z) and its pins to prod, then promote what moved (asks; dry=1 previews; qc=skip ships without browser QC)"
	@echo "    deploy-prod      Deploy a tag to prod without promoting, for rollbacks (e.g. make deploy-prod ref=v1.4.2)"
	@echo "    prod-changes     Show what the next prod deploy would ship (engineerfamily since the last full release, each child from prod to its pin; v=X.Y.Z)"
	@echo "    qc-approve       v=<tag> [report=<url>]: on the VPS after browser QC, record that preprod ran <tag>'s pinned batch (a qc/release status on the tag)"
	@echo "    qc-verify        v=<tag>: check the QC approval matches <tag> and its pins (prod-release does this too)"
	@echo "    release-status   Newest tag, pre-release and full release of engineerfamily, strelitzia, wordle and xmas-gifts"
	@echo ""
	@echo "  Agent tooling:"
	@echo "    gate             plan=<path> [plan_only=1]: risk gate (agents/gate.toml) on this branch's diff, or the plan alone"
	@echo ""
	@echo "  Utilities:"
	@echo "    shell-app        Open shell in app container"
	@echo "    shell-streamlit  Open shell in Streamlit container"
	@echo ""

# ─── Local dev ───────────────────────────────────────────
# Each service has its own venv at services/<name>/.venv
# First time: cd services/app && python -m venv .venv && pip install -r requirements.txt

run-app:
	cd services/app && \
	  . .venv/bin/activate && \
	  FLASK_ENV=development FLASK_DEBUG=1 flask --app app run --port 5000

run-streamlit:
	cd services/streamlit && \
	  . .venv/bin/activate && \
	  streamlit run app.py --server.port 8501

local-up:
	docker compose -f docker-compose.local.yml up -d --build --force-recreate --remove-orphans

local-down:
	docker compose -f docker-compose.local.yml down

local-build:
	docker compose -f docker-compose.local.yml build

local-logs:
	docker compose -f docker-compose.local.yml logs -f --tail=50

local-ps:
	docker compose -f docker-compose.local.yml ps

# ─── Production ──────────────────────────────────────────
up:
	$(PROD) up -d --build --force-recreate --remove-orphans

down:
	$(PROD) down

build:
	$(PROD) build

# Recreates only services whose image or config changed (`up` force-recreates everything).
restart:
	$(PROD) up -d --build --remove-orphans

logs:
	$(PROD) logs -f --tail=50

ps:
	$(PROD) ps

# The clone's script against the /srv checkout: it works before the first deploy that ships the script.
site-db-init:
	bash $(CURDIR)/scripts/init-site-db.sh prod $(PROD_DIR)

strelitzia-db-init:
	bash $(PROD_DIR)/scripts/init-strelitzia-db.sh

# --force-recreate: the dashboard reads ~/.strelitzia/.env at startup, and compose sees no change when only that file
# changes (e.g. STRELITZIA_AUTH_MODE), so a plain up would leave the old container running.
strelitzia-up:
	$(PROD) up -d --build --force-recreate --no-deps strelitzia

# Prod Strelitzia builds from a detached commit, by default its components.toml pin; nobody edits /srv/Strelitzia-prod by hand.
strelitzia-deploy:
	git -C $(STRELITZIA_PROD_DIR) fetch -q --prune --force --tags origin
	r=$(or $(ref),$(call pin,strelitzia)) && git -C $(STRELITZIA_PROD_DIR) checkout -q --detach $$r
	@echo "→ Strelitzia-prod at $$(git -C $(STRELITZIA_PROD_DIR) log --oneline -1)"
	$(PROD) up -d --build --force-recreate --no-deps strelitzia

strelitzia-logs:
	$(PROD) logs -f --tail=100 strelitzia

# Wordle solver, same shape as strelitzia-deploy: a detached commit of SiddharthEngineer/Wordle in /srv/Wordle-prod.
wordle-deploy:
	git -C $(WORDLE_PROD_DIR) fetch -q --prune --force --tags origin
	r=$(or $(ref),$(call pin,wordle)) && git -C $(WORDLE_PROD_DIR) checkout -q --detach $$r
	@echo "→ Wordle-prod at $$(git -C $(WORDLE_PROD_DIR) log --oneline -1)"
	$(PROD) up -d --build --force-recreate --no-deps wordle

wordle-logs:
	$(PROD) logs -f --tail=100 wordle

# Xmas Wishlists, same shape: a detached commit of SiddharthEngineer/xmas-gifts in /srv/xmas-gifts-prod. The service sits
# behind the `wishlists` compose profile until go-live, so these name the profile.
wishlists-db-init:
	bash $(CURDIR)/scripts/init-wishlists-db.sh prod $(PROD_DIR)

wishlists-deploy:
	git -C $(XMAS_PROD_DIR) fetch -q --prune --force --tags origin
	r=$(or $(ref),$(call pin,wishlists)) && git -C $(XMAS_PROD_DIR) checkout -q --detach $$r
	@echo "→ xmas-gifts-prod at $$(git -C $(XMAS_PROD_DIR) log --oneline -1)"
	$(PROD) --profile wishlists up -d --build --force-recreate --no-deps wishlists

wishlists-logs:
	$(PROD) --profile wishlists logs -f --tail=100 wishlists

# Backups: the clone's scripts, read-only against prod's postgres-db (the nightly timer runs the /srv/engineerfamily-prod
# copy). Restoring for real is a manual, owner-only runbook: agents/DEPLOY.md "Database backups".
db-backup:
	bash $(CURDIR)/scripts/backup-db.sh $(if $(to),--dir $(to)) $(if $(keep),--keep $(keep))

db-restore-test:
	@test -n '$(db)' || { echo "db-restore-test needs db=<name> (e.g. db=wishlists)" >&2; exit 2; }
	bash $(CURDIR)/scripts/restore-db-test.sh $(db) $(set)

db-r2:
	python3 $(CURDIR)/scripts/r2.py $(or $(cmd),check)

# ─── Preprod ─────────────────────────────────────────────
# The everyday way to put an engineerfamily change on preprod: no GitHub workflow, run from the VPS.
#   make preprod-deploy ref=<tag|branch> [strelitzia=<tag|branch>] [wordle=<tag|branch>] [wishlists=<tag|branch>]
# ref= is required: a vX.Y.Z tag or a branch (main, agent/x, origin/agent/x), never a sha. Preprod floats: each child
# goes to its newest vX.Y.Z tag, its `preprod` key in components.toml, or the strelitzia=/wordle=/wishlists= override
# (scripts/preprod-pins.sh). Every ref is resolved before anything is checked out. `preprod` is just a local branch name.
# site-version.sh writes services/shared/version.json for the header's version text. The wishlists_preprod DB is created
# (idempotently) before `up` once WISHLISTS_DB_PASSWORD_PREPROD is in the preprod .env.
preprod-deploy:
	@test -n '$(ref)' || { echo "preprod-deploy needs ref=<tag|branch> (e.g. ref=main)" >&2; exit 2; }
	@umask 022; export STRELITZIA_PREPROD_DIR=$(STRELITZIA_PREPROD_DIR) WORDLE_PREPROD_DIR=$(WORDLE_PREPROD_DIR) \
		XMAS_PREPROD_DIR=$(XMAS_PREPROD_DIR); s=$(CURDIR)/scripts; \
		r=$$(bash $$s/preprod-ref.sh $(PREPROD_DIR) '$(ref)') || exit 2; \
		mode=; \
		if [ '$(pinned)' = 1 ]; then \
			case "$$r" in refs/tags/*) mode=--pinned ;; \
				*) echo "preprod-deploy: pinned=1 requires ref=<site tag>" >&2; exit 2 ;; esac; \
		fi; \
		toml=$$(mktemp); trap 'rm -f "$$toml"' EXIT; children=; \
		if git -C $(PREPROD_DIR) show "$$r:components.toml" >"$$toml" 2>/dev/null; then \
			children=$$(bash $$s/preprod-pins.sh "$$toml" $$mode strelitzia='$(strelitzia)' wordle='$(wordle)' \
				wishlists='$(wishlists)') || exit 2; \
		elif [ -n "$$mode" ]; then \
			echo "preprod-deploy: pinned=1 requires components.toml at $(ref)" >&2; exit 2; \
		fi; \
		git -C $(PREPROD_DIR) checkout -q -B preprod $$r || exit 1; \
		echo "→ engineerfamily-preprod at $$(git -C $(PREPROD_DIR) log --oneline -1)"; \
		[ -n "$$children" ] || echo "→ no components.toml at this ref; child checkouts left as they are"; \
		echo "$$children" | while IFS="$$(printf '\t')" read -r name dir cref want why; do \
			[ -z "$$name" ] || { git -C $$dir checkout -q --detach $$cref && echo "→ $$name at $$want ($$why)"; } || exit 1; \
		done
	@bash $(PREPROD_DIR)/scripts/site-version.sh preprod $(PREPROD_DIR) 2>/dev/null \
		|| { rm -f $(PREPROD_DIR)/services/shared/version.json; echo "→ no version.json (no site-version.sh at this ref)"; }
	@if ! grep -q '^WISHLISTS_DB_PASSWORD_PREPROD=.' $(PREPROD_DIR)/.env 2>/dev/null; then \
		echo "→ skipping the wishlists_preprod DB (no WISHLISTS_DB_PASSWORD_PREPROD in $(PREPROD_DIR)/.env)"; \
	elif [ ! -f $(PREPROD_DIR)/scripts/init-wishlists-db.sh ]; then \
		echo "→ skipping the wishlists_preprod DB (no init-wishlists-db.sh at this ref)"; \
	else $(PREPROD) up -d --wait postgres-db && bash $(PREPROD_DIR)/scripts/init-wishlists-db.sh preprod $(PREPROD_DIR); fi
	$(PREPROD) up -d --build --remove-orphans
# nginx.conf is a single-file bind mount: git checkout swaps its inode, so a reload would
# keep the old config. Recreate the container instead.
	$(PREPROD) up -d --force-recreate --no-deps nginx

preprod-up:
	$(PREPROD) up -d --build --force-recreate --remove-orphans

preprod-down:
	$(PREPROD) down

preprod-build:
	$(PREPROD) build

preprod-logs:
	$(PREPROD) logs -f --tail=50

preprod-ps:
	$(PREPROD) ps

preprod-site-db-init:
	bash $(CURDIR)/scripts/init-site-db.sh preprod $(PREPROD_DIR)

preprod-strelitzia-db-init:
	bash $(PREPROD_DIR)/scripts/init-strelitzia-db.sh preprod

preprod-strelitzia-up:
	$(PREPROD) up -d --build --force-recreate --no-deps strelitzia

preprod-strelitzia-logs:
	$(PREPROD) logs -f --tail=100 strelitzia

# Wordle alone on preprod: ref=<tag|branch>, else its `preprod` key in the preprod checkout's components.toml, else its
# newest vX.Y.Z tag (scripts/preprod-pins.sh).
preprod-wordle-deploy:
	@line=$$(WORDLE_PREPROD_DIR=$(WORDLE_PREPROD_DIR) bash $(CURDIR)/scripts/preprod-pins.sh \
		$(PREPROD_DIR)/components.toml --only wordle wordle='$(ref)') || exit 2; \
		git -C $(WORDLE_PREPROD_DIR) checkout -q --detach "$$(echo "$$line" | cut -f3)" || exit 1; \
		echo "→ wordle at $$(echo "$$line" | cut -f4) ($$(echo "$$line" | cut -f5))"
	@echo "→ Wordle-preprod at $$(git -C $(WORDLE_PREPROD_DIR) log --oneline -1)"
	$(PREPROD) up -d --build --force-recreate --no-deps wordle

preprod-wordle-logs:
	$(PREPROD) logs -f --tail=100 wordle

preprod-wishlists-db-init:
	bash $(CURDIR)/scripts/init-wishlists-db.sh preprod $(PREPROD_DIR)

# Xmas Wishlists alone on preprod, like preprod-wordle-deploy.
preprod-wishlists-deploy:
	@line=$$(XMAS_PREPROD_DIR=$(XMAS_PREPROD_DIR) bash $(CURDIR)/scripts/preprod-pins.sh \
		$(PREPROD_DIR)/components.toml --only wishlists wishlists='$(ref)') || exit 2; \
		git -C $(XMAS_PREPROD_DIR) checkout -q --detach "$$(echo "$$line" | cut -f3)" || exit 1; \
		echo "→ wishlists at $$(echo "$$line" | cut -f4) ($$(echo "$$line" | cut -f5))"
	@echo "→ xmas-gifts-preprod at $$(git -C $(XMAS_PREPROD_DIR) log --oneline -1)"
	$(PREPROD) up -d --build --force-recreate --no-deps wishlists

preprod-wishlists-logs:
	$(PREPROD) logs -f --tail=100 wishlists

# Demo families and wishlists for one signed-in member (the app's scripts/seed_demo.py).
preprod-wishlists-seed:
	@test -n '$(member)' || { echo "preprod-wishlists-seed needs member=<email>" >&2; exit 2; }
	$(PREPROD) exec -T wishlists python scripts/seed_demo.py --member '$(member)'

# Deprecated ApplyPilot names (the Strelitzia runner's config and old habits); remove once nothing uses them.
applypilot-db-init: strelitzia-db-init
applypilot-up: strelitzia-up
applypilot-deploy: strelitzia-deploy
applypilot-logs: strelitzia-logs
preprod-applypilot-db-init: preprod-strelitzia-db-init
preprod-applypilot-up: preprod-strelitzia-up
preprod-applypilot-logs: preprod-strelitzia-logs

# ─── Releases ────────────────────────────────────────────
# scripts/agent/versions.py sync tags CI-green merges (vX.Y.Z) and keeps a vX.Y pre-release on GitHub; prod-release runs it.
#   make prod-release [v=X.Y.Z] [dry=1] → move components.toml to the children's newest tags (one release-pins PR, which
#                                         gets the next tag), or the newest tag (or vX.Y.Z) as tagged; deploy it to prod,
#                                         then promote its release and each moved child's to full
#   make deploy-prod ref=vX.Y.Z    → deploy a tag (children at its pins) without promoting anything: rollbacks
# Both are the owner's: an agent runs one only when the owner's message in that session asks for it (AGENTS.md "Routes").
#   make prod-release ... qc=skip  → the `fast` route: ship without a browser QC receipt (recorded by qc_receipt.py skip)

# Read-only: what prod-release would ship next (main with the children at their newest tags, or the newest tag, or
# v=X.Y.Z), with PR links: engineerfamily since prod's release, and each child from what prod runs to its new pin.
prod-changes:
	@STRELITZIA_PROD_DIR=$(STRELITZIA_PROD_DIR) WORDLE_PROD_DIR=$(WORDLE_PROD_DIR) XMAS_PROD_DIR=$(XMAS_PROD_DIR) GH='$(GH)' \
		bash $(CURDIR)/scripts/prod-changes.sh $(if $(v),v$(patsubst v%,%,$(v)))

# scripts/prod-release.sh: sync tags, preview, one y/N, the release-pins PR if a child has a newer tag (merged and tagged),
# scripts/deploy-prod.sh for the tag (its pins come along), health checks, then promote engineerfamily and each child whose pin
# moved. dry=1 previews and lists the commands; nothing is created or deployed.
prod-release:
	@$(MAKE) check-github-cli
	@PROD='$(PROD)' PROD_DIR=$(PROD_DIR) GH='$(GH)' STRELITZIA_PROD_DIR=$(STRELITZIA_PROD_DIR) WORDLE_PROD_DIR=$(WORDLE_PROD_DIR) \
		XMAS_PROD_DIR=$(XMAS_PROD_DIR) \
		bash $(CURDIR)/scripts/prod-release.sh $(if $(filter 1 yes true,$(dry)),--dry-run) $(if $(filter skip,$(qc)),--skip-qc) $(if $(v),v$(patsubst v%,%,$(v)))

# scripts/deploy-prod.sh, on the VPS (no GitHub workflow): moves origin/prod to the tag, runs
# sudo /usr/local/sbin/engineerfamily-deploy deploy prod, checks the checkout and status.
deploy-prod:
	@test -n "$(ref)" || (echo "Usage: make deploy-prod ref=v1.2.3" && exit 1)
	@PROD_DIR=$(PROD_DIR) bash $(CURDIR)/scripts/deploy-prod.sh '$(ref)'

# scripts/agent/qc_receipt.py: approve (on the VPS, after browser QC of `preprod-deploy ref=<tag> pinned=1`) checks the
# /srv preprod checkouts and posts a `qc/release` GitHub commit status on <tag>'s commit; verify checks it against <tag>.
qc-approve:
	@test -n "$(v)" || (echo "Usage: make qc-approve v=vX.Y.Z [report=<url>]" && exit 1)
	@PREPROD_DIR=$(PREPROD_DIR) STRELITZIA_PREPROD_DIR=$(STRELITZIA_PREPROD_DIR) WORDLE_PREPROD_DIR=$(WORDLE_PREPROD_DIR) \
		XMAS_PREPROD_DIR=$(XMAS_PREPROD_DIR) \
		python3 $(CURDIR)/scripts/agent/qc_receipt.py approve v$(patsubst v%,%,$(v)) $(if $(report),--report '$(report)')

qc-verify:
	@test -n "$(v)" || (echo "Usage: make qc-verify v=vX.Y.Z" && exit 1)
	@python3 $(CURDIR)/scripts/agent/qc_receipt.py verify v$(patsubst v%,%,$(v))

# Read-only: scripts/agent/versions.py status for each repo in agents/release.toml.
release-status:
	@rc=0; for r in engineerfamily strelitzia wordle xmas-gifts; do \
		echo "── $$r"; python3 $(CURDIR)/scripts/agent/versions.py status $$r || rc=1; \
	done; exit $$rc

# Read-only: scripts/agent/gate.py on the current branch (from the directory make runs in), or the plan alone.
gate:
	@test -n "$(plan)" || (echo "Usage: make gate plan=agents/plans/<slug>.md [plan_only=1]" && exit 1)
	@python3 $(CURDIR)/scripts/agent/gate.py '$(plan)' $(if $(filter 1 yes true,$(plan_only)),--plan)

check-github-cli:
	@if [ -z "$(GH)" ] || [ ! -x "$(GH)" ]; then \
		echo "Error: GitHub CLI (gh) not found. Git and GitHub CLI are separate programs."; \
		echo "Install gh from https://cli.github.com/ or run make with GH=/path/to/gh."; \
		exit 1; \
	fi
	@if ! "$(GH)" auth status --hostname github.com >/dev/null 2>&1; then \
		echo "Error: GitHub CLI is not authenticated."; \
		echo "Run '$(GH) auth login' or set GH_TOKEN to a GitHub token."; \
		exit 1; \
	fi

# ─── Shells ──────────────────────────────────────────────
shell-app:
	$(PROD) exec app /bin/bash

shell-streamlit:
	$(PROD) exec streamlit /bin/bash
