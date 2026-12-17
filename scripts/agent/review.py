#!/usr/bin/env python3
"""PR review driver for the self-hosted `ef-review` runner: runs Claude Code and/or Codex headless on the checked-out PR
with read-only tools, validates their JSON verdicts, and is the only thing that writes to GitHub (one PR review per
agent, the per-agent labels and the overall `review-ok` / `review-changes` label that /ship, /status and status.sh read).

Usage: python3 scripts/agent/review.py --repo <owner/repo> --pr <n> [--label <label that triggered the run>]
                                       [--agents claude,codex] [--workdir <PR checkout>] [--dry-run]

Who reviews: the `review-claude` / `review-codex` / `review` (both) label that triggered the run, else `--agents`, else a
`Reviewers: claude|codex|both` line in the PR body, else both. Each agent gets the prompt in review-prompt.md (next to
this file) and must answer {verdict: ok|changes, summary, findings: [{path, line, severity: P0|P1, body}],
browser_checks: [...]}. A missing or invalid answer, a sign-in or usage-limit error or a timeout fails the run with the
reason only (never a transcript or a secret), and a failed run never sets `review-ok`.

Agents get no GitHub token: their environment is an allowlist (HOME, PATH, ...) plus CLAUDE_CODE_OAUTH_TOKEN for
Claude, read from the environment or ~/.config/ef-review/env (KEY=VALUE, mode 600). Codex uses its ChatGPT sign-in in
~/.codex/auth.json. --dry-run posts nothing and changes no labels: it prints what it would post. Standard library only.

Pin moves: when the PR changes a `tag` in components.toml, the driver (not the agents) clones each moved child repo
(public, no token) into .ef-review/children/<name>/ at its new tag and writes <name>.diff (commit log, --stat and diff
from the old tag), and the prompt asks the agents to review that child code too. Child findings go in the review body
(GitHub only takes inline comments on the PR's own diff). On a `release-pins` PR (made by `make prod-release`, which
waits on this job) a reviewer that fails is a warning, not a failed job, so it never blocks a release: the verdict is
reported, review-ok is still never set without every review.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROMPT = HERE / "review-prompt.md"
AGENTS = ("claude", "codex")
TITLES = {"claude": "Claude review", "codex": "Codex review"}
REQUEST_LABELS = {"review": AGENTS, "review-claude": ("claude",), "review-codex": ("codex",)}
OVERALL = ("review-ok", "review-changes")
LABELS = {  # name: (color, description); created when missing
    "review": ("fbca04", "Request a Claude and a Codex review"),
    "review-claude": ("fbca04", "Request a Claude review"),
    "review-codex": ("fbca04", "Request a Codex review"),
    "review-ok": ("0e8a16", "Every requested reviewer: no P0/P1 findings"),
    "review-changes": ("d93f0b", "A reviewer found P0/P1 issues"),
    "claude-ok": ("0e8a16", "Claude review: no P0/P1 findings"),
    "claude-changes": ("d93f0b", "Claude review: P0/P1 findings"),
    "codex-ok": ("0e8a16", "Codex review: no P0/P1 findings"),
    "codex-changes": ("d93f0b", "Codex review: P0/P1 findings"),
}
CLAUDE_MODEL = "claude-opus-5-5"
CLAUDE_TOOLS = ["Read", "Grep", "Glob", "Bash(git diff:*)", "Bash(git log:*)", "Bash(git show:*)",
                "Bash(python3 scripts/agent/gate.py:*)"]
CLAUDE_DENY = ["Bash(git diff --no-index:*)"]  # would read files outside the repo
ENV_KEEP = ("HOME", "PATH", "LANG", "LC_ALL", "USER", "LOGNAME", "TERM", "TMPDIR", "CODEX_HOME", "XDG_CONFIG_HOME")
ENV_FILE = Path.home() / ".config" / "ef-review" / "env"
TIMEOUT = int(os.environ.get("EF_REVIEW_TIMEOUT", "1500"))  # seconds per agent
BODY_LIMIT = 20000
SCRATCH_PREFIX = ".ef-review-"  # each run's own scratch dir inside the PR checkout (both agents can read it)
CHILD_PATH = re.compile(r"^\.ef-review-[^/]+/children/")
PINS_LABEL = "release-pins"
CHILD_URL = "https://github.com/{repo}"  # public child repos; tests point it at a local path

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["verdict", "summary", "findings", "browser_checks"],
    "properties": {
        "verdict": {"type": "string", "enum": ["ok", "changes"]},
        "summary": {"type": "string"},
        "findings": {"type": "array", "items": {
            "type": "object",
            "additionalProperties": False,
            "required": ["path", "line", "severity", "body"],
            "properties": {
                "path": {"type": "string"},
                "line": {"type": "integer"},
                "severity": {"type": "string", "enum": ["P0", "P1"]},
                "body": {"type": "string"},
            },
        }},
        "browser_checks": {"type": "array", "items": {"type": "string"}},
    },
}

SECRET_PATTERNS = re.compile(r"sk-ant-[A-Za-z0-9_-]{10,}|sk-[A-Za-z0-9_-]{20,}|gh[opsur]_[A-Za-z0-9]{20,}"
                             r"|github_pat_[A-Za-z0-9_]{20,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.")


class ReviewError(Exception):
    """An agent did not produce a usable review. The message is safe to print."""


# --- who reviews -------------------------------------------------------------------------------------------------

def parse_reviewers(text: str) -> tuple[str, ...] | None:
    """`claude`, `codex`, `both` (or `claude,codex`) -> agents; anything else -> None."""
    words = set(re.findall(r"[a-z]+", text.lower()))
    if not words or not words <= {"claude", "codex", "both", "and"}:
        return None
    if "both" in words:
        return AGENTS
    picked = tuple(a for a in AGENTS if a in words)
    return picked or None


def body_reviewers(body: str) -> tuple[str, ...] | None:
    """The `Reviewers: claude|codex|both` line of a PR body (markdown bold and list markers allowed)."""
    for line in (body or "").splitlines():
        m = re.match(r"^\s*(?:[-*]\s+)?\**reviewers\**\s*:\s*\**\s*(.*?)\s*\**\s*$", line, re.I)
        if m:
            return parse_reviewers(m.group(1)) or AGENTS
    return None


def requested_agents(label: str | None, body: str, agents: str | None = None) -> tuple[str, ...]:
    if label and label in REQUEST_LABELS:
        return REQUEST_LABELS[label]
    if agents:
        picked = parse_reviewers(agents.replace(",", " "))
        if not picked:
            raise SystemExit(f"--agents: expected claude, codex or both, got {agents!r}")
        return picked
    return body_reviewers(body) or AGENTS


# --- the agents' answers -----------------------------------------------------------------------------------------

def extract_json(text: str) -> object:
    """The JSON object in an agent's final message: the whole text, a ```json fence, or the outermost {...}."""
    text = (text or "").strip()
    if not text:
        raise ReviewError("empty answer")
    candidates = [text]
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if m:
        candidates.append(m.group(1))
    if "{" in text and "}" in text:
        candidates.append(text[text.index("{"):text.rindex("}") + 1])
    for c in candidates:
        try:
            return json.loads(c)
        except ValueError:
            continue
    raise ReviewError("answer is not JSON")


