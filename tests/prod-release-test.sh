#!/usr/bin/env bash
# scripts/prod-release.sh and scripts/prod-changes.sh against temp repos: three origins (engineerfamily tags pin
# different Strelitzia and Wordle tags), "prod" checkouts at older tags, and logging stubs for gh, scripts/agent, curl
# and docker on PATH, and an engineerfamily-deploy stub ($DEPLOY). Never touches /srv, the real gh or the real versions.py. One `ok` line per case; exits non-zero on the first failure.
set -euo pipefail
cd "$(dirname "$0")/.."
src=$PWD
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
fail() { echo "FAIL $*" >&2; exit 1; }

export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=$tmp/gitconfig
git config --global user.name test
git config --global user.email test@example.com
git config --global init.defaultBranch main
git config --global advice.detachedHead false
git config --global commit.gpgsign false
git config --global tag.gpgsign false

commit() {  # commit <dir> <message> [tag]
    echo "$2" >>"$1/log.txt"
    git -C "$1" add -A
    git -C "$1" commit -qm "$2"
    [ -z "${3:-}" ] || git -C "$1" tag -a "$3" -m "$3"
}
pins() {  # pins <dir> <strelitzia tag> <wordle tag>
    printf '[strelitzia]\nrepo = "SiddharthEngineer/Strelitzia"\ntag = "%s"\nservice = "strelitzia"\n\n' "$2" >"$1/components.toml"
    printf '[wordle]\nrepo = "SiddharthEngineer/Wordle"\ntag = "%s"\nservice = "wordle"\n' "$3" >>"$1/components.toml"
}
publish() {  # publish <work dir> <bare origin>
    git init -q --bare "$2"
    git -C "$1" remote add origin "$2"
    git -C "$1" push -q --tags origin main
}

# Children: Strelitzia v1.0.0 v1.1.0 v1.2.0 (v1.2.0 not pinned by any tag), Wordle v1.0.0 v1.0.1.
for child in Strelitzia Wordle; do git init -q "$tmp/work-$child"; done
commit "$tmp/work-Strelitzia" "strelitzia one" v1.0.0
commit "$tmp/work-Strelitzia" "strelitzia two (#11)" v1.1.0
commit "$tmp/work-Strelitzia" "strelitzia three (#12)" v1.2.0
commit "$tmp/work-Wordle" "wordle one" v1.0.0
commit "$tmp/work-Wordle" "wordle two (#5)" v1.0.1
# engineerfamily: v1.0.0 (s 1.0.0, w 1.0.0), v1.1.0 (s 1.1.0), v1.2.0 (s 1.1.0, w 1.0.1), then one untagged commit.
ef=$tmp/work-ef
git init -q "$ef"
pins "$ef" v1.0.0 v1.0.0; commit "$ef" "site one" v1.0.0
pins "$ef" v1.1.0 v1.0.0; commit "$ef" "Pin strelitzia v1.1.0 (#20)" v1.1.0
pins "$ef" v1.1.0 v1.0.1; commit "$ef" "Pin wordle v1.0.1 (#21)" v1.2.0
commit "$ef" "site after (#22)"
for r in Strelitzia Wordle ef; do publish "$tmp/work-$r" "$tmp/$r.git"; done

# Dev clones (the engineerfamily one runs the scripts under test) and "prod" checkouts at v1.0.0.
git clone -q "$tmp/ef.git" "$tmp/dev-ef"
mkdir -p "$tmp/dev-ef/scripts"
cp scripts/prod-changes.sh scripts/prod-release.sh scripts/deploy-prod.sh scripts/components.py "$tmp/dev-ef/scripts/"
for child in Strelitzia Wordle; do
    git clone -q "$tmp/$child.git" "$tmp/dev-$child"
    git clone -q "$tmp/$child.git" "$tmp/$child-prod"
    git -C "$tmp/$child-prod" checkout -q --detach v1.0.0
