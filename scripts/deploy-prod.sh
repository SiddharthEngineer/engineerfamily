#!/usr/bin/env bash
# Deploy an engineerfamily tag (or branch) to prod, run on the VPS. The user's command: make deploy-prod ref=… (rollbacks,
# promotes nothing) and step 4 of scripts/prod-release.sh. No GitHub workflow: SSH to the VPS is tailnet-only (#104).
#
#   [DEPLOY='sudo /usr/local/sbin/engineerfamily-deploy'] [PROD_DIR=/srv/engineerfamily-prod] scripts/deploy-prod.sh <ref>
#
# 1. Resolves <ref> on origin: a tag, else a branch (never a bare sha).
# 2. Force-moves origin's `prod` branch, the deployment state branch, to that commit (pushed from this clone).
# 3. $DEPLOY deploy prod (scripts/vps/engineerfamily-deploy, as root): fetch, check out `prod`, the children at its
#    components.toml pins, site-version.sh, compose up --build, recreate nginx.
# 4. Checks $PROD_DIR is at that commit, then $DEPLOY status prod. Any failure exits non-zero.
set -euo pipefail
cd "$(dirname "$0")/.."

deploy=${DEPLOY:-sudo /usr/local/sbin/engineerfamily-deploy}
prod_dir=${PROD_DIR:-/srv/engineerfamily-prod}
ref=${1:-}
die() { echo "deploy-prod: $*" >&2; exit 1; }
[ $# = 1 ] && [ -n "$ref" ] || { echo "usage: scripts/deploy-prod.sh <tag|branch>" >&2; exit 2; }
[[ $ref != -* ]] || die "bad ref '$ref'"

# ─── 1. resolve ─────────────────────────────────────────
git fetch -q --prune --force --tags origin
if git show-ref --verify --quiet "refs/tags/$ref"; then
    sha=$(git rev-parse "refs/tags/$ref^{commit}")
elif git show-ref --verify --quiet "refs/remotes/origin/$ref"; then
    sha=$(git rev-parse "refs/remotes/origin/$ref^{commit}")
else
    die "'$ref' is not a tag or branch on origin"
fi

# ─── 2. move origin/prod ────────────────────────────────
echo "→ origin/prod → $ref (${sha:0:12})"
git push -q --force origin "$sha:refs/heads/prod" || die "pushing $ref to origin/prod failed; nothing deployed"

# ─── 3. build and restart ───────────────────────────────
echo "→ Deploying $ref to prod"
# shellcheck disable=SC2086  # $deploy is a command line
$deploy deploy prod || die "engineerfamily-deploy deploy prod failed"

# ─── 4. check ───────────────────────────────────────────
head=$(git -c safe.directory="$prod_dir" -C "$prod_dir" rev-parse HEAD) || die "can't read $prod_dir's HEAD"
[ "$head" = "$sha" ] || die "$prod_dir is at ${head:0:12}, not $ref (${sha:0:12})"
# shellcheck disable=SC2086
$deploy status prod || die "engineerfamily-deploy status prod failed"
echo "✓ prod at $ref (${sha:0:12})"
