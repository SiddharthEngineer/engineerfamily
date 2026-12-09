"""scripts/agent/versions.py: patch tags, the pre-release per minor, promote. A temp origin + clone, a temp
agents/release.toml and a stub `gh` (ported from agent-runner's tests/test_versions.py)."""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
from pathlib import Path
from unittest import mock

from helpers import ROOT, GitTestCase

import versions  # noqa: E402

# Answers `pr list`, `run list`, `release list/view` from $GH_STATE, applies `release create/edit` to it, logs every
# call to $GH_LOG.
STUB = r'''
import json, os, sys
args = sys.argv[1:]
state_path = os.environ["GH_STATE"]
state = json.load(open(state_path))
with open(os.environ["GH_LOG"], "a") as f:
    f.write(json.dumps(args) + "\n")
def opt(name, default=None):
    return args[args.index(name) + 1] if name in args else default
def flag(name):
    for a in args:
        if a == name or a.startswith(name + "="):
            return a != name + "=false"
    return None
if args[:2] == ["pr", "list"]:
    print(json.dumps(state["prs"]))
elif args[:2] == ["run", "list"]:
    print(json.dumps(state.get("ci", [{"status": "completed", "conclusion": "success"}])))
elif args[:2] == ["release", "list"]:
    print(json.dumps([{k: r[k] for k in ("name", "tagName", "isPrerelease", "isLatest")} for r in state["releases"]]))
elif args[:2] == ["release", "view"]:
    rel = next((r for r in state["releases"] if r["tagName"] == args[2]), None)
    if rel is None:
        sys.exit("release not found")
    print(json.dumps({"body": rel["body"]}))
elif args[:2] == ["release", "create"]:
    if flag("--latest"):
        for r in state["releases"]:
            r["isLatest"] = False
    state["releases"].insert(0, {"name": opt("--title"), "tagName": args[2], "isPrerelease": bool(flag("--prerelease")),
                                 "isLatest": bool(flag("--latest")), "body": opt("--notes")})
elif args[:2] == ["release", "edit"]:
    rel = next(r for r in state["releases"] if r["tagName"] == args[2])
    rel.update(tagName=opt("--tag", rel["tagName"]), name=opt("--title", rel["name"]), body=opt("--notes", rel["body"]))
    if flag("--prerelease") is not None:
        rel["isPrerelease"] = flag("--prerelease")
    if flag("--latest"):
        for r in state["releases"]:
            r["isLatest"] = r is rel
else:
    sys.exit("stub gh: unexpected " + " ".join(args))
json.dump(state, open(state_path, "w"))
'''


