#!/usr/bin/env python3
"""Browser-QC approvals: the proof `make prod-release v=<tag>` needs that the exact batch was tested on preprod.

Usage:
  qc_receipt.py approve <tag> [--report <url>]   (on the VPS, after browser QC of a pinned batch; make qc-approve)
  qc_receipt.py verify <tag>                     (prod-release.sh before deploying; make qc-verify)
  qc_receipt.py skip <tag>                       (prod-release.sh --skip-qc: the owner shipped <tag> without QC)
  qc_receipt.py skipped <tag>                    (exit 0 and say when, if <tag> shipped without QC)

The record is a GitHub commit status, context `qc/release`, on the commit engineerfamily <tag> names. That commit fixes
components.toml, so a status on it can only ever describe <tag> and its pins; it survives losing the VPS, and GitHub
shows it next to the tag. The newest `qc/release` status wins:
  success  "Browser QC passed; batch sha256 <hex>", linking the QC report: the hash of every repo's full commit;
  failure  "No browser QC: shipped with qc=skip" (never written over an approval).

approve checks that the preprod site checkout's HEAD is <tag>'s commit on origin and that every child checkout is at
the commit its components.toml pin names, then posts the success status. The checkouts are
/srv/{engineerfamily,Strelitzia,Wordle,xmas-gifts}-preprod, overridable with the Makefile's PREPROD_DIR,
STRELITZIA_PREPROD_DIR, WORDLE_PREPROD_DIR and XMAS_PREPROD_DIR.

verify reads <tag>'s components.toml from the engineerfamily clone (agents/release.toml; EF_CLONE_ENGINEERFAMILY
overrides), resolves <tag> and each pin on its origin, and requires the newest `qc/release` status on <tag>'s commit to
be an approval whose batch hash equals theirs exactly (so a child tag moved after QC is refused). Only statuses
posted by EF_QC_APPROVERS (comma-separated logins; default SiddharthEngineer, the VPS gh token's account) count. EF_SITE_REPO overrides
the repository (default SiddharthEngineer/engineerfamily). Needs `gh` with commit-status access. Exit codes: 0 ok,
1 refused or failed, 2 usage. Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import versions  # noqa: E402

TAG_RE = re.compile(r"^v\d+\.\d+\.\d+$")
# checkout name -> the Makefile variable that overrides /srv/<name>-preprod
CONTEXT = "qc/release"
PASSED = "Browser QC passed; batch sha256 "
SKIPPED = "No browser QC: shipped with qc=skip"
CHECKOUTS = {"engineerfamily": "PREPROD_DIR", "Strelitzia": "STRELITZIA_PREPROD_DIR",
             "Wordle": "WORDLE_PREPROD_DIR", "xmas-gifts": "XMAS_PREPROD_DIR"}


class Fail(Exception):
    pass


def git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, encoding="utf-8")


def repo() -> str:
    return os.environ.get("EF_SITE_REPO") or "SiddharthEngineer/engineerfamily"


def gh_api(*args: str) -> str:
    out = subprocess.run(["gh", "api", *args], capture_output=True, text=True, encoding="utf-8")
    if out.returncode:
        raise Fail(f"gh api: {(out.stderr or out.stdout).strip()[-300:]}")
    return out.stdout


def latest_status(sha: str) -> dict | None:
    """The newest `qc/release` status on <sha> posted by an approver, or None. Anyone else with status access (a token,
    an app) is ignored. GitHub lists statuses newest first across every context, so page through all of them (CI and
    other contexts can push an approval past the first page)."""
    out = gh_api("--paginate", f"repos/{repo()}/commits/{sha}/statuses?per_page=100",
                 "--jq", f'.[] | select(.context == "{CONTEXT}") | tojson')
    trusted = approvers()
    for line in out.splitlines():
        st = json.loads(line) if line.strip() else {}
        if ((st.get("creator") or {}).get("login") or "").lower() in trusted:
            return st
    return None


def post_status(sha: str, state: str, description: str, url: str | None = None) -> None:
    """Post the status, then fail unless GitHub says an approver posted it: verify and skipped ignore anyone else's,
    so a record from another token would look written here and count for nothing there."""
    fields = {"state": state, "context": CONTEXT, "description": description[:140], **({"target_url": url} if url else {})}
    out = gh_api("-X", "POST", f"repos/{repo()}/statuses/{sha}", *[a for k, v in fields.items() for a in ("-f", f"{k}={v}")])
    login = ((json.loads(out or "{}").get("creator") or {}).get("login") or "")
    if login.lower() not in approvers():
        raise Fail(f"the {CONTEXT} status was posted as {login or 'an unknown account'}, which isn't in EF_QC_APPROVERS "
                   f"({', '.join(sorted(approvers()))}), so it doesn't count: run this with the owner's gh login")


def batch_digest(expected: dict[str, str]) -> str:
    """sha256 of the whole batch: every repo name (lowercase) and its full commit, in a canonical JSON form."""
    return hashlib.sha256(json.dumps(expected, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def approvers() -> set[str]:
    """GitHub logins whose `qc/release` statuses count (EF_QC_APPROVERS, comma-separated; default the owner)."""
    return {a.strip().lower() for a in (os.environ.get("EF_QC_APPROVERS") or "SiddharthEngineer").split(",") if a.strip()}


def site_clone() -> Path:
    site = versions.entry("engineerfamily")["clone"]
    if not site.is_dir():
        raise Fail(f"no engineerfamily clone at {site} (set EF_CLONE_ENGINEERFAMILY)")
    return site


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
    return {name.lower(): resolve(site, name, remote, pin) for name, remote, pin in pins}


def resolve(site: Path, name: str, remote: str, pin: str) -> str:
    """The commit tag <pin> names on <remote>."""
    ref = f"refs/tags/{pin}"
    result = git(site, "ls-remote", "--exit-code", remote, ref, f"{ref}^{{}}")
    refs = dict(line.split()[::-1] for line in result.stdout.splitlines() if line.strip())
    sha = refs.get(f"{ref}^{{}}", refs.get(ref))
    if result.returncode or not sha:
        raise Fail(f"cannot resolve {name} {pin} on its origin")
    return sha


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
    post_status(expected["engineerfamily"], "success", f"{PASSED}{batch_digest(expected)}", report)
    print(f"approved {tag}: {CONTEXT} status on {repo()}@{expected['engineerfamily'][:12]}")
    for name, sha in commits.items():
        print(f"  {name} {sha[:12]}")
    return 0


def skip(tag: str) -> int:
    check_tag(tag)
    expected = expected_commits(site_clone(), tag, f"refs/tags/{tag}")
    sha = expected["engineerfamily"]
    st = latest_status(sha)
    if st and st["state"] == "success" and st.get("description") == f"{PASSED}{batch_digest(expected)}":
        print(f"{tag} already passed browser QC for this exact batch; that approval stays")
        return 0
    post_status(sha, "failure", SKIPPED)
    print(f"recorded: {tag} ships without browser QC ({CONTEXT} status on {repo()}@{sha[:12]})")
    return 0


def skipped(tag: str) -> int:
    check_tag(tag)
    st = latest_status(resolve(site_clone(), "engineerfamily", "origin", tag))
    if not st or st["state"] != "failure" or st.get("description") != SKIPPED:
        return 1
    print(f"{tag} shipped without browser QC on {st.get('created_at', '?')}")
    return 0


def verify(tag: str) -> int:
    check_tag(tag)
    expected = expected_commits(site_clone(), tag, f"refs/tags/{tag}")
    st = latest_status(expected["engineerfamily"])
    if not st or st["state"] != "success" or not (st.get("description") or "").startswith(PASSED):
        why = " (it shipped with qc=skip)" if st and st.get("description") == SKIPPED else ""
        raise Fail(f"no browser QC approval for {tag}{why}")
    if st["description"] != f"{PASSED}{batch_digest(expected)}":
        raise Fail(f"approved browser QC commits do not match {tag} and its pins")
    print(f"{tag}: browser QC approval matches ({st.get('target_url') or 'no report link'}, {st.get('created_at', '?')})")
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
    except (Fail, versions.Fail, OSError, ValueError, KeyError, AttributeError, TypeError) as exc:
        print(f"qc_receipt: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
