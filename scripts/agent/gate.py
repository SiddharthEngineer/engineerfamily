#!/usr/bin/env python3
"""Risk gate: may this branch merge to main without human review?

Usage: python3 scripts/agent/gate.py <plan.md> [--base <ref>]   (diff of HEAD against the merge base with <ref>)
       python3 scripts/agent/gate.py <plan.md> --plan           (no git: checks the plan's **Files:** lines and size, for /plan)
       make gate plan=<path> [plan_only=1]

The plan declares `**Risk:** low` or `**Risk:** review` (set with the user in /plan). A `low` plan still goes to
review if the diff touches a high-risk path, is larger than the budget, or weakens tests. Prints JSON
{"tier": "low"|"review", "reasons": [...]} and exits 0 for low, 1 for review, 2 on usage errors.
`--plan` also prints "split": reasons the plan is over the size budget (empty when it fits). It doesn't change the tier.
The high-risk and doc/test patterns, the budgets, the tests dir, the test-weakening patterns and the default base are in
agents/gate.toml (env EF_GATE_TOML overrides its path). Ported from agent-runner's gate.py. Standard library only.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[2]
GATE_TOML = ROOT / "agents" / "gate.toml"


class Rules(NamedTuple):
    high_risk: list[str]
    doc_or_test: list[str]
    code_line_budget: int
    tests_dir: str
    base: str
    file_budget: int
    task_budget: int
    byte_budget: int
    weakening: list[tuple[str, str]]


class ConfigError(Exception):
    pass


def load_rules(path: Path | None = None) -> Rules:
    """The rules from agents/gate.toml. Raises ConfigError on a missing file or a bad value."""
    path = path or Path(os.environ.get("EF_GATE_TOML") or GATE_TOML)
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    plan = data.get("plan", {})
    weak = data.get("weakening", {}).get("patterns", [])
    try:
        rules = Rules(
            high_risk=list(data["high_risk"]),
            doc_or_test=list(data["doc_or_test"]),
            code_line_budget=int(data.get("code_line_budget", 250)),
            tests_dir=str(data.get("tests_dir", "tests/")),
            base=str(data.get("base", "origin/main")),
            file_budget=int(plan.get("file_budget", 12)),
            task_budget=int(plan.get("task_budget", 4)),
            byte_budget=int(plan.get("byte_budget", 10_000)),
            weakening=[(str(p), str(why)) for p, why in weak],
        )
        for pattern, _ in rules.weakening:
            re.compile(pattern)
    except (KeyError, TypeError, ValueError, re.error) as exc:
        raise ConfigError(f"{path}: bad or missing value: {exc}") from exc
    return rules


def git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def matches(path: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(path, p) for p in patterns)


def read(plan: Path) -> str:
    return plan.read_text(encoding="utf-8")


def declared_risk(plan: Path) -> str | None:
    m = re.search(r"^\*\*Risk:\*\*\s*(low|review)\b", read(plan), re.MULTILINE | re.IGNORECASE)
    return m.group(1).lower() if m else None


def risk_reasons(plan: Path) -> list[str]:
    risk = declared_risk(plan)
    return [] if risk == "low" else [f"plan declares risk {risk or 'missing'}"]


def planned_files(plan: Path) -> list[str]:
    """Paths from every `**Files:** path (new|modify), path (modify)` field, in order, without duplicates.

    A field runs until the next `**Field:**`, heading or blank line, so wrapped lines and `- path` bullets count too.
    """
    fields: list[str | None] = []
    for line in read(plan).splitlines():
        if line.startswith("**Files:**"):
            fields.append(line.removeprefix("**Files:**"))
        elif fields and fields[-1] is not None and line.strip() and not line.startswith(("**", "#")):
            fields[-1] += "," + line.strip().removeprefix("- ")
        elif fields:
            fields.append(None)  # field ended
    files: list[str] = []
    for field in filter(None, fields):
        for entry in re.split(r"[,;]", re.sub(r"\([^)]*\)", "", field)):
            path = entry.strip().strip("`").strip()
            if path and path not in files:
                files.append(path)
    return files


def split_reasons(plan: Path, files: list[str], rules: Rules) -> list[str]:
    text = read(plan)
    tasks = len(re.findall(r"^### Task\b", text, re.MULTILINE))
    size = len(text.encode())
    reasons = []
    if len(files) > rules.file_budget:
        reasons.append(f"{len(files)} planned files > budget {rules.file_budget}")
    if tasks > rules.task_budget:
        reasons.append(f"{tasks} tasks > budget {rules.task_budget}")
    if size > rules.byte_budget:
        reasons.append(f"{size} bytes > budget {rules.byte_budget}")
    return reasons


def evaluate_plan(plan: Path, rules: Rules) -> dict:
    files = planned_files(plan)
    reasons = risk_reasons(plan)
    reasons += [f"touches high-risk path {path}" for path in files if matches(path, rules.high_risk)]
    return {"tier": "review" if reasons else "low", "reasons": reasons, "split": split_reasons(plan, files, rules)}


def evaluate(plan: Path, base: str, rules: Rules) -> dict:
    reasons = risk_reasons(plan)

    merge_base = git("merge-base", base, "HEAD").strip()
    code_lines = 0
    for line in git("diff", "--numstat", merge_base, "HEAD").splitlines():
        added, deleted, path = line.split("\t", 2)
        if matches(path, rules.high_risk):
            reasons.append(f"touches high-risk path {path}")
        if not matches(path, rules.doc_or_test) and added != "-":
            code_lines += int(added) + int(deleted)
    if code_lines > rules.code_line_budget:
        reasons.append(f"{code_lines} changed code lines > budget {rules.code_line_budget}")

    test_diff = git("diff", "-U0", merge_base, "HEAD", "--", rules.tests_dir)
    for pattern, why in rules.weakening:
        if re.search(pattern, test_diff, re.MULTILINE):
            reasons.append(f"test diff {why}")

    return {"tier": "review" if reasons else "low", "reasons": reasons, "code_lines": code_lines}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="gate.py", description=__doc__.splitlines()[0])
    parser.add_argument("plan", type=Path)
    parser.add_argument("--base", help="base ref (default: base in agents/gate.toml, origin/main)")
    parser.add_argument("--plan", dest="plan_only", action="store_true", help="check the plan's declared files instead of the diff")
    args = parser.parse_args(argv)
    if not args.plan.is_file():
        print(f"no such plan: {args.plan}", file=sys.stderr)
        return 2
    try:
        rules = load_rules()
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 2
    try:
        result = evaluate_plan(args.plan, rules) if args.plan_only else evaluate(args.plan, args.base or rules.base, rules)
    except subprocess.CalledProcessError as exc:
        print(f"git {' '.join(exc.cmd[1:3])} failed: {(exc.stderr or '').strip()}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0 if result["tier"] == "low" else 1


if __name__ == "__main__":
    sys.exit(main())