def validate(obj: object) -> dict:
    """Check an answer against SCHEMA (by hand: no jsonschema dependency). Returns it, or raises ReviewError."""
    if not isinstance(obj, dict):
        raise ReviewError("answer is not a JSON object")
    missing = [k for k in SCHEMA["required"] if k not in obj]
    if missing:
        raise ReviewError(f"answer is missing {', '.join(missing)}")
    if obj["verdict"] not in ("ok", "changes"):
        raise ReviewError("verdict must be ok or changes")
    if not isinstance(obj["summary"], str) or not obj["summary"].strip():
        raise ReviewError("summary must be a non-empty string")
    if not isinstance(obj["findings"], list):
        raise ReviewError("findings must be a list")
    for i, f in enumerate(obj["findings"]):
        if not isinstance(f, dict):
            raise ReviewError(f"findings[{i}] is not an object")
        if not isinstance(f.get("path"), str) or not f["path"].strip():
            raise ReviewError(f"findings[{i}].path must be a non-empty string")
        if isinstance(f.get("line"), bool) or not isinstance(f.get("line"), int) or f["line"] < 1:
            raise ReviewError(f"findings[{i}].line must be a positive integer")
        if f.get("severity") not in ("P0", "P1"):
            raise ReviewError(f"findings[{i}].severity must be P0 or P1")
        if not isinstance(f.get("body"), str) or not f["body"].strip():
            raise ReviewError(f"findings[{i}].body must be a non-empty string")
    if not isinstance(obj["browser_checks"], list) or not all(isinstance(c, str) for c in obj["browser_checks"]):
        raise ReviewError("browser_checks must be a list of strings")
    if obj["findings"] and obj["verdict"] == "ok":
        raise ReviewError("verdict is ok but there are P0/P1 findings")
    if not obj["findings"] and obj["verdict"] == "changes":
        raise ReviewError("verdict is changes but there are no findings")
    return obj