class World(GitTestCase):
    """origin.git, a `work` clone where "GitHub" merges PRs, and the `clone` versions.py tags from."""

    tags_on = True

    def setUp(self) -> None:
        super().setUp()
        tmp = self.tmp
        self.origin, self.clone, self.work = tmp / "origin.git", tmp / "clone", tmp / "work"
        self.state, self.log = tmp / "gh.json", tmp / "gh.log"
        self.state.write_text(json.dumps({"prs": [], "releases": []}))
        self.log.write_text("")
        (tmp / "gh_stub.py").write_text(STUB)
        (tmp / "release.toml").write_text(
            '[repos.demo]\ngithub = "o/demo"\nbase = "main"\nmerge = "squash"\nclone = "/nonexistent"\n'
            f"tags = {'true' if self.tags_on else 'false'}\n")
        env = mock.patch.dict(os.environ, {"GH_STATE": str(self.state), "GH_LOG": str(self.log),
                                           "EF_RELEASE_TOML": str(tmp / "release.toml"),
                                           "EF_CLONE_DEMO": str(self.clone)})
        env.start()
        self.addCleanup(env.stop)
        gh = mock.patch.object(versions, "GH", [sys.executable, str(tmp / "gh_stub.py")])
        gh.start()
        self.addCleanup(gh.stop)
        self.sh("git", "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.sh("git", "clone", "-q", str(self.origin), str(self.work))
        self.commit("init")
        self.sh("git", "clone", "-q", str(self.origin), str(self.clone))
        self.n = 0

    def commit(self, msg: str) -> str:
        (self.work / "f.txt").write_text(msg)
        self.git(self.work, "add", "-A")
        self.git(self.work, "commit", "-q", "-m", msg)
        self.git(self.work, "push", "-q", "origin", "HEAD:main")
        return self.git(self.work, "rev-parse", "HEAD")

    def merge_pr(self, number: int, title: str) -> str:
        sha = self.commit(title)
        self.n += 1
        data = json.loads(self.state.read_text())
        data["prs"].insert(0, {"number": number, "title": title, "mergeCommit": {"oid": sha},
                               "mergedAt": f"2026-10-23T10:00:{self.n:02d}Z"})
        self.state.write_text(json.dumps(data))
        return sha

    def tag_by_hand(self, tag: str, message: str | None = None) -> None:
        if message is None:
            self.git(self.work, "tag", tag)
        else:
            self.git(self.work, "tag", "-a", "--cleanup=whitespace", tag, "-m", message)
        self.git(self.work, "push", "-q", "origin", tag)

    def run_cli(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = versions.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def remote_tags(self) -> list[str]:
        out = self.sh("git", "ls-remote", "--tags", "--refs", str(self.origin))
        return sorted(line.split("refs/tags/")[1] for line in out.splitlines())

    def tag_commit(self, tag: str) -> str:
        return self.git(self.origin, "rev-parse", f"{tag}^{{commit}}")

    def releases(self) -> list[dict]:
        return json.loads(self.state.read_text())["releases"]

    def writes(self) -> list[list[str]]:
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        return [c[:3] for c in calls if c[:2] in (["release", "create"], ["release", "edit"])]

    def promoted(self) -> None:
        """v1.4.3 tagged by hand and promoted (what prod runs, by the user)."""
        self.tag_by_hand("v1.4.3")
        self.assertEqual(self.run_cli("promote", "demo", "v1.4.3")[0], 0)
        self.log.write_text("")


class Sync(World):
    def setUp(self) -> None:
        super().setUp()
        self.promoted()

    def test_first_patch_creates_the_minor_prerelease_after_promote(self):
        sha = self.merge_pr(71, "Wordle: nginx /wordle/")
        code, _, err = self.run_cli("sync", "demo")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.tag_commit("v1.5.0"), sha)
        rel = self.releases()[0]
        self.assertEqual((rel["name"], rel["tagName"], rel["isPrerelease"]), ("v1.5", "v1.5.0", True))
        self.assertTrue(rel["body"].startswith("- v1.5.0 · #71 Wordle: nginx /wordle/ ("))
        self.assertEqual(self.writes(), [["release", "create", "v1.5.0"]])
        message = self.git(self.clone, "tag", "-l", "--format=%(contents)", "v1.5.0")
        self.assertIn(versions.TAGGED_BY, message)
        self.assertEqual(self.run_cli("sync", "demo")[0], 0)  # nothing new: no tag, no write
        self.assertEqual(self.writes(), [["release", "create", "v1.5.0"]])

    def test_second_patch_moves_the_same_prerelease(self):
        self.merge_pr(71, "One")
        self.run_cli("sync", "demo")
        sha = self.merge_pr(72, "Two")
        self.assertEqual(self.run_cli("sync", "demo")[0], 0)
        self.assertEqual(self.tag_commit("v1.5.1"), sha)
        pre = [r for r in self.releases() if r["name"] == "v1.5"]
        self.assertEqual((len(pre), pre[0]["tagName"], pre[0]["isPrerelease"]), (1, "v1.5.1", True))
        lines = pre[0]["body"].splitlines()
        self.assertTrue(lines[0].startswith("- v1.5.1 · #72 Two (") and lines[1].startswith("- v1.5.0 · #71 One ("))
        self.assertEqual(self.writes()[-1], ["release", "edit", "v1.5.0"])

    def test_promote_then_next_minor(self):
        self.merge_pr(71, "One")
        self.run_cli("sync", "demo")
        self.assertEqual(self.run_cli("promote", "demo")[0], 0)
        rel = next(r for r in self.releases() if r["name"] == "v1.5")
        self.assertEqual((rel["tagName"], rel["isPrerelease"], rel["isLatest"]), ("v1.5.0", False, True))
        self.assertIn("Deployed to prod ", rel["body"])
        self.assertTrue(rel["body"].rstrip().endswith("at v1.5.0"))
        self.assertFalse(next(r for r in self.releases() if r["name"] == "v1.4")["isLatest"])
        self.merge_pr(72, "Two")
        self.run_cli("sync", "demo")
        self.assertIn("v1.6.0", self.remote_tags())

    def test_promote_next_major(self):
        self.merge_pr(71, "One")
        self.run_cli("sync", "demo")
        self.assertEqual(self.run_cli("promote", "demo", "--next-major")[0], 0)
        self.merge_pr(72, "Two")
        self.run_cli("sync", "demo")
        self.assertIn("v2.0.0", self.remote_tags())
        self.assertEqual(self.releases()[0]["name"], "v2.0")

    def test_old_next_major_marker_still_counts(self):
        self.assertEqual(versions.next_tag("v1.5.0", {"isPrerelease": False}, "x\n<!-- agent-runner:next_major -->"),
                         "v2.0.0")
        self.assertEqual(versions.next_tag("v1.5.0", {"isPrerelease": False}, "x"), "v1.6.0")
        self.assertEqual(versions.next_tag("v1.5.0", {"isPrerelease": True}, ""), "v1.5.1")

    def test_two_prs_in_one_sync_make_one_tag(self):
        self.merge_pr(71, "One")
        sha = self.merge_pr(72, "Two")
        self.assertEqual(self.run_cli("sync", "demo")[0], 0)
        self.assertEqual(self.remote_tags(), ["v1.4.3", "v1.5.0"])
        self.assertEqual(self.tag_commit("v1.5.0"), sha)
        self.assertTrue(self.releases()[0]["body"].startswith("- v1.5.0 · #72 Two, #71 One ("))

    def test_direct_runtime_commit_tags_after_push_ci(self):
        sha = self.commit("hotfix straight to main")
        state = json.loads(self.state.read_text())
        state["ci"] = [{"status": "in_progress", "conclusion": ""}]
        self.state.write_text(json.dumps(state))
        code, out, _ = self.run_cli("sync", "demo")
        self.assertEqual(code, 0)
        self.assertIn("wait for green push CI", out)
        self.assertEqual(self.remote_tags(), ["v1.4.3"])
        state.pop("ci")
        self.state.write_text(json.dumps(state))
        self.assertEqual(self.run_cli("sync", "demo")[0], 0)
        self.assertEqual(self.tag_commit("v1.5.0"), sha)
        self.assertIn(f"Commit {sha[:12]} hotfix straight to main", self.releases()[0]["body"])

    def test_direct_docs_do_not_tag(self):
        (self.work / "README.md").write_text("Docs")
        self.git(self.work, "add", "README.md")
        self.git(self.work, "commit", "-qm", "docs only")
        self.git(self.work, "push", "-q", "origin", "HEAD:main")
        self.assertEqual(self.run_cli("sync", "demo")[0], 0)
        self.assertEqual(self.remote_tags(), ["v1.4.3"])

    def test_dry_run_pushes_nothing(self):
        self.merge_pr(71, "One")
        code, out, _ = self.run_cli("sync", "demo", "--dry-run")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("would tag v1.5.0 on "))
        self.assertEqual((self.remote_tags(), self.writes()), (["v1.4.3"], []))

    def test_release_step_failed_is_repaired_next_sync(self):
        self.merge_pr(71, "One")
        self.run_cli("sync", "demo")
        self.merge_pr(72, "Two")
        data = json.loads(self.state.read_text())
        data["releases"] = [r for r in data["releases"] if r["name"] != "v1.5"]  # as if `release create` had failed
        self.state.write_text(json.dumps(data))
        self.assertEqual(self.run_cli("sync", "demo")[0], 0)
        rel = self.releases()[0]
        self.assertEqual((rel["name"], rel["tagName"], rel["isPrerelease"]), ("v1.5", "v1.5.1", True))

    def test_status(self):
        self.merge_pr(71, "One")
        self.run_cli("sync", "demo")
        self.assertEqual(self.run_cli("status", "demo")[1].splitlines(),
                         ["newest tag: v1.5.0", "pre-release: v1.5 on v1.5.0", "full release: v1.4 on v1.4.3"])

    def test_local_only_tag_is_ignored(self):
        self.git(self.clone, "tag", "v9.9.9")  # in the dev clone, never pushed
        self.merge_pr(71, "One")
        self.assertEqual(self.run_cli("sync", "demo")[0], 0)
        self.assertEqual(self.remote_tags(), ["v1.4.3", "v1.5.0"])


