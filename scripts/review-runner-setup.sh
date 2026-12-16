#!/usr/bin/env bash
# Set up the self-hosted `ef-review` GitHub Actions runner on the VPS: the PR reviewer (.github/workflows/review.yml,
# scripts/agent/review.py) runs Claude Code and Codex there on the owner's subscriptions. The owner runs this; agents
# never do (root steps, sign-ins). Steps, in order (agents/DEPLOY.md "Review runner"):
#
#   sudo scripts/review-runner-setup.sh user                     # create ghrunner, keep it out of docker, /srv, ~dev
#   sudo scripts/review-runner-setup.sh clis                     # install claude and codex for ghrunner
#   sudo -iu ghrunner codex login --device-auth                  # the owner signs Codex in (ChatGPT)
#   sudo -iu ghrunner claude setup-token                         # the owner copies the token it prints, then:
#   sudo scripts/review-runner-setup.sh save-claude-token        # paste it (not echoed); ~ghrunner/.config/ef-review/env, 600
#   scripts/review-runner-setup.sh repo-settings <owner/repo>... # no sudo, on a machine whose gh is a repo admin (the PC)
#   gh api -X POST repos/<owner/repo>/actions/runners/registration-token --jq .token |   # on the PC, then:
#     ssh vps 'sudo bash ~/src/engineerfamily/scripts/review-runner-setup.sh install <owner/repo>'
#   sudo scripts/review-runner-setup.sh check                    # prove the isolation and the sign-ins
#
# repo-settings and the runner registration token need admin on the repo, which the VPS's gh token doesn't have, so
# both come from the PC; `install` reads the token from stdin (never argv or the screen), else asks the VPS's gh.
# A personal account can't share a runner between repos, so `install` registers one runner per repo (one repo per call
# when the token comes on stdin), each in ~ghrunner/runners/<repo>, all with the labels self-hosted,ef-review.
# Safe to run again.
set -euo pipefail

RUNNER_USER=ghrunner
RUNNER_HOME=/home/$RUNNER_USER
RUNNER_VERSION=${RUNNER_VERSION:-}   # empty: the newest actions/runner release
ENV_FILE=$RUNNER_HOME/.config/ef-review/env

die() { echo "error: $*" >&2; exit 1; }
need_root() { [ "$(id -u)" = 0 ] || die "run this step with sudo"; }
# gh as the owner who ran sudo (the dev user's gh login), never as root.
owner_gh() { local u=${SUDO_USER:-}; [ -n "$u" ] && [ "$u" != root ] || die "run with sudo from the owner's account"
             sudo -u "$u" -H gh "$@"; }

cmd_user() {
    need_root
    id "$RUNNER_USER" >/dev/null 2>&1 || useradd --create-home --shell /bin/bash "$RUNNER_USER"
    for g in docker srv sudo adm; do
        if id -nG "$RUNNER_USER" | tr ' ' '\n' | grep -qx "$g"; then gpasswd -d "$RUNNER_USER" "$g"; fi
    done
    chmod 700 "$RUNNER_HOME"
    # /srv is world-readable (the checkouts are 2775): a named-user ACL with no permissions shuts ghrunner out.
    setfacl -m "u:$RUNNER_USER:---" /srv
    for h in /home/*; do [ "$h" = "$RUNNER_HOME" ] || setfacl -m "u:$RUNNER_USER:---" "$h"; done
    # No SSH keys, no way in over SSH.
    rm -rf "$RUNNER_HOME/.ssh"
    passwd -l "$RUNNER_USER" >/dev/null
    echo "user $RUNNER_USER ready: groups $(id -nG "$RUNNER_USER"); /srv and other homes denied"
}

as_runner() { sudo -u "$RUNNER_USER" -H bash -lc "$1"; }

cmd_clis() {
    need_root
    # Claude Code (native installer, ~/.local/bin/claude) and Codex (npm package @openai/codex under ~/.local).
    as_runner 'mkdir -p ~/.local/bin
        grep -q "HOME/.local/bin" ~/.profile 2>/dev/null || echo "export PATH=\"\$HOME/.local/bin:\$PATH\"" >> ~/.profile
        export PATH="$HOME/.local/bin:$PATH"
        command -v claude >/dev/null 2>&1 || curl -fsSL https://claude.ai/install.sh | bash
        command -v codex >/dev/null 2>&1 || npm install -g --prefix "$HOME/.local" @openai/codex
        claude --version && codex --version'
}

cmd_save_claude_token() {
    need_root
    local token
    read -rsp "Paste the token from 'claude setup-token': " token; echo
    [ -n "$token" ] || die "empty token"
    sudo -u "$RUNNER_USER" mkdir -p "$(dirname "$ENV_FILE")"
    printf 'CLAUDE_CODE_OAUTH_TOKEN=%s\n' "$token" | sudo -u "$RUNNER_USER" sh -c "umask 077; cat > '$ENV_FILE'"
    chmod 700 "$(dirname "$ENV_FILE")"
    chmod 600 "$ENV_FILE"
    echo "saved to $ENV_FILE (mode 600)"
}

cmd_repo_settings() {
    [ $# -gt 0 ] || die "usage: $0 repo-settings <owner/repo>..."
    for repo in "$@"; do
        # Workflows from outside contributors wait for approval (fork PRs are also skipped by the job's `if`).
        gh api -X PUT "repos/$repo/actions/permissions/fork-pr-contributor-approval" \
            -f approval_policy=all_external_contributors
        # GITHUB_TOKEN is read-only unless a workflow asks (review.yml asks for pull-requests and issues write).
        gh api -X PUT "repos/$repo/actions/permissions/workflow" \
            -f default_workflow_permissions=read -F can_approve_pull_request_reviews=false
        echo "$repo: outside contributors need approval; default GITHUB_TOKEN read-only"
    done
}

latest_runner_version() {
    curl -fsSL https://api.github.com/repos/actions/runner/releases/latest | sed -n 's/.*"tag_name": *"v\([^"]*\)".*/\1/p'
}