# --- secrets -----------------------------------------------------------------------------------------------------

def _strings(obj: object):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


def known_secrets(env: dict[str, str]) -> list[str]:
    """Credential values on this machine that must never reach a PR: tokens in the environment and the agents'
    stored sign-ins."""
    found = [v for k, v in env.items() if v and len(v) >= 12 and re.search(r"TOKEN|KEY|SECRET|PASSWORD", k)]
    home = Path(env.get("HOME") or Path.home())
    codex_home = Path(env.get("CODEX_HOME") or home / ".codex")
    for path in (codex_home / "auth.json", home / ".claude" / ".credentials.json"):
        try:
            found += [s for s in _strings(json.loads(path.read_text())) if len(s) >= 16]
        except (OSError, ValueError):
            pass
    return found


def leaks(text: str, secrets: list[str]) -> bool:
    return bool(SECRET_PATTERNS.search(text)) or any(s in text for s in secrets)


def safe(msg: str, secrets: list[str], limit: int = 300) -> str:
    """One line of an error message, with anything secret-shaped removed."""
    msg = " ".join((msg or "").split())
    for s in secrets:
        msg = msg.replace(s, "[redacted]")
    msg = SECRET_PATTERNS.sub("[redacted]", msg)
    return msg[:limit] + ("..." if len(msg) > limit else "")


# --- running the agents ------------------------------------------------------------------------------------------

def load_env_file(path: Path | None = None) -> dict[str, str]:
    """KEY=VALUE lines from the runner's env file. Refuses a file others can read."""
    path = path or ENV_FILE
    if not path.exists():
        return {}
    if path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise SystemExit(f"{path} must be mode 600 (chmod 600 {path})")
    out = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k.strip().removeprefix("export ").strip()] = v.strip().strip("'\"")
    return out


def agent_env(agent: str, base: dict[str, str] | None = None) -> dict[str, str]:
    """The environment an agent runs with: an allowlist, never GH_TOKEN/GITHUB_TOKEN or the ACTIONS_* tokens."""
    base = dict(os.environ if base is None else base)
    env = {k: base[k] for k in ENV_KEEP if base.get(k)}
    local_bin = str(Path(env.get("HOME") or Path.home()) / ".local" / "bin")
    env["PATH"] = local_bin + os.pathsep + env.get("PATH", "/usr/local/bin:/usr/bin:/bin")
    if agent == "claude":
        token = base.get("CLAUDE_CODE_OAUTH_TOKEN") or load_env_file().get("CLAUDE_CODE_OAUTH_TOKEN")
        if token:
            env["CLAUDE_CODE_OAUTH_TOKEN"] = token
        env["DISABLE_AUTOUPDATER"] = "1"
    return env


