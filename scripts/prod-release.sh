#!/usr/bin/env bash
# Ship engineerfamily to prod with its components.toml pins, then promote every release it moved. The owner's command
# (make prod-release [v=X.Y.Z] [dry=1] [qc=skip]); an agent runs it only when the owner's message in that session asks
# for this deploy, on the tag and route it confirmed (AGENTS.md "Routes").
#
#   PROD='docker compose -p engineerfamily …' [GH=gh] scripts/prod-release.sh [--dry-run] [--skip-qc] [vX.Y.Z]
#
# --skip-qc (the `fast` route) ships without a browser QC approval: with no vX.Y.Z it also deploys the candidate (or the
# newest tag) instead of stopping for QC, and it records the skip (qc_receipt.py skip <tag>) before deploying.
#
# 1. scripts/agent/versions.py sync for engineerfamily, strelitzia, wordle and xmas-gifts (exit 3 or 4: stop, see ROADMAP M4).
# 2. scripts/prod-changes.sh --plan [vX.Y.Z]. With no vX.Y.Z, each child without `hold` whose newest tag is newer than
#    main's pin moves (the target is main); else the newest vX.Y.Z tag, or the given one, with its pins as tagged.
#    Older than prod's tag: refused (roll back with make deploy-prod ref=…). Nothing moved: "Nothing to ship."
# 3. The prod-changes preview and one `Ship … to prod? [y/N]`.
# 3b. Pins moved: a release/pins-<UTC time> branch from origin/main with each move (components.py set), one
#    "Release pins: …" PR (label release-pins), gh pr checks --watch, gh pr merge --merge, then the merge commit's push
#    CI (gh run watch) and versions sync engineerfamily, which tags the merge: that tag is the candidate for browser QC.
#    Red CI or a failed merge stops here, naming the PR.
# 4. An unversioned call stops at candidate preparation. An explicit tag must pass the QC approval check before VPS deployment.
# 5. Health checks (6 tries, $HEALTH_WAIT s apart, default 10).
# 6. Only then: versions promote engineerfamily <tag>, and versions promote <child> <pin> for each child whose pin moved.
# A failure at 4 or 5 promotes nothing. --dry-run syncs with --dry-run, shows the preview and the commands; no prompt,
# no branch.
set -euo pipefail
cd "$(dirname "$0")/.."

gh=${GH:-gh}
site_repo=SiddharthEngineer/engineerfamily
site=https://engineerfamily.net
health_wait=${HEALTH_WAIT:-10}
dry=0
skip_qc=0
tag=
for arg in "$@"; do
    case $arg in
        --dry-run) dry=1 ;;
        --skip-qc) skip_qc=1 ;;
        -h|--help) sed -n '2,23p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        -*) echo "usage: scripts/prod-release.sh [--dry-run] [--skip-qc] [vX.Y.Z]" >&2; exit 2 ;;
        *) tag=v${arg#v} ;;
    esac
done
: "${PROD:?set PROD to the prod docker compose command (make prod-release passes it)}"

die() { echo "prod-release: $*" >&2; exit 1; }
agent=${EF_AGENT_DIR:-$PWD/scripts/agent}   # versions.py and qc_receipt.py (tests/prod-release-test.sh points it at stubs)
versions() { python3 "$agent/versions.py" "$@"; }
qc_receipt() { python3 "$agent/qc_receipt.py" "$@"; }

# ─── 1. tags and pre-releases up to date ────────────────
sync_args=()
[ "$dry" = 0 ] || sync_args=(--dry-run)
for repo in engineerfamily strelitzia wordle xmas-gifts; do
    rc=0
    versions sync "$repo" ${sync_args[@]+"${sync_args[@]}"} || rc=$?
    case $rc in
        0) ;;
        3) die "$repo is waiting for a promote: tag the commit prod runs and run scripts/agent/versions.py promote $repo <tag> (ROADMAP M4)" ;;
        4) die "$repo is not set up for releases (no clone, or not in agents/release.toml; ROADMAP M4)" ;;
        *) die "versions.py sync $repo failed (exit $rc)" ;;
    esac
done

