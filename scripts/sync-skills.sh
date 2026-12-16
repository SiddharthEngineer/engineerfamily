#!/usr/bin/env bash
# Copy the agent skills from .claude/skills (Claude Code, the source of truth) to .agents/skills (Codex), so both apps
# run the same /plan, /implement, /ship, /deploy, /preprod, /qc and /status. A copy, not a symlink: symlinks need Developer Mode
# on Windows. scripts/validate.sh fails if the two differ.
set -euo pipefail
cd "$(dirname "$0")/.."
rm -rf .agents/skills
mkdir -p .agents
cp -R .claude/skills .agents/skills
echo "synced $(find .agents/skills -name SKILL.md | wc -l | tr -d ' ') skills to .agents/skills"