def build_prompt(repo: str, pr: int, title: str, base: str, body: str, children: str = "",
                 base_ref: str | None = None) -> str:
    body = (body or "")[:BODY_LIMIT] or "(empty)"
    return PROMPT.read_text().format(repo=repo, pr=pr, title=title, base=base, body=body, children=children,
                                     base_ref=base_ref or f"origin/{base}")


# --- child repos whose pins the PR moves -------------------------------------------------------------------------

def git(*args: str, cwd: Path, timeout: int = 300) -> str:
    # Diffs can hold bytes that aren't UTF-8 (any text file may): replace them rather than abort the review.
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed: {(p.stderr.strip().splitlines() or ['?'])[-1][:200]}")
    return p.stdout


def rmtree(path: Path) -> None:
    """Remove a tree, read-only git objects included (they stop shutil.rmtree on Windows)."""
    def fix(func, p, _exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)
    if path.exists():
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=fix)
        else:
            shutil.rmtree(path, onerror=fix)


def components_at(workdir: Path, ref: str) -> dict:
    """components.toml at <ref>: {} when the file isn't there; raises RuntimeError when it can't be read or parsed."""
    if subprocess.run(["git", "cat-file", "-e", f"{ref}:components.toml"], cwd=workdir,
                      capture_output=True).returncode != 0:
        if subprocess.run(["git", "cat-file", "-e", f"{ref}^{{commit}}"], cwd=workdir, capture_output=True).returncode:
            raise RuntimeError(f"no commit {ref}")
        return {}
    try:
        data = tomllib.loads(git("show", f"{ref}:components.toml", cwd=workdir))
    except tomllib.TOMLDecodeError as e:
        raise RuntimeError(f"components.toml at {ref} does not parse: {e}") from e
    return {k: v for k, v in data.items() if isinstance(v, dict)}


def diff_base(workdir: Path, base: str) -> str | None:
    """The commit the PR's changes are measured from: its merge base with origin/<base>. Once the PR has merged (make
    prod-release merges a release-pins PR on green CI, so a queued review can start after that), HEAD is inside
    origin/<base> and that merge base is HEAD itself; then it is the merge base with the first parent of the merge
    commit that brought HEAD in (the repo merges with merge commits). None when git can't tell."""
    ref = f"origin/{base}"
    try:
        if subprocess.run(["git", "merge-base", "--is-ancestor", "HEAD", ref], cwd=workdir).returncode == 0:
            merges = git("rev-list", "--ancestry-path", "--merges", "--reverse", f"HEAD..{ref}", cwd=workdir).split()
            if not merges:
                return None
            ref = f"{merges[0]}^1"
        return git("merge-base", ref, "HEAD", cwd=workdir).strip()
    except RuntimeError:
        return None


def pin_moves(workdir: Path, base_sha: str | None) -> list[tuple[str, str, str | None, str]]:
    """(name, repo, old tag or None, new tag) for each components.toml pin the PR changes since <base_sha>: a new tag,
    or a new repo (then old is None: the replacement repo is reviewed as new source, never diffed against a tag of the
    old repo). Raises RuntimeError when that can't be worked out, so a moved child is never silently left unreviewed."""
    if not base_sha:
        raise RuntimeError("could not find the commit the PR is measured from")
    old, new = components_at(workdir, base_sha), components_at(workdir, "HEAD")
    moves = []
    for name, comp in new.items():
        tag, repo = comp.get("tag"), comp.get("repo")
        before, before_repo = (old.get(name) or {}).get("tag"), (old.get(name) or {}).get("repo")
        if not (isinstance(tag, str) and isinstance(repo, str)):
            continue
        if repo != before_repo:
            moves.append((name, repo, None, tag))
        elif tag != before:
            moves.append((name, repo, before if isinstance(before, str) else None, tag))
    return moves