# ─── 2. what moves ──────────────────────────────────────
git fetch -q --tags origin
if [ -n "$tag" ]; then
    [[ $tag =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "$tag is not a vX.Y.Z tag"
    git rev-parse -q --verify "refs/tags/$tag" >/dev/null || die "no tag $tag"
fi

asked=$tag    # the v= tag, if any; the plan below sets $tag to what ships (a tag, or main)
stop_for_qc=0 # no v= and QC not skipped: prepare the candidate, then stop so it can be browser-QCed
[ -n "$asked" ] || [ "$skip_qc" = 1 ] || stop_for_qc=1
no_qc=        # " without browser QC" in the prompt and summary when QC is skipped
[ "$skip_qc" = 0 ] || no_qc=" without browser QC"
plan=$(bash scripts/prod-changes.sh --plan ${asked:+"$asked"}) || die "scripts/prod-changes.sh --plan $asked failed"
prod_tag=
site_rel=
moved=()        # children whose prod checkout moves: "name<TAB>pin"
pin_moves=()    # children whose pin moves in the release-pins PR: "name tag"
pins=()         # every child: "name pin", for the summary
changed=0
while IFS=$'\t' read -r name from to rel how why; do
    [ -n "$name" ] || continue
    if [ "$name" = engineerfamily ]; then
        prod_tag=$from
        tag=$to
        site_rel=$rel
        [ "$rel" != older ] || die "$tag is older than prod's $from; roll back with make deploy-prod ref=$tag (it promotes nothing)"
    else
        pins+=("$name $to")
        [ "$rel" != new ] || moved+=("$name"$'\t'"$to")
        [ "$how" != move ] || pin_moves+=("$name $to")
        [ "$how" != held ] || echo "held: $name ($why)"
    fi
    [ "$rel" = same ] || changed=1
done <<<"$plan"
[ -n "$prod_tag" ] || die "scripts/prod-changes.sh --plan printed no engineerfamily line"
if [ "$changed" = 0 ] && [ "${#pin_moves[@]}" = 0 ]; then
    echo "Nothing to ship: prod runs $tag and its pins."
    exit 0
fi
release_title="Release pins: $(printf '%s, ' ${pin_moves[@]+"${pin_moves[@]}"})"
release_title=${release_title%, }
release_branch=release/pins-$(date -u +%Y-%m-%d-%H%M%S)

# ─── 3. preview and the one question ────────────────────
bash scripts/prod-changes.sh ${asked:+"$asked"}
echo
promotes=()     # "repo tag": engineerfamily unless prod already runs its (promoted) tag, and each moved child
[ "$site_rel" = same ] || [ "$tag" = main ] || promotes+=("engineerfamily $tag")
runner_repo() { case $1 in wishlists) echo xmas-gifts ;; *) echo "$1" ;; esac; }  # component → agents/release.toml repo
for m in ${moved[@]+"${moved[@]}"}; do promotes+=("$(runner_repo "${m%%$'\t'*}") ${m#*$'\t'}"); done
if [ "$dry" = 1 ]; then
    echo "Dry run. Would run:"
    if [ "$tag" = main ]; then
        echo "  git worktree add --detach <tmp> origin/main"
        for m in ${pin_moves[@]+"${pin_moves[@]}"}; do echo "  scripts/components.py --file <tmp>/components.toml set ${m% *} tag ${m#* }"; done
        echo "  git commit -am \"$release_title\"; git push origin HEAD:refs/heads/$release_branch"
        echo "  $gh pr create --repo $site_repo --base main --head $release_branch --label release-pins --title \"$release_title\""
        echo "  $gh pr checks <pr> --watch --fail-fast; $gh pr merge <pr> --merge --delete-branch"
        echo "  $gh run watch <the merge's push CI run> --exit-status"
        echo "  scripts/agent/versions.py sync engineerfamily   (tags the merge: <new tag>)"
        tag="<new tag>"
    fi
    if [ "$stop_for_qc" = 1 ]; then
        echo "  Stage $tag for browser QC, then run make prod-release v=$tag after approval."
        exit 0
    fi
    if [ "$skip_qc" = 1 ]; then
        echo "  scripts/agent/qc_receipt.py skip $tag   (no browser QC: recorded, not checked)"
    else
        echo "  scripts/agent/qc_receipt.py verify $tag"
    fi
    echo "  scripts/deploy-prod.sh $tag   (git push --force origin <$tag>:prod; sudo engineerfamily-deploy deploy prod; status prod)"
    echo "  health checks: $site/healthz, strelitzia api/health (in its container), $site/strelitzia/privacy, $site/wordle/api/health, $site/wishlists/api/health"
    for p in ${promotes[@]+"${promotes[@]}"}; do echo "  scripts/agent/versions.py promote $p"; done
    exit 0