done
git clone -q "$tmp/ef.git" "$tmp/ef-prod"
export STRELITZIA_DEV_DIR=$tmp/dev-Strelitzia WORDLE_DEV_DIR=$tmp/dev-Wordle
export STRELITZIA_PROD_DIR=$tmp/Strelitzia-prod WORDLE_PROD_DIR=$tmp/Wordle-prod

# Stubs: each logs its call to $CALLS. FAKE_RELEASE is prod's full release; FAKE_SYNC_FAIL a repo whose sync exits 3;
# FAKE_CURL_FAIL a URL part that never answers. `gh pr checks --json` runs the script's own --jq filter (real jq) on
# FAKE_CHECKS: by default CI passed and Review is still pending, as with an offline ef-review runner (never a gate);
# FAKE_CI_RED fails CI. `gh pr merge`
# really merges the PR's branch into $EF_ORIGIN's main, and `versions sync engineerfamily` tags an untagged release-pins
# merge there with $FAKE_NEXT_TAG, as the real one would once push CI is green. FAKE_PUSH_CI_RED fails `gh run watch`.
mkdir "$tmp/bin"
cat >"$tmp/bin/gh" <<'EOF'
#!/usr/bin/env bash
echo "gh $*" >>"$CALLS"
arg() { local want=$1; shift; while [ $# -gt 1 ]; do [ "$1" != "$want" ] || { echo "$2"; return; }; shift; done; }
case "$1 $2" in
    "auth status") ;;
    "release list") echo "${FAKE_RELEASE:-}" ;;
    "run list") if [[ " $* " == *" --event "* ]]; then echo 42; else echo 41; fi ;;
    "pr create") arg --head "$@" >"$CALLS.head"; echo "https://github.com/SiddharthEngineer/engineerfamily/pull/99" ;;
    "pr checks")
        ci=pass; [ -z "${FAKE_CI_RED:-}" ] || ci=fail
        checks=${FAKE_CHECKS:-'[{"name":"validate","workflow":"CI","bucket":"'$ci'"},{"name":"review","workflow":"Review","bucket":"pending"}]'}
        jq -r "$(arg --jq "$@")" <<<"$checks" ;;
    "pr merge")
        branch=$(cat "$CALLS.head") d=$(mktemp -d)
        git clone -q "$EF_ORIGIN" "$d/c"
        git -C "$d/c" merge -q --no-ff -m "Merge pull request #99 from SiddharthEngineer/$branch" "origin/$branch"
        git -C "$d/c" push -q origin main ":$branch"
        rm -rf "$d" ;;
    "pr view") if [[ " $* " == *" labels "* ]]; then echo "claude-ok, codex-ok, review-ok"; else git -C "$EF_ORIGIN" rev-parse main; fi ;;
    "run watch") [ -z "${FAKE_PUSH_CI_RED:-}" ] || exit 1 ;;
    "api "*|"label create") ;;
    *) echo "gh stub: unexpected $*" >&2; exit 1 ;;
esac
EOF
# scripts/agent/versions.py and qc_receipt.py ($EF_AGENT_DIR): one python stub, copied under both names, that logs its
# call as `versions …` / `qc_receipt …`. FAKE_QC_RC is the exit code of `qc_receipt verify`.
mkdir "$tmp/agent"
cat >"$tmp/agent/versions.py" <<'EOF'
import os, subprocess, sys
name, args = os.path.basename(__file__)[:-3], sys.argv[1:]
with open(os.environ["CALLS"], "a") as f:
    f.write(" ".join([name, *args]) + "\n")
if name == "qc_receipt" and args[:1] == ["verify"]:
    sys.exit(int(os.environ.get("FAKE_QC_RC") or 0))
if name == "versions" and args[:2] == ["sync", os.environ.get("FAKE_SYNC_FAIL") or "none"]:
    sys.exit(3)
if name == "versions" and args == ["sync", "engineerfamily"]:
    git = ["git", "-C", os.environ["EF_ORIGIN"]]
    subject = subprocess.run(git + ["log", "-1", "--format=%s", "main"], capture_output=True, text=True).stdout
    tagged = subprocess.run(git + ["tag", "--points-at", "main"], capture_output=True, text=True).stdout.strip()
    if "/release/pins-" in subject and not tagged:
        tag = os.environ["FAKE_NEXT_TAG"]
        subprocess.run(git + ["tag", "-a", tag, "-m", tag, "main"], check=True)