def make_scratch(workdir: Path) -> Path:
    """A new dir of this run's own inside the checkout (so the agents can read it, and git status never shows it).
    Only this run deletes it; nothing else in the checkout is touched."""
    exclude = workdir / ".git" / "info" / "exclude"
    if exclude.parent.is_dir() and f"/{SCRATCH_PREFIX}*/" not in (exclude.read_text() if exclude.exists() else ""):
        with exclude.open("a") as f:
            f.write(f"\n/{SCRATCH_PREFIX}*/\n")
    return Path(tempfile.mkdtemp(prefix=SCRATCH_PREFIX, dir=workdir))


def fetch_children(scratch: Path, moves: list[tuple[str, str, str | None, str]]) -> tuple[str, list[str]]:
    """Clone each moved child at its new tag into <scratch>/children and write its diff; returns (the prompt
    section, warnings)."""
    if not moves:
        return "", []
    workdir, rel = scratch.parent, f"{scratch.name}/children"
    root = scratch / "children"
    root.mkdir()
    lines, warnings = [], []
    for name, repo, old, new in moves:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo) or not re.fullmatch(r"[a-z][a-z0-9-]*", name):
            warnings.append(f"{name}: unexpected repo {repo!r}, not fetched")
            continue
        dest = root / name
        try:
            git("clone", "-q", "--filter=blob:none", "--no-checkout", CHILD_URL.format(repo=repo), str(dest), cwd=workdir)
            git("fetch", "-q", "--tags", "origin", cwd=dest)
            git("checkout", "-q", "--detach", f"refs/tags/{new}", cwd=dest)
            if old:
                text = (f"# {name} ({repo}) {old} -> {new}\n\n## Commits\n"
                        + git("log", "--oneline", "--no-decorate", f"{old}..{new}", cwd=dest)
                        + "\n## Files\n" + git("diff", "--stat", old, new, cwd=dest)
                        + "\n## Diff\n" + git("diff", old, new, cwd=dest))
            else:
                text = f"# {name} ({repo}) is new at {new}: there is no old tag; read the source.\n"
        except (RuntimeError, subprocess.TimeoutExpired) as e:
            rmtree(dest)
            warnings.append(f"{name} {old or '(new)'} -> {new}: could not fetch ({e})")
            continue
        rmtree(dest / ".git")
        # Never cut: deleted lines exist only here (the source folder is the new tag). Agents read it in parts.
        (root / f"{name}.diff").write_text(text, encoding="utf-8")
        lines.append(f"- {name} ({repo}): {old or 'new'} -> {new}. Changes: `{rel}/{name}.diff` ({len(text) // 1000} KB, the whole diff: read big ones in parts); source at "
                     f"{new}: `{rel}/{name}/`.")
    section = ["", "This PR moves child repo pins in components.toml, so it ships their code to prod. Review that code",
               "too, with the same P0/P1 bar and the child's own AGENTS.md or CLAUDE.md (in its source folder) for its",
               "rules. Start with each .diff file (commit log, files, diff), then read the changed files around it.",
               f"For a finding in child code, set `path` to `{rel}/<name>/<file>` and `line` to the line in the new",
               "tag's file. Name each child you reviewed in the summary.", *lines]
    if warnings:
        section += ["Could not be fetched (say so in the summary; their code was not reviewed):",
                    *[f"- {w}" for w in warnings]]
    return "\n".join(section) + "\n", warnings


def claude_cmd() -> list[str]:
    return ["claude", "-p", "--model", CLAUDE_MODEL, "--output-format", "json",
            "--json-schema", json.dumps(SCHEMA), "--tools", "Read,Grep,Glob,Bash",
            "--allowedTools", ",".join(CLAUDE_TOOLS), "--disallowedTools", ",".join(CLAUDE_DENY),
            "--permission-prompts", "none", "--strict-mcp-config", "--no-session-persistence"]