class Waiting(World):
    def test_untagged_minor_waits_for_promote(self):
        code, _, err = self.run_cli("sync", "demo")
        self.assertEqual(code, 3)
        self.assertIn("no vX.Y.Z tag yet", err)
        self.tag_by_hand("v1.4.3")
        self.merge_pr(71, "One")
        code, _, err = self.run_cli("sync", "demo")
        self.assertEqual(code, 3)
        self.assertIn("no release for v1.4 yet: run `scripts/agent/versions.py promote demo <tag>`", err)
        self.assertEqual((self.remote_tags(), self.writes()), (["v1.4.3"], []))

    def test_agent_runner_tag_without_release_counts_as_ours(self):
        """A tag agent-runner's sync made (old trailer) whose release step failed: patch on, as before the port."""
        self.tag_by_hand("v1.4.3", "v1.4.3\n\n#70 Zero\n\nTagged-by: agent-runner versions sync")
        sha = self.merge_pr(71, "One")
        code, _, err = self.run_cli("sync", "demo")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.tag_commit("v1.4.4"), sha)
        rel = self.releases()[0]
        self.assertEqual((rel["name"], rel["tagName"], rel["isPrerelease"]), ("v1.4", "v1.4.4", True))
        self.assertIn("v1.4.3 · #70 Zero", rel["body"])

    def test_new_trailer_counts_as_ours(self):
        self.tag_by_hand("v1.4.3", f"v1.4.3\n\n#70 Zero\n\n{versions.TAGGED_BY}")
        self.merge_pr(71, "One")
        self.assertEqual(self.run_cli("sync", "demo")[0], 0)
        self.assertIn("v1.4.4", self.remote_tags())


