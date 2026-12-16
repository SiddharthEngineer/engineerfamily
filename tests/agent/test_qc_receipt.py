"""scripts/agent/qc_receipt.py: approve records exactly what preprod runs as a `qc/release` commit status on the tag's
commit; verify accepts only an approval whose child commits equal every pin. Git remotes are temp bare repos via
insteadOf; the status API is an in-memory fake of `gh api`."""

from __future__ import annotations

import contextlib
import io
import hashlib
import json
import os
from unittest import mock

from helpers import GitTestCase

import qc_receipt  # noqa: E402

CHILDREN = {"strelitzia": "Strelitzia", "wordle": "Wordle", "wishlists": "xmas-gifts"}
ENV = {"engineerfamily": "PREPROD_DIR", "Strelitzia": "STRELITZIA_PREPROD_DIR", "Wordle": "WORDLE_PREPROD_DIR",
       "xmas-gifts": "XMAS_PREPROD_DIR"}


class Receipt(GitTestCase):
    def setUp(self) -> None:
        super().setUp()
        gh = self.tmp / "gh"
        with open(self.tmp / "gitconfig", "a") as f:  # https://github.com/<slug>.git -> <tmp>/gh/<slug>.git
            f.write(f'[url "{gh.as_posix()}/"]\n\tinsteadOf = https://github.com/\n')
        self.work = {}
        for name in ("engineerfamily", *CHILDREN.values()):
            work = self.tmp / f"work-{name}"
            self.git(self.tmp, "init", "-q", str(work))
            self.work[name] = work
            self.sh("git", "init", "-q", "--bare", str(gh / "SiddharthEngineer" / f"{name}.git"))
            self.git(work, "remote", "add", "origin", f"https://github.com/SiddharthEngineer/{name}.git")
        for name in CHILDREN.values():
            self.commit(name, "one", "v1.0.0")
            self.commit(name, "two", "v1.1.0")
        self.pins("v1.0.0")
        self.commit("engineerfamily", "site one", "v2.0.0")
        self.pins("v1.1.0")
        self.commit("engineerfamily", "site two", "v2.1.0")
        self.site = self.tmp / "dev-ef"
        self.sh("git", "clone", "-q", "https://github.com/SiddharthEngineer/engineerfamily.git", str(self.site))
        env = {"EF_CLONE_ENGINEERFAMILY": str(self.site)}
        for name, var in ENV.items():
            path = self.tmp / f"{name}-preprod"
            self.sh("git", "clone", "-q", f"https://github.com/SiddharthEngineer/{name}.git", str(path))
            env[var] = str(path)
        self.statuses: dict[str, list[dict]] = {}
        self.poster = "SiddharthEngineer"  # the account gh posts as  # sha -> statuses, newest first (as GitHub lists them)
        for patch in (mock.patch.dict(os.environ, env), mock.patch.object(qc_receipt, "gh_api", self.fake_api)):
            patch.start()
            self.addCleanup(patch.stop)

    def fake_api(self, *args: str) -> str:
        if args[:2] == ("-X", "POST"):
            sha = args[2].rsplit("/", 1)[1]
            self.assertTrue(args[2].startswith("repos/SiddharthEngineer/engineerfamily/statuses/"))
            fields = dict(a.split("=", 1) for a in args[4::2])
            st = {**fields, "created_at": "2026-12-16T00:00:00Z", "creator": {"login": self.poster}}
            self.statuses.setdefault(sha, []).insert(0, st)
            return json.dumps(st)
        # --paginate <url> --jq '.[] | select(.context == "qc/release") | tojson': every page, one JSON per line.
        self.assertEqual((args[0], args[2]), ("--paginate", "--jq"))
        sha = args[1].split("/commits/", 1)[1].split("/", 1)[0]
        pages = [{"context": "ci", "state": "success"}] * 150 + self.statuses.get(sha, [])  # 150 newer CI statuses
        return "".join(json.dumps(st) + "\n" for st in pages if st["context"] == "qc/release")

    def status(self, tag: str) -> dict | None:
        found = self.statuses.get(self.sha("engineerfamily", tag), [])
        return found[0] if found else None

    def commit(self, name: str, msg: str, tag: str) -> None:
        work = self.work[name]
        with open(work / "log.txt", "a") as f:
            f.write(msg + "\n")
        self.git(work, "add", "-A")
        self.git(work, "commit", "-qm", msg)
        self.git(work, "tag", "-a", tag, "-m", tag)
        self.git(work, "push", "-q", "--tags", "origin", "HEAD:refs/heads/main")

    def pins(self, tag: str) -> None:
        text = "".join(f'[{comp}]\nrepo = "SiddharthEngineer/{repo}"\ntag = "{tag}"\nservice = "{comp}"\n\n'
                       for comp, repo in CHILDREN.items())
        (self.work["engineerfamily"] / "components.toml").write_text(text)

    def stage(self, site_tag: str, child_tag: str) -> None:
        """preprod-deploy ref=<site_tag> pinned=1, as far as the checkouts go."""
        for name, var in ENV.items():
            self.git(os.environ[var], "checkout", "-q", "--detach", site_tag if name == "engineerfamily" else child_tag)

    def cli(self, *args: str) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = qc_receipt.main(list(args))
        return code, out.getvalue() + err.getvalue()

    def sha(self, name: str, tag: str) -> str:
        return self.git(self.work[name], "rev-parse", f"{tag}^{{commit}}")

    def test_approve_then_verify(self):
        self.stage("v2.1.0", "v1.1.0")
        code, out = self.cli("approve", "v2.1.0", "--report", "https://example.invalid/report")
        self.assertEqual(code, 0, out)
        st = self.status("v2.1.0")
        self.assertEqual((st["context"], st["state"], st["target_url"]), ("qc/release", "success",
                                                                          "https://example.invalid/report"))
        batch = {"engineerfamily": self.sha("engineerfamily", "v2.1.0"),
                 **{n.lower(): self.sha(n, "v1.1.0") for n in ("Strelitzia", "Wordle", "xmas-gifts")}}
        digest = hashlib.sha256(json.dumps(batch, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        self.assertEqual(st["description"], f"Browser QC passed; batch sha256 {digest}")
        self.assertLessEqual(len(st["description"]), 140)
        code, out = self.cli("verify", "v2.1.0")
        self.assertEqual(code, 0, out)
        self.assertIn("https://example.invalid/report", out)

    def test_approve_refuses_when_preprod_is_not_the_tag(self):
        self.stage("v2.0.0", "v1.0.0")
        code, out = self.cli("approve", "v2.1.0")
        self.assertEqual(code, 1)
        self.assertIn("not v2.1.0", out)
        self.assertEqual(self.statuses, {})

    def test_approve_refuses_when_a_child_is_not_at_its_pin(self):
        self.stage("v2.1.0", "v1.0.0")  # children floated elsewhere
        code, out = self.cli("approve", "v2.1.0")
        self.assertEqual(code, 1)
        self.assertIn("not v2.1.0's pinned batch", out)
        self.assertEqual(self.statuses, {})

    def test_verify_without_approval_fails(self):
        code, out = self.cli("verify", "v2.1.0")
        self.assertEqual(code, 1)
        self.assertIn("no browser QC approval for v2.1.0", out)

    def test_approval_is_per_tag(self):
        self.stage("v2.0.0", "v1.0.0")
        self.assertEqual(self.cli("approve", "v2.0.0")[0], 0)
        self.assertEqual(self.cli("verify", "v2.0.0")[0], 0)
        self.assertEqual(self.cli("verify", "v2.1.0")[0], 1)

    def test_verify_refuses_a_moved_child_tag(self):
        self.stage("v2.1.0", "v1.1.0")
        self.assertEqual(self.cli("approve", "v2.1.0")[0], 0)
        self.commit("Wordle", "three", "v1.2.0")  # Wordle's v1.1.0 is moved after QC
        self.git(self.work["Wordle"], "tag", "-f", "-a", "v1.1.0", "-m", "moved")
        self.git(self.work["Wordle"], "push", "-q", "-f", "origin", "refs/tags/v1.1.0")
        code, out = self.cli("verify", "v2.1.0")
        self.assertEqual(code, 1)
        self.assertIn("do not match v2.1.0", out)

    def approved(self) -> dict:
        self.stage("v2.1.0", "v1.1.0")
        self.assertEqual(self.cli("approve", "v2.1.0")[0], 0)
        return self.status("v2.1.0")

    def test_only_an_approver_counts(self):
        st = self.approved()
        st["creator"] = {"login": "someone-else"}  # a valid-looking approval from another identity
        code, out = self.cli("verify", "v2.1.0")
        self.assertEqual(code, 1)
        self.assertIn("no browser QC approval", out)
        with mock.patch.dict(os.environ, {"EF_QC_APPROVERS": "SiddharthEngineer, someone-else"}):
            self.assertEqual(self.cli("verify", "v2.1.0")[0], 0)

    def test_skip_after_a_moved_child_tag_is_recorded(self):
        self.approved()
        self.commit("Wordle", "three", "v1.2.0")  # Wordle's v1.1.0 moves after QC: the approval no longer fits
        self.git(self.work["Wordle"], "tag", "-f", "-a", "v1.1.0", "-m", "moved")
        self.git(self.work["Wordle"], "push", "-q", "-f", "origin", "refs/tags/v1.1.0")
        code, out = self.cli("skip", "v2.1.0")
        self.assertEqual(code, 0, out)
        self.assertNotIn("already passed", out)
        self.assertEqual(self.status("v2.1.0")["state"], "failure")
        self.assertEqual(self.cli("skipped", "v2.1.0")[0], 0)

    def test_approve_and_skip_fail_as_another_account(self):
        self.poster = "some-app[bot]"
        self.stage("v2.1.0", "v1.1.0")
        code, out = self.cli("approve", "v2.1.0")
        self.assertEqual(code, 1)
        self.assertIn("posted as some-app[bot]", out)
        code, out = self.cli("skip", "v2.1.0")
        self.assertEqual(code, 1)  # prod-release stops: a skip skipped can't see is no record
        self.assertIn("posted as some-app[bot]", out)

    def test_untrusted_newer_status_is_ignored(self):
        self.approved()
        sha = self.sha("engineerfamily", "v2.1.0")
        self.statuses[sha].insert(0, {"context": "qc/release", "state": "failure", "description": "x",
                                      "creator": {"login": "someone-else"}})
        self.assertEqual(self.cli("verify", "v2.1.0")[0], 0)

    def test_hash_must_match_exactly(self):
        st = self.approved()
        full = st["description"]
        for bad in (full[:-1], full[:-20], full[:-1] + ("0" if full[-1] != "0" else "1")):
            with self.subTest(bad=bad[-8:]):
                st["description"] = bad
                code, out = self.cli("verify", "v2.1.0")
                self.assertEqual(code, 1)
                self.assertIn("do not match v2.1.0", out)

    def test_newest_status_wins(self):
        self.stage("v2.1.0", "v1.1.0")
        self.assertEqual(self.cli("approve", "v2.1.0")[0], 0)
        sha = self.sha("engineerfamily", "v2.1.0")
        self.statuses[sha].insert(0, {"context": "qc/release", "state": "failure", "description": "revoked",
                                      "creator": {"login": "SiddharthEngineer"}})
        self.assertEqual(self.cli("verify", "v2.1.0")[0], 1)

    def test_bad_tag_is_refused(self):
        self.assertEqual(self.cli("verify", "main")[0], 1)
        self.assertEqual(self.cli("approve", "v1.2")[0], 1)
        self.assertEqual(self.cli("skip", "main")[0], 1)

    def test_skip_is_recorded_but_never_approves(self):
        self.assertEqual(self.cli("skipped", "v2.1.0")[0], 1)
        code, out = self.cli("skip", "v2.1.0")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.status("v2.1.0")["state"], "failure")
        code, out = self.cli("skipped", "v2.1.0")
        self.assertEqual(code, 0, out)
        self.assertIn("v2.1.0 shipped without browser QC on ", out)
        code, out = self.cli("verify", "v2.1.0")
        self.assertEqual(code, 1)
        self.assertIn("no browser QC approval for v2.1.0 (it shipped with qc=skip)", out)

    def test_skip_never_overwrites_an_approval(self):
        self.stage("v2.1.0", "v1.1.0")
        self.assertEqual(self.cli("approve", "v2.1.0")[0], 0)
        code, out = self.cli("skip", "v2.1.0")
        self.assertEqual(code, 0, out)
        self.assertIn("already passed browser QC", out)
        self.assertEqual(self.status("v2.1.0")["state"], "success")
        self.assertEqual(self.cli("skipped", "v2.1.0")[0], 1)
        self.assertEqual(self.cli("verify", "v2.1.0")[0], 0)