def run_claude(prompt: str, workdir: Path, env: dict[str, str], secrets: list[str]) -> dict:
    try:
        p = subprocess.run(claude_cmd(), input=prompt, cwd=workdir, env=env, capture_output=True, text=True,
                           timeout=TIMEOUT)
    except FileNotFoundError:
        raise ReviewError("claude is not installed for this user (~/.local/bin/claude)")
    except subprocess.TimeoutExpired:
        raise ReviewError(f"timed out after {TIMEOUT // 60} minutes")
    try:
        out = json.loads(p.stdout)
    except ValueError:
        out = None
    if not isinstance(out, dict):
        lines = [ln for ln in (p.stderr or p.stdout or "").splitlines() if ln.strip()]
        raise ReviewError(f"exit {p.returncode}: {safe(lines[-1] if lines else 'no output', secrets)}")
    if p.returncode != 0 or out.get("is_error") or out.get("subtype", "success") != "success":
        reason = out.get("result") or out.get("subtype") or f"exit {p.returncode}"
        raise ReviewError(safe(str(reason), secrets))
    if isinstance(out.get("structured_output"), dict):
        return validate(out["structured_output"])
    return validate(extract_json(str(out.get("result") or "")))


def codex_error(events: str, stderr: str, code: int, secrets: list[str]) -> str:
    """The reason Codex failed: the last error event in its --json stream, else the last stderr line."""
    reason = ""
    for line in events.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        if ev.get("type") == "error":
            reason = str(ev.get("message") or reason)
        elif ev.get("type") == "turn.failed":
            err = ev.get("error")
            reason = str(err.get("message") if isinstance(err, dict) else err or reason)
    if not reason:
        lines = [ln for ln in (stderr or "").splitlines() if re.search(r"error|login|auth|limit|denied", ln, re.I)]
        reason = lines[-1] if lines else f"exit {code}"
    return safe(reason, secrets)


def run_codex(prompt: str, workdir: Path, env: dict[str, str], secrets: list[str]) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        schema, last = Path(tmp) / "schema.json", Path(tmp) / "last.txt"
        schema.write_text(json.dumps(SCHEMA))
        cmd = ["codex", "exec", "--sandbox", "read-only", "--ephemeral", "--json", "--color", "never",
               "--output-schema", str(schema), "-o", str(last), "-C", str(workdir), "-"]
        try:
            p = subprocess.run(cmd, input=prompt, cwd=workdir, env=env, capture_output=True, text=True,
                               timeout=TIMEOUT)
        except FileNotFoundError:
            raise ReviewError("codex is not installed for this user (~/.local/bin/codex)")
        except subprocess.TimeoutExpired:
            raise ReviewError(f"timed out after {TIMEOUT // 60} minutes")
        if p.returncode != 0:
            raise ReviewError(codex_error(p.stdout, p.stderr, p.returncode, secrets))
        answer = last.read_text() if last.exists() else ""
    if not answer.strip():
        raise ReviewError(codex_error(p.stdout, p.stderr, p.returncode, secrets) or "no answer")
    return validate(extract_json(answer))


RUNNERS = {"claude": run_claude, "codex": run_codex}


def review_with(agent: str, prompt: str, workdir: Path) -> dict:
    env = agent_env(agent)
    secrets = known_secrets({**os.environ, **env})
    result = RUNNERS[agent](prompt, workdir, env, secrets)
    if leaks(json.dumps(result), secrets):
        raise ReviewError("the answer contained a credential, so it was not posted")
    return result


# --- verdict -----------------------------------------------------------------------------------------------------

def overall(labels: set[str], requested: tuple[str, ...], failed: set[str]) -> str | None:
    """The overall label: review-changes if any agent says changes; review-ok only when nothing failed and every
    requested agent has its ok label; otherwise none."""
    if any(f"{a}-changes" in labels for a in AGENTS):
        return "review-changes"
    if failed:
        return None
    if requested and all(f"{a}-ok" in labels for a in requested):
        return "review-ok"
    return None


def is_child(finding: dict) -> bool:
    return CHILD_PATH.match(finding["path"]) is not None


