"""scripts/agent/qc_receipt.py: approve records exactly what preprod runs; verify accepts only a receipt whose commits
equal the site tag and every pin (as agent-runner's qc --verify-release). GitHub is temp bare repos via insteadOf."""

from __future__ import annotations

import contextlib
import io
import json
import os
import stat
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
        env = {"EF_STATE": str(self.tmp / "state"), "AGENT_RUNNER_STATE": str(self.tmp / "old-state"),
               "EF_CLONE_ENGINEERFAMILY": str(self.site)}
        for name, var in ENV.items():
            path = self.tmp / f"{name}-preprod"
            self.sh("git", "clone", "-q", f"https://github.com/SiddharthEngineer/{name}.git", str(path))
            env[var] = str(path)
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)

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
        path = self.tmp / "state" / "qc" / "approved-v2.1.0.json"
        data = json.loads(path.read_text())
        self.assertEqual(data["commits"], {name: self.sha(name, "v2.1.0" if name == "engineerfamily" else "v1.1.0")
                                           for name in ENV})
        self.assertEqual(data["report"], "https://example.invalid/report")
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        code, out = self.cli("verify", "v2.1.0")
        self.assertEqual(code, 0, out)

    def test_approve_refuses_when_preprod_is_not_the_tag(self):
        self.stage("v2.0.0", "v1.0.0")
        code, out = self.cli("approve", "v2.1.0")
        self.assertEqual(code, 1)
        self.assertIn("not v2.1.0", out)
        self.assertFalse((self.tmp / "state" / "qc" / "approved-v2.1.0.json").exists())

    def test_approve_refuses_when_a_child_is_not_at_its_pin(self):
        self.stage("v2.1.0", "v1.0.0")  # children floated elsewhere
        code, out = self.cli("approve", "v2.1.0")
        self.assertEqual(code, 1)
        self.assertIn("not v2.1.0's pinned batch", out)

    def test_verify_without_receipt_fails(self):
        code, out = self.cli("verify", "v2.1.0")
        self.assertEqual(code, 1)
        self.assertIn("no approved browser QC receipt for v2.1.0", out)

    def test_verify_refuses_a_receipt_for_other_commits(self):
        self.stage("v2.0.0", "v1.0.0")
        self.assertEqual(self.cli("approve", "v2.0.0")[0], 0)
        receipt = self.tmp / "state" / "qc"
        (receipt / "approved-v2.1.0.json").write_text((receipt / "approved-v2.0.0.json").read_text())
        code, out = self.cli("verify", "v2.1.0")
        self.assertEqual(code, 1)
        self.assertIn("do not match v2.1.0", out)

    def test_verify_refuses_one_wrong_child(self):
        commits = {name: self.sha(name, "v2.1.0" if name == "engineerfamily" else "v1.1.0") for name in ENV}
        commits["Wordle"] = self.sha("Wordle", "v1.0.0")
        (self.tmp / "state" / "qc").mkdir(parents=True)
        (self.tmp / "state" / "qc" / "approved-v2.1.0.json").write_text(json.dumps({"commits": commits}))
        self.assertEqual(self.cli("verify", "v2.1.0")[0], 1)

    def test_verify_accepts_an_agent_runner_receipt(self):
        commits = {name: self.sha(name, "v2.1.0" if name == "engineerfamily" else "v1.1.0") for name in ENV}
        old = self.tmp / "old-state" / "qc"
        old.mkdir(parents=True)
        (old / "approved-v2.1.0.json").write_text(json.dumps({"commits": commits, "issue": None}))
        code, out = self.cli("verify", "v2.1.0")
        self.assertEqual(code, 0, out)

    def test_bad_tag_is_refused(self):
        self.assertEqual(self.cli("verify", "main")[0], 1)
        self.assertEqual(self.cli("approve", "v1.2")[0], 1)
        self.assertEqual(self.cli("skip", "main")[0], 1)

    def test_skip_is_recorded_but_never_approves(self):
        self.assertEqual(self.cli("skipped", "v2.1.0")[0], 1)
        code, out = self.cli("skip", "v2.1.0")
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads((self.tmp / "state" / "qc" / "skipped-v2.1.0.json").read_text())["tag"], "v2.1.0")
        code, out = self.cli("skipped", "v2.1.0")
        self.assertEqual(code, 0, out)
        self.assertIn("v2.1.0 shipped without browser QC on ", out)
        code, out = self.cli("verify", "v2.1.0")
        self.assertEqual(code, 1)
        self.assertIn("no approved browser QC receipt for v2.1.0 (it shipped with qc=skip)", out)
