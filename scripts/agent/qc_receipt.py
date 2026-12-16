#!/usr/bin/env python3
"""Browser-QC receipts: the proof `make prod-release v=<tag>` needs that the exact batch was tested on preprod.

Usage:
  qc_receipt.py approve <tag> [--report <url>]   (on the VPS, after browser QC of a pinned batch; make qc-approve)
  qc_receipt.py verify <tag>                     (prod-release.sh before deploying; make qc-verify)
  qc_receipt.py skip <tag>                       (prod-release.sh --skip-qc: the owner shipped <tag> without QC)
  qc_receipt.py skipped <tag>                    (exit 0 and print the record if <tag> shipped without QC)

skip writes $EF_STATE/qc/skipped-<tag>.json ({tag, skipped_at}) so a prod tag that never had browser QC stays visible:
prod-changes prints it, and verify names it when it refuses.

approve checks that the preprod site checkout's HEAD is <tag>'s commit on origin and that every child checkout is at
the commit its components.toml pin names, then writes the HEAD of each preprod checkout to
$EF_STATE/qc/approved-<tag>.json (default ~/.local/state/engineerfamily; mode 0600). The checkouts are
/srv/{engineerfamily,Strelitzia,Wordle,xmas-gifts}-preprod, overridable with the Makefile's PREPROD_DIR,
STRELITZIA_PREPROD_DIR, WORDLE_PREPROD_DIR and XMAS_PREPROD_DIR.

verify does what agent-runner's `qc --verify-release` did: it reads <tag>'s components.toml from the engineerfamily
clone (agents/release.toml; EF_CLONE_ENGINEERFAMILY overrides), resolves <tag> and each pin on its origin, and
requires the receipt's commits to equal those exactly. It also accepts a receipt agent-runner wrote, in
${AGENT_RUNNER_STATE:-~/.local/state/agent-runner}/qc/. Exit codes: 0 ok, 1 refused or failed, 2 usage.
Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tomllib
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import versions  # noqa: E402

TAG_RE = re.compile(r"^v\d+\.\d+\.\d+$")
# checkout name -> the Makefile variable that overrides /srv/<name>-preprod
CHECKOUTS = {"engineerfamily": "PREPROD_DIR", "Strelitzia": "STRELITZIA_PREPROD_DIR",
             "Wordle": "WORDLE_PREPROD_DIR", "xmas-gifts": "XMAS_PREPROD_DIR"}


class Fail(Exception):
    pass


def git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, encoding="utf-8")


def state_dir() -> Path:
    return Path(os.environ.get("EF_STATE") or os.path.expanduser("~/.local/state/engineerfamily"))


def old_state_dir() -> Path:
    return Path(os.environ.get("AGENT_RUNNER_STATE") or os.path.expanduser("~/.local/state/agent-runner"))


def receipt_path(tag: str) -> Path:
    return state_dir() / "qc" / f"approved-{tag}.json"


def preprod_dir(name: str) -> Path:
    return Path(os.environ.get(CHECKOUTS[name]) or f"/srv/{name}-preprod")


def check_tag(tag: str) -> None:
    if not TAG_RE.fullmatch(tag):
        raise Fail(f"{tag!r} is not a vX.Y.Z tag")


def expected_commits(site: Path, tag: str, manifest_ref: str) -> dict[str, str]:
    """{lowercased repo name: commit} for engineerfamily <tag> and each pin in <manifest_ref>:components.toml,
    resolved on each origin (as agent-runner's qc.verify_release)."""
    manifest = git(site, "show", f"{manifest_ref}:components.toml")
    if manifest.returncode:
        git(site, "fetch", "-q", "--tags", "origin")
        manifest = git(site, "show", f"{manifest_ref}:components.toml")
    if manifest.returncode:
        raise Fail(f"cannot read component pins for {tag}")
    pins = [("engineerfamily", "origin", tag)]
    for component in tomllib.loads(manifest.stdout).values():
        repo = component["repo"]
        pins.append((repo.rsplit("/", 1)[-1], f"https://github.com/{repo}.git", component["tag"]))
    expected = {}
    for name, remote, pin in pins:
        ref = f"refs/tags/{pin}"
        result = git(site, "ls-remote", "--exit-code", remote, ref, f"{ref}^{{}}")
        refs = dict(line.split()[::-1] for line in result.stdout.splitlines() if line.strip())
        sha = refs.get(f"{ref}^{{}}", refs.get(ref))
        if result.returncode or not sha:
            raise Fail(f"cannot resolve {name} {pin} on its origin")
        expected[name.lower()] = sha
    return expected


def preprod_commits() -> dict[str, str]:
    found = {}
    for name in CHECKOUTS:
        path = preprod_dir(name)
        out = git(path, "rev-parse", "HEAD")
        if out.returncode != 0:
            raise Fail(f"no HEAD in {path}")
        found[name] = out.stdout.strip()
    return found


def approve(tag: str, report: str | None) -> int:
    check_tag(tag)
    commits = preprod_commits()
    site = preprod_dir("engineerfamily")
    expected = expected_commits(site, tag, "HEAD")
    if commits["engineerfamily"] != expected["engineerfamily"]:
        raise Fail(f"{site} is at {commits['engineerfamily'][:12]}, not {tag} ({expected['engineerfamily'][:12]}): "
                   f"stage it with make preprod-deploy ref={tag} pinned=1 and test again")
    tested = {name.lower(): sha for name, sha in commits.items()}
    wrong = [f"{name} at {tested.get(name, 'nothing')[:12]}, pinned {sha[:12]}"
             for name, sha in expected.items() if tested.get(name) != sha]
    if wrong:
        raise Fail(f"preprod is not {tag}'s pinned batch ({'; '.join(wrong)}): redeploy with pinned=1 and test again")
    path = receipt_path(tag)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    record = {"tag": tag, "commits": commits, "report": report,
              "approved_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(record, f, indent=2)
        f.write("\n")
    os.chmod(path, 0o600)
    print(f"approved {tag}: {path}")
    for name, sha in commits.items():
        print(f"  {name} {sha[:12]}")
    return 0


def skip_path(tag: str) -> Path:
    return state_dir() / "qc" / f"skipped-{tag}.json"


def skip(tag: str) -> int:
    check_tag(tag)
    path = skip_path(tag)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    record = {"tag": tag, "skipped_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(f"recorded: {tag} ships without browser QC ({path})")
    return 0


def skipped(tag: str) -> int:
    check_tag(tag)
    path = skip_path(tag)
    if not path.is_file():
        return 1
    print(f"{tag} shipped without browser QC on {json.loads(path.read_text(encoding='utf-8'))['skipped_at']}")
    return 0


def verify(tag: str) -> int:
    check_tag(tag)
    candidates = [receipt_path(tag), old_state_dir() / "qc" / f"approved-{tag}.json"]
    receipt = next((p for p in candidates if p.is_file()), None)
    if receipt is None:
        why = " (it shipped with qc=skip)" if skip_path(tag).is_file() else ""
        raise Fail(f"no approved browser QC receipt for {tag}{why}")
    approval = json.loads(receipt.read_text(encoding="utf-8"))
    site = versions.entry("engineerfamily")["clone"]
    if not site.is_dir():
        raise Fail(f"no engineerfamily clone at {site} (set EF_CLONE_ENGINEERFAMILY)")
    expected = expected_commits(site, tag, f"refs/tags/{tag}")
    tested = {name.lower(): sha for name, sha in approval["commits"].items()}
    if expected != tested:
        raise Fail(f"approved browser QC commits do not match {tag} and its pins")
    print(f"{tag}: browser QC approval matches ({receipt})")
    return 0


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="qc_receipt.py", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("approve")
    a.add_argument("tag")
    a.add_argument("--report", help="link to the QC report or issue")
    for name in ("verify", "skip", "skipped"):
        sub.add_parser(name).add_argument("tag")
    args = p.parse_args(argv)
    try:
        if args.cmd == "approve":
            return approve(args.tag, args.report)
        return {"verify": verify, "skip": skip, "skipped": skipped}[args.cmd](args.tag)
    except (Fail, versions.Fail, OSError, ValueError, KeyError, AttributeError) as exc:
        print(f"qc_receipt: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