fi
if [ "$tag" = main ] && [ "$skip_qc" = 1 ]; then
    printf 'Prepare a candidate (%s) and ship it to prod without browser QC? [y/N] ' "$release_title"
elif [ "$tag" = main ]; then
    printf 'Prepare a candidate (%s)? [y/N] ' "$release_title"
elif [ "$stop_for_qc" = 1 ]; then
    printf 'Candidate %s is ready for browser QC. After approval, run make prod-release v=%s.\n' "$tag" "$tag"
    exit 0
else
    printf 'Ship %s to prod%s? [y/N] ' "$tag" "$no_qc"
fi
read -r answer || answer=
case $answer in y|Y|yes) ;; *) echo "Not shipped."; exit 1 ;; esac

# ─── 3b. the release-pins PR ────────────────────────────
if [ "$tag" = main ]; then
    wt=$(mktemp -d)
    trap 'git worktree remove --force "$wt/main" >/dev/null 2>&1 || true; rm -rf "$wt"' EXIT
    git worktree add -q --detach "$wt/main" origin/main
    for m in ${pin_moves[@]+"${pin_moves[@]}"}; do
        python3 scripts/components.py --file "$wt/main/components.toml" set "${m% *}" tag "${m#* }"
    done
    git -C "$wt/main" commit -qam "$release_title"
    echo "→ $release_title: pushing $release_branch"
    git -C "$wt/main" push -q origin "HEAD:refs/heads/$release_branch"
    "$gh" label create release-pins --repo "$site_repo" --color 0e8a16 \
        --description "make prod-release: moves components.toml pins" >/dev/null 2>&1 || true
    url=$("$gh" pr create --repo "$site_repo" --base main --head "$release_branch" --label release-pins \
        --title "$release_title" --body "Made by \`make prod-release\`: moves components.toml to the children's newest tags. Merging it tags the release that ships to prod.") \
        || die "gh pr create failed; $release_branch is pushed, nothing deployed"
    pr=${url##*/}
    # Wait for CI, never for Review: the ef-review job reviews the children's code this PR ships, and its verdict (or
    # its failure to run, or a runner that is offline and leaves it queued) is reported below, never a gate here. Merge
    # only on a passing check from the CI workflow and no other non-Review check pending or failed.
    echo "→ PR #$pr $url: waiting for CI (not Review)"
    ci_jq='[.[] | select(.workflow != "Review")] as $c
        | [$c[] | select(.bucket == "fail" or .bucket == "cancel") | .name] as $red
        | if ($red | length) > 0 then "red " + ($red | join(", "))
          elif any($c[]; .bucket == "pending") or ([$c[] | select(.workflow == "CI" and .bucket == "pass")] | length) == 0
          then "wait" else "green" end'
    ci=wait
    for _ in $(seq "${CI_WAIT_TRIES:-90}"); do
        ci=$("$gh" pr checks "$pr" --repo "$site_repo" --json name,workflow,bucket --jq "$ci_jq" 2>/dev/null) || true
        case $ci in green | red*) break ;; *) ci=wait ;; esac
        sleep "${CI_WAIT_SECS:-20}"
    done
    case $ci in
        green) ;;
        red*) die "CI on release-pins PR #$pr is not green (${ci#red }; $url); nothing deployed or promoted" ;;
        *) die "no passing CI on release-pins PR #$pr after waiting ($url); nothing deployed or promoted" ;;
    esac
    rv=$("$gh" pr view "$pr" --repo "$site_repo" --json labels \
        --jq '[.labels[].name | select(test("^(review|claude|codex)-(ok|changes)$"))] | join(", ")' 2>/dev/null) || rv=
    echo "→ PR #$pr review: ${rv:-none (a reviewer did not run; see the PR)}"
    "$gh" pr merge "$pr" --repo "$site_repo" --merge --delete-branch \
        || die "merging release-pins PR #$pr failed ($url); nothing deployed or promoted"
    merge=$("$gh" pr view "$pr" --repo "$site_repo" --json mergeCommit --jq '.mergeCommit.oid // empty') || merge=
    [ -n "$merge" ] || die "PR #$pr merged, but gh can't name its merge commit; nothing deployed. Run make prod-release v=<its tag>"
    # versions sync tags a merge only once its push CI is green: wait for that run, then tag the candidate here.
    echo "→ PR #$pr merged as ${merge:0:12}: waiting for its push CI"
    run=
    for _ in $(seq 60); do
        run=$("$gh" run list --repo "$site_repo" --workflow CI --commit "$merge" --event push \
            --json databaseId --jq '.[0].databaseId // empty' 2>/dev/null) || run=
        [ -z "$run" ] || break
        sleep 5
    done
    [ -n "$run" ] || die "PR #$pr merged, but no push CI run started on ${merge:0:12}; nothing deployed. Once it is green: scripts/agent/versions.py sync engineerfamily, then make prod-release"
    "$gh" run watch "$run" --repo "$site_repo" --exit-status >/dev/null \
        || die "push CI on PR #$pr's merge ${merge:0:12} is not green; nothing tagged, deployed or promoted"
    versions sync engineerfamily || die "PR #$pr merged, but versions.py sync engineerfamily failed; nothing deployed. Run it, then make prod-release"
    git fetch -q --prune --tags origin
    tag=$(git tag --points-at "$merge" | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | sort -V | tail -n 1) || true
    [ -n "$tag" ] || die "PR #$pr merged and its CI is green, but versions.py sync engineerfamily made no tag on ${merge:0:12}; nothing deployed"
    echo "→ PR #$pr merged as $tag"
    promotes=("engineerfamily $tag" ${promotes[@]+"${promotes[@]}"})