def review_body(agent: str, result: dict, inline: bool) -> str:
    """inline: the PR-diff findings went as inline comments (child findings are always listed here)."""
    verdict = "no P0/P1 findings" if result["verdict"] == "ok" else f"{len(result['findings'])} P0/P1 finding(s)"
    lines = [f"## {TITLES[agent]}: {verdict}", "", result["summary"].strip()]
    listed = [f for f in result["findings"] if is_child(f) or not inline]
    shown = [f for f in result["findings"] if not is_child(f) and inline]
    if listed:
        lines += ["", "### Findings"]
        lines += [f"- **{f['severity']}** `{CHILD_PATH.sub('', f['path'])}:{f['line']}`: {f['body'].strip()}"
                  for f in listed]
    if shown:
        lines += ["", "### Findings (inline)"]
        lines += [f"- **{f['severity']}** `{f['path']}:{f['line']}`" for f in shown]
    if result["browser_checks"]:
        lines += ["", "### Browser checks for /qc"] + [f"- {c.strip()}" for c in result["browser_checks"]]
    lines += ["", f"<sub>{TITLES[agent]} on the ef-review runner (scripts/agent/review.py).</sub>"]
    return "\n".join(lines)


# --- GitHub (only the driver writes) -----------------------------------------------------------------------------

def gh(*args: str, input: str | None = None, check: bool = True) -> subprocess.CompletedProcess:
    p = subprocess.run(["gh", *args], input=input, capture_output=True, text=True)
    if check and p.returncode != 0:
        raise RuntimeError(f"gh {args[0]} {args[1] if len(args) > 1 else ''} failed: {p.stderr.strip()[:300]}")
    return p


def pr_info(repo: str, pr: int) -> dict:
    out = gh("pr", "view", str(pr), "--repo", repo, "--json", "title,body,labels,headRefOid,baseRefName").stdout
    info = json.loads(out)
    info["labels"] = {lb["name"] for lb in info.get("labels") or []}
    return info


def ensure_labels(repo: str) -> None:
    out = gh("label", "list", "--repo", repo, "--limit", "200", "--json", "name").stdout
    have = {lb["name"] for lb in json.loads(out or "[]")}
    for name, (color, desc) in LABELS.items():
        if name not in have:
            gh("label", "create", name, "--repo", repo, "--color", color, "--description", desc, "--force")


def remove_labels(repo: str, pr: int, names: set[str]) -> None:
    for name in sorted(names):
        gh("api", "-X", "DELETE", f"repos/{repo}/issues/{pr}/labels/{name}", check=False)


def add_label(repo: str, pr: int, name: str) -> None:
    gh("api", "-X", "POST", f"repos/{repo}/issues/{pr}/labels", "-f", f"labels[]={name}")


def post_review(repo: str, pr: int, sha: str, agent: str, result: dict) -> None:
    """One PR review with inline comments; if GitHub refuses a comment's line (not in the diff), post the findings in
    the body instead."""
    comments = [{"path": f["path"], "line": f["line"], "side": "RIGHT",
                 "body": f"**{f['severity']}** ({TITLES[agent]}): {f['body'].strip()}"}
                for f in result["findings"] if not is_child(f)]
    payload = {"commit_id": sha, "event": "COMMENT", "body": review_body(agent, result, inline=bool(comments)),
               "comments": comments}
    p = gh("api", "-X", "POST", f"repos/{repo}/pulls/{pr}/reviews", "--input", "-", input=json.dumps(payload),
           check=False)
    if p.returncode != 0 and comments:
        payload.update(body=review_body(agent, result, inline=False), comments=[])
        p = gh("api", "-X", "POST", f"repos/{repo}/pulls/{pr}/reviews", "--input", "-", input=json.dumps(payload),
               check=False)
    if p.returncode != 0:
        raise RuntimeError(f"posting the {TITLES[agent]} failed: {p.stderr.strip()[:300]}")