class Off(World):
    tags_on = False

    def test_tags_false_sync_is_off_but_status_works(self):
        self.tag_by_hand("v1.0.0")
        self.merge_pr(1, "One")
        self.assertEqual(self.run_cli("sync", "demo")[0], 4)
        self.assertEqual(self.remote_tags(), ["v1.0.0"])
        self.assertTrue(self.run_cli("status", "demo")[1].startswith("newest tag: v1.0.0\n"))

    def test_unknown_repo_is_off(self):
        self.assertEqual(self.run_cli("sync", "nope")[0], 4)

    def test_missing_clone_is_off(self):
        with mock.patch.dict(os.environ, {"EF_CLONE_DEMO": str(self.tmp / "missing")}):
            code, _, err = self.run_cli("sync", "demo")
        self.assertEqual(code, 4)
        self.assertIn("EF_CLONE_DEMO", err)


class Table(GitTestCase):
    def test_release_toml_lists_the_four_repos(self):
        with mock.patch.dict(os.environ, {"EF_RELEASE_TOML": str(ROOT / "agents" / "release.toml"),
                                          "HOME": str(self.tmp), "USERPROFILE": str(self.tmp)}):
            os.environ.pop("EF_CLONE_XMAS_GIFTS", None)
            rows = {name: versions.entry(name) for name in ("engineerfamily", "strelitzia", "wordle", "xmas-gifts")}
            with mock.patch.dict(os.environ, {"EF_CLONE_XMAS_GIFTS": "/elsewhere"}):
                override = versions.entry("xmas-gifts")["clone"]
        self.assertEqual(rows["strelitzia"]["github"], "SiddharthEngineer/Strelitzia")
        self.assertEqual((rows["strelitzia"]["base"], rows["strelitzia"]["merge"]), ("trunk", "rebase"))
        self.assertEqual(rows["wordle"]["clone"], self.tmp / "src" / "Wordle")
        self.assertEqual(rows["engineerfamily"]["clone"], self.tmp / "src" / "engineerfamily")
        self.assertEqual(override, Path("/elsewhere"))
        self.assertTrue(all(row["tags"] for row in rows.values()))