cmd_install() {
    need_root
    [ $# -gt 0 ] || die "usage: sudo $0 install <owner/repo>..."
    id "$RUNNER_USER" >/dev/null 2>&1 || die "run '$0 user' first"
    local piped=
    if [ ! -t 0 ]; then
        [ $# -eq 1 ] || die "a piped registration token is for one repo; run install once per repo"
        read -r piped || true
    fi
    local version=${RUNNER_VERSION:-$(latest_runner_version)}
    [ -n "$version" ] || die "could not find the actions/runner version; set RUNNER_VERSION"
    local tarball=$RUNNER_HOME/runners/actions-runner-linux-x64-$version.tar.gz
    sudo -u "$RUNNER_USER" mkdir -p "$RUNNER_HOME/runners"
    [ -f "$tarball" ] || sudo -u "$RUNNER_USER" curl -fsSL -o "$tarball" \
        "https://github.com/actions/runner/releases/download/v$version/actions-runner-linux-x64-$version.tar.gz"
    for repo in "$@"; do
        local name=${repo#*/} dir=$RUNNER_HOME/runners/${repo#*/}
        if [ -f "$dir/.runner" ]; then echo "$repo: runner already registered in $dir"; continue; fi
        sudo -u "$RUNNER_USER" mkdir -p "$dir"
        sudo -u "$RUNNER_USER" tar -xzf "$tarball" -C "$dir"
        local token=$piped
        [ -n "$token" ] || token=$(owner_gh api -X POST "repos/$repo/actions/runners/registration-token" --jq .token) ||
            die "no registration token: pipe one from the PC (see --help); the VPS's gh is not a repo admin"
        (cd "$dir" && sudo -u "$RUNNER_USER" ./config.sh --unattended --replace \
            --url "https://github.com/$repo" --token "$token" \
            --name "ef-review-$(hostname -s)-$name" --labels ef-review --work _work)
        # PATH for jobs: the agents live in ~ghrunner/.local/bin.
        sudo -u "$RUNNER_USER" sh -c "echo '$RUNNER_HOME/.local/bin:/usr/local/bin:/usr/bin:/bin' > '$dir/.path'"
        (cd "$dir" && ./svc.sh install "$RUNNER_USER" && ./svc.sh start)
        echo "$repo: runner ef-review-$(hostname -s)-$name installed and started"
    done
}

cmd_check() {
    need_root
    local fail=0
    ok() { echo "PASS  $*"; }
    bad() { echo "FAIL  $*"; fail=1; }
    as() { sudo -u "$RUNNER_USER" -H bash -lc "$1" >/dev/null 2>&1; }
    id "$RUNNER_USER" >/dev/null 2>&1 || die "no $RUNNER_USER user"
    if id -nG "$RUNNER_USER" | tr ' ' '\n' | grep -qxE 'docker|srv|sudo'; then bad "groups: $(id -nG "$RUNNER_USER")"
    else ok "not in docker, srv or sudo"; fi
    if as 'ls /srv'; then bad "can list /srv"; else ok "no access to /srv"; fi
    if as 'ls /home/dev'; then bad "can list /home/dev"; else ok "no access to /home/dev"; fi
    if as 'docker ps'; then bad "can use docker"; else ok "no docker"; fi
    if as 'ls ~/.ssh/id_* || ls ~/.ssh/*.pem'; then bad "has SSH keys"; else ok "no SSH keys"; fi
    if as 'codex login status'; then ok "codex signed in"; else bad "codex not signed in (sudo -iu $RUNNER_USER codex login --device-auth)"; fi
    if [ -f "$ENV_FILE" ] && [ "$(stat -c %a "$ENV_FILE")" = 600 ] && grep -q '^CLAUDE_CODE_OAUTH_TOKEN=.' "$ENV_FILE"; then
        ok "claude token saved (mode 600)"
    elif as 'test -f ~/.claude/.credentials.json'; then ok "claude signed in (claude login)"
    else bad "no claude token ($0 save-claude-token)"; fi
    for svc in /etc/systemd/system/actions.runner.*.service; do
        [ -e "$svc" ] || { bad "no runner services ($0 install <repo>)"; break; }
        local unit; unit=$(basename "$svc")
        if systemctl is-active -q "$unit"; then ok "$unit active"; else bad "$unit not active"; fi
    done
    return $fail
}

case ${1:-} in
    user) cmd_user ;;
    clis) cmd_clis ;;
    save-claude-token) cmd_save_claude_token ;;
    repo-settings) shift; cmd_repo_settings "$@" ;;
    install) shift; cmd_install "$@" ;;
    check) cmd_check ;;
    -h|--help|"") sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//' ;;
    *) die "unknown step '$1' (see $0 --help)" ;;
esac