# --- main --------------------------------------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--repo", required=True)
    ap.add_argument("--pr", required=True, type=int)
    ap.add_argument("--label", default="", help="the label that triggered this run, if any")
    ap.add_argument("--agents", default="", help="claude, codex or both (overrides the PR body)")
    ap.add_argument("--workdir", default=".", help="the PR checkout (default: the current directory)")
    ap.add_argument("--dry-run", action="store_true", help="print what would be posted; post and label nothing")
    args = ap.parse_args(argv)
    workdir = Path(args.workdir).resolve()

    info = pr_info(args.repo, args.pr)
    agents = requested_agents(args.label or None, info.get("body") or "", args.agents or None)
    print(f"PR #{args.pr}: reviewers {', '.join(agents)}" + (" (dry run)" if args.dry_run else ""))

    if not args.dry_run:
        ensure_labels(args.repo)
        clear = {f"{a}-{v}" for a in agents for v in ("ok", "changes")} | set(OVERALL)
        if args.label in REQUEST_LABELS:
            clear.add(args.label)
        remove_labels(args.repo, args.pr, clear & info["labels"])

    base = info.get("baseRefName") or "main"
    base_sha = diff_base(workdir, base)
    warnings: list[str] = []
    try:
        moves = pin_moves(workdir, base_sha)
    except RuntimeError as e:
        moves = []
        warnings.append(f"could not tell which child pins this PR moves: {e}")
    results: dict[str, dict] = {}
    failed: dict[str, str] = {}
    scratch = make_scratch(workdir) if moves else None
    try:
        children, child_warnings = fetch_children(scratch, moves) if scratch else ("", [])
        warnings += child_warnings
        for name, _, old, new in moves:
            print(f"child {name}: {old or 'new'} -> {new}")
        prompt = build_prompt(args.repo, args.pr, info.get("title") or "", base, info.get("body") or "", children, base_sha)
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(agents)) as pool:
            futures = {pool.submit(review_with, a, prompt, workdir): a for a in agents}
            for fut in concurrent.futures.as_completed(futures):
                agent = futures[fut]
                try:
                    results[agent] = fut.result()
                except ReviewError as e:
                    failed[agent] = str(e)
                except Exception as e:  # noqa: BLE001 - a crash is a failed review, never a pass
                    failed[agent] = f"driver error: {type(e).__name__}"
    finally:
        if scratch:
            rmtree(scratch)

    for agent in agents:
        if agent not in results:
            continue
        result = results[agent]
        # A run that left child code unreviewed (unknown or unfetched pins) never earns an -ok, so a later rerun of
        # one agent can't turn review-ok on the other agent's incomplete approval. -changes still stands.
        label = None if warnings and result["verdict"] == "ok" else f"{agent}-{result['verdict']}"
        if args.dry_run:
            print(f"--- would post the {TITLES[agent]} and label {label or 'nothing (child code unreviewed)'}:")
            print(json.dumps(result, indent=2))
            continue
        try:
            post_review(args.repo, args.pr, info["headRefOid"], agent, result)
            if label:
                add_label(args.repo, args.pr, label)
        except RuntimeError as e:
            failed[agent] = str(e)

    if not args.dry_run:
        labels = pr_info(args.repo, args.pr)["labels"]
        # A moved child that couldn't be found or fetched was never reviewed: the review is incomplete, never review-ok.
        # review-ok needs every reviewer the PR asks for, not just the ones this run (a review-codex rerun) ran.
        required = tuple(dict.fromkeys((*(body_reviewers(info.get("body") or "") or AGENTS), *agents)))
        verdict = overall(labels, required, set(failed) | ({"children"} if warnings else set()))
        stale = set(OVERALL) - {verdict} if verdict else {"review-ok"}
        remove_labels(args.repo, args.pr, stale & labels)
        if verdict and verdict not in labels:
            add_label(args.repo, args.pr, verdict)
        print(f"overall: {verdict or 'none (not every requested review finished)'}")

    # make prod-release waits on this job: on its release-pins PR a failed reviewer is reported, never a red check.
    soft = PINS_LABEL in info["labels"]
    level = "warning" if soft else "error"
    for w in warnings:
        print(f"::{level}::{w} (its code was not reviewed)")
    for agent, reason in sorted(failed.items()):
        print(f"::{level}::{TITLES[agent]} did not run: {reason}")
    return 1 if (failed or warnings) and not soft else 0


if __name__ == "__main__":
    sys.exit(main())