EOF
cp "$tmp/agent/versions.py" "$tmp/agent/qc_receipt.py"
cat >"$tmp/bin/curl" <<'EOF'
#!/usr/bin/env bash
echo "curl $*" >>"$CALLS"
url=${!#}
if [ -n "${FAKE_CURL_FAIL:-}" ] && [[ $url == *"$FAKE_CURL_FAIL"* ]]; then
    [[ " $* " == *" -w "* ]] && echo 502
    exit 22
fi
if [[ " $* " == *" -w "* ]]; then echo 200; else echo '{"ok": true, "words": 5}'; fi
EOF
cat >"$tmp/bin/docker" <<'EOF'
#!/usr/bin/env bash
echo "docker $*" >>"$CALLS"
EOF
# engineerfamily-deploy: `deploy prod` checks $PROD_DIR out at origin/prod, as the real one does; FAKE_DEPLOY_FAIL fails it.
cat >"$tmp/bin/ef-deploy" <<'EOF'
#!/usr/bin/env bash
echo "ef-deploy $*" >>"$CALLS"
[ "$1" != deploy ] || [ -z "${FAKE_DEPLOY_FAIL:-}" ] || exit 1
[ "$1" != deploy ] || { git -C "$PROD_DIR" fetch -q --prune --force origin && git -C "$PROD_DIR" checkout -q -B prod origin/prod; }
EOF
chmod +x "$tmp/bin/"*
export PATH=$tmp/bin:$PATH GH=$tmp/bin/gh DEPLOY=$tmp/bin/ef-deploy PROD_DIR=$tmp/ef-prod HEALTH_WAIT=0 PROD="docker compose -p engineerfamily-test"
export CALLS=$tmp/calls.log EF_ORIGIN=$tmp/ef.git FAKE_NEXT_TAG=v1.3.0 EF_AGENT_DIR=$tmp/agent

release() {  # release <answer> <args...>: run prod-release.sh with a fresh call log; output in $out, exit code in $rc
    : >"$CALLS"
    rc=0
    out=$(echo "$1" | bash "$tmp/dev-ef/scripts/prod-release.sh" "${@:2}" 2>&1) || rc=$?
}
calls() { grep -c -- "$1" "$CALLS" || true; }
expect() {  # expect <case> <condition text> <test...>
    local name=$1 what=$2; shift 2
    "$@" || fail "$name: $what
--- output (exit $rc) ---
$out
--- calls ---
$(cat "$CALLS")"
}
deployed() {  # deployed <tag>: one local deploy, and origin/prod and the prod checkout are at <tag>
    local want
    want=$(git -C "$EF_ORIGIN" rev-parse "$1^{commit}")
    [ "$(calls 'ef-deploy deploy prod')$(calls 'ef-deploy status prod')" = 11 ] \
        && [ "$(git -C "$EF_ORIGIN" rev-parse prod)" = "$want" ] && [ "$(git -C "$PROD_DIR" rev-parse HEAD)" = "$want" ]
}
has() { grep -qF -- "$1" <<<"$out"; }
lacks() { ! grep -qF -- "$1" <<<"$out"; }

export FAKE_RELEASE=v1.0.0

# (a) only Strelitzia's pin moved: one deploy, then promotes for engineerfamily and strelitzia only.
release y v1.1.0
expect a "exit 0" [ "$rc" = 0 ]
expect a "one deploy" deployed v1.1.0
expect a "promote engineerfamily" [ "$(calls 'versions promote engineerfamily v1.1.0')" = 1 ]
expect a "promote strelitzia" [ "$(calls 'versions promote strelitzia v1.1.0')" = 1 ]
expect a "no wordle promote" [ "$(calls 'versions promote wordle')" = 0 ]
expect a "health checks ran" [ "$(calls 'docker compose -p engineerfamily-test exec -T strelitzia curl')" = 1 ]
expect a "summary" has "✓ v1.1.0 on prod: strelitzia v1.1.0, wordle v1.0.0"
expect a "preview" has "strelitzia: v1.0.0 → v1.1.0"
echo "ok  (a) only strelitzia moved: deploy, promote engineerfamily + strelitzia"

# (b) v=v1.2.0 with a Strelitzia tag newer than its pin: ships the pins as tagged, no release-pins PR.
release y v1.2.0
expect b "exit 0" [ "$rc" = 0 ]
expect b "deploy v1.2.0" deployed v1.2.0
expect b "promotes" [ "$(calls 'versions promote engineerfamily v1.2.0')$(calls 'versions promote strelitzia v1.1.0')$(calls 'versions promote wordle v1.0.1')" = 111 ]
expect b "no PR" [ "$(calls 'gh pr ')" = 0 ]
expect b "not in it" has "site after (#22)"
expect b "wordle log" has "wordle two (#5)"
expect b "names the newer tag" has "newer tag, not in v1.2.0: v1.2.0 (make prod-release without v= pins it)"
echo "ok  (b) v= ships the tag's pins: no release-pins PR"

# (c) answer n: no deploy, no promote.
release n v1.2.0
expect c "exit non-zero" [ "$rc" != 0 ]
expect c "prompt" has "Ship v1.2.0 to prod? [y/N]"
expect c "no deploy" [ "$(calls 'ef-deploy deploy')" = 0 ]
expect c "no promote" [ "$(calls 'versions promote')" = 0 ]
echo "ok  (c) answer n: nothing deployed or promoted"

# (d) a health check fails: no promote, and the rollback hint names prod's old tag.
FAKE_CURL_FAIL=wordle/api/health release y v1.2.0
expect d "exit non-zero" [ "$rc" != 0 ]
expect d "deployed" [ "$(calls 'ef-deploy deploy')" = 1 ]
expect d "6 tries" [ "$(calls 'wordle/api/health')" = 6 ]
expect d "no promote" [ "$(calls 'versions promote')" = 0 ]
expect d "rollback hint" has "make deploy-prod ref=v1.0.0"
echo "ok  (d) health check fails: nothing promoted, rollback hint names v1.0.0"

# (e) a target older than prod's tag is refused before the prompt.
FAKE_RELEASE=v1.1.0 release y v1.0.0
expect e "exit non-zero" [ "$rc" != 0 ]
expect e "refused" has "v1.0.0 is older than prod's v1.1.0"
expect e "no prompt" lacks "Ship v1.0.0"
expect e "no deploy" [ "$(calls 'ef-deploy deploy')$(calls 'versions promote')" = 00 ]
echo "ok  (e) older target refused before the prompt"

# (f) sync exits 3 for wordle: stops with the M4 hint.
FAKE_SYNC_FAIL=wordle release y
expect f "exit non-zero" [ "$rc" != 0 ]
expect f "M4 hint" has "wordle is waiting for a promote"
expect f "M4" has "ROADMAP M4"
expect f "no prompt" lacks "Ship "
expect f "no deploy" [ "$(calls 'ef-deploy deploy')" = 0 ]
echo "ok  (f) sync exit 3 for wordle: stops with the M4 hint"

# (g) --dry-run (make prod-release dry=1) with Strelitzia v1.2.0 newer than main's pin: sync --dry-run, the preview
# and the release-pins commands; no branch, PR, deploy or promote.
release y --dry-run
expect g "exit 0" [ "$rc" = 0 ]
expect g "sync dry" [ "$(calls 'versions sync .* --dry-run')" = 4 ]
expect g "no prompt" lacks "Ship "
expect g "preview" has "strelitzia: v1.0.0 → v1.2.0 (newest tag, pinned by this release)"
expect g "target main" has "engineerfamily: v1.0.0 → main"
expect g "lists the set" has "set strelitzia tag v1.2.0"
expect g "lists the PR" has "pr create --repo SiddharthEngineer/engineerfamily --base main"
expect g "lists browser QC" has "Stage <new tag> for browser QC"
expect g "lists the push CI wait" has "run watch <the merge's push CI run> --exit-status"
expect g "nothing made" [ "$(calls 'ef-deploy')$(calls 'versions promote')$(calls 'gh pr ')" = 000 ]
expect g "no deployment step" lacks "scripts/deploy-prod.sh <new tag>"
expect g "no branch" [ -z "$(git -C "$tmp/ef.git" branch --list 'release/*')" ]
expect g "no worktree" [ "$(git -C "$tmp/dev-ef" worktree list | wc -l)" = 1 ]
echo "ok  (g) dry run: preview and commands, no branch, PR, deploy or promote"

# (h) the plan lines: a tag as tagged, and the next release (strelitzia moves to its newest tag).
out=$(bash "$tmp/dev-ef/scripts/prod-changes.sh" --plan v1.2.0 2>&1)
expect h "tag plan" [ "$out" = "$(printf 'engineerfamily\tv1.0.0\tv1.2.0\tnew\nstrelitzia\tv1.0.0\tv1.1.0\tnew\tpin\nwordle\tv1.0.0\tv1.0.1\tnew\tpin')" ]
out=$(bash "$tmp/dev-ef/scripts/prod-changes.sh" --plan 2>&1)
expect h "next plan" [ "$out" = "$(printf 'engineerfamily\tv1.0.0\tmain\tnew\nstrelitzia\tv1.0.0\tv1.2.0\tnew\tmove\nwordle\tv1.0.0\tv1.0.1\tnew\tpin')" ]
echo "ok  (h) plan lines: as tagged, and the next release's move"

# (i) red CI on the release-pins PR: stops naming the PR; nothing merged, deployed or promoted.
main_before=$(git -C "$tmp/ef.git" rev-parse main)
FAKE_CI_RED=1 release y
expect i "exit non-zero" [ "$rc" != 0 ]
expect i "names the PR" has "CI on release-pins PR #99 is not green"
expect i "PR made" [ "$(calls 'gh pr create')" = 1 ]
expect i "not merged" [ "$(calls 'gh pr merge')$(git -C "$tmp/ef.git" rev-parse main)" = "0$main_before" ]
expect i "nothing deployed" [ "$(calls 'ef-deploy deploy')$(calls 'versions promote')" = 00 ]
expect i "worktree removed" [ "$(git -C "$tmp/dev-ef" worktree list | wc -l)" = 1 ]
git -C "$tmp/ef.git" for-each-ref --format='%(refname:short)' 'refs/heads/release/' | xargs -r git -C "$tmp/ef.git" branch -qD
echo "ok  (i) red CI: stops at the PR, nothing deployed or promoted"

# (i2) only Review reported, no CI check: never merged as if CI had passed.
CI_WAIT_TRIES=2 CI_WAIT_SECS=0 FAKE_CHECKS='[{"name":"review","workflow":"Review","bucket":"pass"}]' release y
expect i2 "exit non-zero" [ "$rc" != 0 ]
expect i2 "names the PR" has "no passing CI on release-pins PR #99"
expect i2 "not merged" [ "$(calls 'gh pr merge')$(git -C "$tmp/ef.git" rev-parse main)" = "0$main_before" ]
git -C "$tmp/ef.git" for-each-ref --format='%(refname:short)' 'refs/heads/release/' | xargs -r git -C "$tmp/ef.git" branch -qD
echo "ok  (i2) no CI check: stops at the PR, nothing merged"

# (j) the release: one PR changing only Strelitzia's tag line, merged, tagged v1.3.0, deployed, then promoted. Its
# Review check never finishes (the fake's default): advisory, so the release still goes ahead.
release y
expect j "exit 0" [ "$rc" = 0 ]
expect j "pending Review is no gate" has "→ PR #99 review: claude-ok, codex-ok, review-ok"
expect j "prompt" has "Prepare a candidate (Release pins: strelitzia v1.2.0)? [y/N]"
expect j "one PR" [ "$(calls 'gh pr create')$(calls 'gh pr merge 99 --repo SiddharthEngineer/engineerfamily --merge --delete-branch')" = 11 ]
expect j "title and label" [ "$(calls 'gh pr create .*--label release-pins --title Release pins: strelitzia v1.2.0 ')" = 1 ]
expect j "only the tag line" [ "$(git -C "$tmp/ef.git" diff main^1 main | grep -E '^[-+][^-+]')" = "$(printf -- '-tag = "v1.1.0"\n+tag = "v1.2.0"')" ]
expect j "candidate only" [ "$(calls 'ef-deploy deploy')$(calls 'versions promote')" = 00 ]
expect j "waits for the merge's push CI" [ "$(calls 'gh run list .*--commit .*--event push')$(calls 'gh run watch 42 ')" = 11 ]
expect j "tags after push CI" [ "$(grep -e 'gh run watch' -e '^versions sync engineerfamily$' "$CALLS" | tail -n 1)" = "versions sync engineerfamily" ]
expect j "candidate ready" has "Candidate v1.3.0 is ready for browser QC. After approval, run make prod-release v=v1.3.0."
FAKE_QC_RC=1 release y v1.3.0
expect j "unapproved candidate is blocked" [ "$rc" != 0 ]
expect j "blocked before deploy" [ "$(calls 'ef-deploy deploy')" = 0 ]
release y v1.3.0
expect j "approval checked" [ "$(calls 'qc_receipt verify v1.3.0')" = 1 ]
expect j "deploy v1.3.0" deployed v1.3.0
expect j "promotes" [ "$(calls 'versions promote engineerfamily v1.3.0')$(calls 'versions promote strelitzia v1.2.0')$(calls 'versions promote wordle v1.0.1')" = 111 ]
expect j "summary" has "✓ v1.3.0 on prod: strelitzia v1.2.0, wordle v1.0.1"
expect j "branch deleted" [ -z "$(git -C "$tmp/ef.git" for-each-ref 'refs/heads/release/')" ]
echo "ok  (j) release: one release-pins PR (tag line only), merged, tagged v1.3.0, deployed, promoted"

# (k) Strelitzia v1.3.0 appears but main holds Strelitzia, and prod runs main's tag and pins: nothing to ship.
commit "$tmp/work-Strelitzia" "strelitzia four (#13)" v1.3.0
git -C "$tmp/work-Strelitzia" push -q --tags origin main
git -C "$ef" pull -q --no-rebase origin main
sed -i '/^service = "strelitzia"/a hold = "waiting on a fix"' "$ef/components.toml"
commit "$ef" "Hold strelitzia (#23)" v1.4.0
git -C "$ef" push -q --tags origin main
git -C "$tmp/Strelitzia-prod" fetch -q --tags
git -C "$tmp/Strelitzia-prod" checkout -q --detach v1.2.0
git -C "$tmp/Wordle-prod" checkout -q --detach v1.0.1
FAKE_RELEASE=v1.4.0 release y
expect k "exit 0" [ "$rc" = 0 ]
expect k "nothing" has "Nothing to ship: prod runs v1.4.0 and its pins."
expect k "held" has "held: strelitzia (waiting on a fix)"
expect k "no PR or deploy" [ "$(calls 'gh pr ')$(calls 'ef-deploy deploy')" = 00 ]
echo "ok  (k) hold respected; nothing newer: Nothing to ship"
out=$(bash "$tmp/dev-ef/scripts/prod-changes.sh" v1.4.0 2>&1)
expect k "v= shows the hold" has "held: waiting on a fix"
expect k "v= no pin hint for a held child" lacks "newer tag, not in v1.4.0: v1.3.0"
echo "ok  (k) prod-changes v=: a held child shows the hold, not the pin hint"

# (l) the deploy fails: nothing promoted, and the rollback hint names prod's tag.
FAKE_RELEASE=v1.0.0 FAKE_DEPLOY_FAIL=1 release y v1.4.0
expect l "exit non-zero" [ "$rc" != 0 ]
expect l "deploy tried" [ "$(calls 'ef-deploy deploy prod')" = 1 ]
expect l "no health checks or promote" [ "$(calls 'curl')$(calls 'versions promote')" = 00 ]
expect l "rollback hint" has "deploying v1.4.0 failed; nothing promoted. Roll back: make deploy-prod ref=v1.0.0"
echo "ok  (l) deploy fails: nothing promoted, rollback hint"

# (m) deploy-prod.sh alone (make deploy-prod): a tag rolls prod back; a sha or unknown name is refused before any push.
: >"$CALLS"
rc=0; out=$(bash "$tmp/dev-ef/scripts/deploy-prod.sh" v1.1.0 2>&1) || rc=$?
expect m "exit 0" [ "$rc" = 0 ]
expect m "deployed v1.1.0" deployed v1.1.0
expect m "no promote" [ "$(calls 'versions promote')" = 0 ]
for bad in "$(git -C "$EF_ORIGIN" rev-parse 'v1.0.0^{commit}')" nope; do
    : >"$CALLS"
    rc=0; out=$(bash "$tmp/dev-ef/scripts/deploy-prod.sh" "$bad" 2>&1) || rc=$?
    expect m "refuses $bad" [ "$rc" != 0 ]
    expect m "names it" has "is not a tag or branch on origin"
    expect m "no deploy" [ "$(calls 'ef-deploy')" = 0 ]
    expect m "prod unmoved" [ "$(git -C "$EF_ORIGIN" rev-parse prod)" = "$(git -C "$EF_ORIGIN" rev-parse 'v1.1.0^{commit}')" ]
done
echo "ok  (m) deploy-prod.sh: a tag deploys without promoting; a sha or unknown ref is refused"

# (n) qc=skip with v=: no receipt check, the skip is recorded before the deploy, and the prompt and summary say so.
FAKE_RELEASE=v1.1.0 release y --skip-qc v1.4.0
expect n "exit 0" [ "$rc" = 0 ]
expect n "prompt" has "Ship v1.4.0 to prod without browser QC? [y/N]"
expect n "no receipt check" [ "$(calls 'qc_receipt verify')" = 0 ]
expect n "skip recorded before deploy" [ "$(grep -n -e 'qc_receipt skip v1.4.0' -e 'ef-deploy deploy' "$CALLS" | cut -d: -f2- | head -n 1)" = "qc_receipt skip v1.4.0" ]
expect n "deploy v1.4.0" deployed v1.4.0
expect n "summary" has "(v1.4.0 shipped without browser QC)"
echo "ok  (n) qc=skip v=: ships without a receipt check, records the skip"

# (o) qc=skip without v=, Wordle v1.0.2 newer than main's pin: the dry run lists the deploy (no QC stop), then the real
# run makes the release-pins PR, tags v1.5.0 and ships it in one go.
commit "$tmp/work-Wordle" "wordle three (#6)" v1.0.2
git -C "$tmp/work-Wordle" push -q --tags origin main
FAKE_RELEASE=v1.4.0 release y --dry-run --skip-qc
expect o "dry exit 0" [ "$rc" = 0 ]
expect o "dry: no QC stop" lacks "Stage <new tag> for browser QC"
expect o "dry: lists skip and deploy" has "qc_receipt.py skip <new tag>"
expect o "dry: nothing made" [ "$(calls 'ef-deploy')$(calls 'gh pr ')" = 00 ]
FAKE_RELEASE=v1.4.0 FAKE_NEXT_TAG=v1.5.0 release y --skip-qc
expect o "exit 0" [ "$rc" = 0 ]
expect o "prompt" has "Prepare a candidate (Release pins: wordle v1.0.2) and ship it to prod without browser QC? [y/N]"
expect o "one PR" [ "$(calls 'gh pr create')$(calls 'gh pr merge')" = 11 ]
expect o "no candidate stop" lacks "is ready for browser QC"
expect o "skip recorded" [ "$(calls 'qc_receipt skip v1.5.0')$(calls 'qc_receipt verify')" = 10 ]
expect o "deploy v1.5.0" deployed v1.5.0
expect o "promotes" [ "$(calls 'versions promote engineerfamily v1.5.0')$(calls 'versions promote wordle v1.0.2')" = 11 ]
echo "ok  (o) qc=skip without v=: release-pins PR, tag, deploy in one run"