fi

# ─── 4. deploy ──────────────────────────────────────────
if [ "$stop_for_qc" = 1 ]; then
    printf 'Candidate %s is ready for browser QC. After approval, run make prod-release v=%s.\n' "$tag" "$tag"
    exit 0
fi
if [ "$skip_qc" = 1 ]; then
    echo "→ $tag ships without browser QC (qc=skip, the owner's call)"
    qc_receipt skip "$tag" || die "could not record that $tag skipped browser QC; nothing deployed"
else
    qc_receipt verify "$tag" || die "browser QC approval is missing or does not match $tag and its pins"
fi
bash scripts/deploy-prod.sh "$tag" || die "deploying $tag failed; nothing promoted. Roll back: make deploy-prod ref=$prod_tag"

# ─── 5. health ──────────────────────────────────────────
http_200() { [ "$(curl -s -o /dev/null --max-time 20 -w '%{http_code}' "$1")" = 200 ]; }
json_ok() { curl -fsS --max-time 20 "$1" | grep -Eq '"ok"[[:space:]]*:[[:space:]]*true'; }
strelitzia_api() { $PROD exec -T strelitzia curl -fsS http://127.0.0.1:8000/strelitzia/dashboard/api/health; }
check() {  # check <label> <command...>: up to 6 tries, $health_wait s apart
    local label=$1 try
    shift
    for ((try = 1; ; try++)); do
        if "$@" >/dev/null 2>&1; then
            echo "  ✓ $label"
            return 0
        fi
        if [ "$try" -ge 6 ]; then
            echo "  ✗ $label"
            return 1
        fi
        sleep "$health_wait"
    done
}
echo "→ Health checks"
check "$site/healthz" http_200 "$site/healthz" \
    && check "strelitzia api/health" strelitzia_api \
    && check "$site/strelitzia/privacy" http_200 "$site/strelitzia/privacy" \
    && check "$site/wordle/api/health" json_ok "$site/wordle/api/health" \
    && check "$site/wishlists/api/health" json_ok "$site/wishlists/api/health" \
    || die "a health check failed; nothing promoted. Roll back: make deploy-prod ref=$prod_tag"

# ─── 6. promote what moved ──────────────────────────────
for i in "${!promotes[@]}"; do
    # shellcheck disable=SC2086  # "repo tag"
    versions promote ${promotes[$i]} || {
        left=$(printf 'scripts/agent/versions.py promote %s; ' "${promotes[@]:$i}")
        die "$tag is on prod, but a promote failed. Still to run: ${left%; }"
    }
done
summary=$(for p in ${pins[@]+"${pins[@]}"}; do echo "$p"; done | paste -sd, - | sed 's/,/, /g')
echo "✓ $tag on prod${summary:+: $summary}${no_qc:+ ($tag shipped${no_qc})}"
