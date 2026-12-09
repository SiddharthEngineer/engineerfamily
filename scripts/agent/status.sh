#!/usr/bin/env bash
# One screen of Engineer Family state for /status: open PRs in the site and child repos (CI, review, QC labels),
# what preprod runs, and the release position. Read-only. Needs gh (authenticated); jq is not needed (gh --jq).
#
#   scripts/agent/status.sh [--no-vps]
#
# Preprod is read over `ssh vps` unless this is the VPS (/srv/engineerfamily-preprod exists) or --no-vps is given.
set -uo pipefail

here=$(cd "$(dirname "$0")/../.." && pwd)
site=SiddharthEngineer/engineerfamily
vps=1
[ "${1:-}" = --no-vps ] && vps=0

repos=("$site")
while IFS= read -r r; do repos+=("$r"); done < <(sed -n 's/^repo *= *"\(.*\)"/\1/p' "$here/components.toml")

# One line per PR: #n  CI  review  qc  age  title [branch]
pr_lines() {
    gh pr list --repo "$1" --state open --limit 30 \
        --json number,title,headRefName,isDraft,labels,statusCheckRollup,updatedAt --jq '
        def ci: [.statusCheckRollup[]? | (.conclusion // .state // "PENDING")] as $s
            | if ($s | length) == 0 then "—"
              elif any($s[]; . == "FAILURE" or . == "ERROR" or . == "TIMED_OUT" or . == "CANCELLED") then "✗"
              elif all($s[]; . == "SUCCESS" or . == "SKIPPED" or . == "NEUTRAL") then "✓"
              else "…" end;
        def has($l): any(.labels[]?; .name == $l);
        def review: if has("review-changes") then "changes" elif has("review-ok") then "ok" else "—" end;
        def qc: if has("qc-failed") then "failed" elif has("qc-passed") then "passed"
                elif has("qc-requested") then "queued" else "—" end;
        .[] | "  #\(.number)\t\(ci)\t\(review)\t\(qc)\(if has("on-preprod") then "*" else "" end)\t\(.updatedAt[:10])\t\(if .isDraft then "[draft] " else "" end)\(.title[:60]) [\(.headRefName)]"'
}

echo "Open PRs (CI ✓/✗/…, review, QC; * = on preprod now)"
any=0
for r in "${repos[@]}"; do
    out=$(pr_lines "$r" 2>&1) || { echo "${r#*/}: gh failed: $out"; continue; }
    [ -n "$out" ] || continue
    any=1
    echo "${r#*/}"
    printf '%s\n' "$out" | column -t -s $'\t' 2>/dev/null || printf '%s\n' "$out"
done
[ "$any" = 1 ] || echo "  none"

queued=0
for r in "${repos[@]}"; do
    n=$(gh pr list --repo "$r" --state open --label qc-requested --json number --jq length 2>/dev/null || echo 0)
    queued=$((queued + n))
done
echo
echo "QC queue: $queued PR(s) labelled qc-requested"

echo
echo "Preprod"
remote() { if [ -d /srv/engineerfamily-preprod ]; then bash -c "$1"; else ssh -o ConnectTimeout=8 -o BatchMode=yes vps "$1"; fi; }
if [ "$vps" = 1 ]; then
    remote '
        n=$(docker ps --filter label=com.docker.compose.project=engineerfamily-preprod --format x | wc -l)
        if [ "$n" -gt 0 ]; then echo "  up ($n containers)"; else echo "  down"; fi
        for c in engineerfamily Strelitzia Wordle xmas-gifts; do
            d=/srv/$c-preprod
            [ -d "$d" ] && printf "  %-15s %s\n" "$c" "$(git -C "$d" log -1 --format="%h %ad %s" --date=format:%m-%d\ %H:%M | cut -c1-70)"
        done' 2>&1 | sed 's/^ssh: .*/  (VPS unreachable)/'
else
    echo "  (skipped)"
fi

echo
echo "Release"
git -C "$here" fetch -q --tags origin 2>/dev/null
newest=$(git -C "$here" tag -l 'v*.*.*' --sort=-v:refname | head -n 1)
latest=$(gh release view --repo "$site" --json tagName --jq .tagName 2>/dev/null || echo "?")
ahead=$(git -C "$here" rev-list --count "${newest:-HEAD}..origin/main" 2>/dev/null || echo "?")
echo "  newest tag $newest, Latest (prod) release $latest, $ahead commit(s) on main since $newest"
open_rqc=$(gh issue list --repo "$site" --label release-qc --state open --json number,title --jq '.[] | "  open: #\(.number) \(.title)"' 2>/dev/null)
[ -z "$open_rqc" ] || echo "$open_rqc"
