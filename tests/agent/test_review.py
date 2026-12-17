"""scripts/agent/review.py: who reviews (labels, the PR body line), JSON validation, the overall verdict, and that a
failed or invalid review never produces review-ok. subprocess and gh are mocked: no real agent or GitHub call."""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401 - puts scripts/agent on sys.path

import review  # noqa: E402

GOOD = {"verdict": "ok", "summary": "Looks right.", "findings": [], "browser_checks": []}
BAD = {"verdict": "changes", "summary": "One bug.",
       "findings": [{"path": "a.py", "line": 3, "severity": "P1", "body": "off by one"}], "browser_checks": ["x"]}


def done(stdout: str = "", stderr: str = "", code: int = 0) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess([], code, stdout, stderr)


class Request(unittest.TestCase):
    def test_labels(self) -> None:
        self.assertEqual(review.requested_agents("review", ""), ("claude", "codex"))
        self.assertEqual(review.requested_agents("review-claude", "Reviewers: codex"), ("claude",))
        self.assertEqual(review.requested_agents("review-codex", ""), ("codex",))

    def test_body_line(self) -> None:
        self.assertEqual(review.requested_agents(None, "Summary\n\nReviewers: codex\n"), ("codex",))
        self.assertEqual(review.requested_agents(None, "**Reviewers:** claude"), ("claude",))
        self.assertEqual(review.requested_agents(None, "- reviewers: Both"), ("claude", "codex"))
        self.assertEqual(review.requested_agents(None, "Reviewers: claude, codex"), ("claude", "codex"))

    def test_default_and_unknown_mean_both(self) -> None:
        self.assertEqual(review.requested_agents(None, "no line here"), ("claude", "codex"))
        self.assertEqual(review.requested_agents(None, ""), ("claude", "codex"))
        self.assertEqual(review.requested_agents(None, "Reviewers: gemini"), ("claude", "codex"))
        self.assertEqual(review.requested_agents("qc-passed", "Reviewers: codex"), ("codex",))

    def test_agents_flag(self) -> None:
        self.assertEqual(review.requested_agents(None, "Reviewers: codex", "claude"), ("claude",))
        with self.assertRaises(SystemExit):
            review.requested_agents(None, "", "gpt")


class Validate(unittest.TestCase):
    def test_good(self) -> None:
        self.assertEqual(review.validate(dict(GOOD)), GOOD)
        self.assertEqual(review.validate(json.loads(json.dumps(BAD))), BAD)

    def test_bad(self) -> None:
        cases = [
            [],
            {k: v for k, v in GOOD.items() if k != "verdict"},
            {**GOOD, "verdict": "approve"},
            {**GOOD, "summary": " "},
            {**GOOD, "findings": "none"},
            {**BAD, "verdict": "ok"},
            {**GOOD, "verdict": "changes"},
            {**BAD, "findings": [{**BAD["findings"][0], "severity": "P2"}]},
            {**BAD, "findings": [{**BAD["findings"][0], "line": "3"}]},
            {**BAD, "findings": [{**BAD["findings"][0], "line": True}]},
            {**BAD, "findings": [{**BAD["findings"][0], "line": 0}]},
            {**BAD, "findings": [{**BAD["findings"][0], "path": ""}]},
            {**BAD, "findings": [{"path": "a", "line": 1, "severity": "P0"}]},
            {**GOOD, "browser_checks": [1]},
        ]
        for c in cases:
            with self.subTest(c=c), self.assertRaises(review.ReviewError):
                review.validate(c)

    def test_extract_json(self) -> None:
        self.assertEqual(review.extract_json(json.dumps(GOOD)), GOOD)
        self.assertEqual(review.extract_json("Here:\n```json\n" + json.dumps(GOOD) + "\n```"), GOOD)
        self.assertEqual(review.extract_json("verdict follows " + json.dumps(GOOD) + " done"), GOOD)
        for text in ("", "   ", "all good!", "{not json}"):
            with self.subTest(text=text), self.assertRaises(review.ReviewError):
                review.extract_json(text)


class Overall(unittest.TestCase):
    both = ("claude", "codex")

    def test_ok_needs_every_requested_agent(self) -> None:
        self.assertEqual(review.overall({"claude-ok", "codex-ok"}, self.both, set()), "review-ok")
        self.assertIsNone(review.overall({"claude-ok"}, self.both, set()))
        self.assertEqual(review.overall({"claude-ok"}, ("claude",), set()), "review-ok")

    def test_any_changes_wins(self) -> None:
        self.assertEqual(review.overall({"claude-ok", "codex-changes"}, self.both, set()), "review-changes")
        # A Claude-only re-run that passes doesn't hide Codex's earlier changes.
        self.assertEqual(review.overall({"claude-ok", "codex-changes"}, ("claude",), set()), "review-changes")

    def test_failure_never_ok(self) -> None:
        self.assertIsNone(review.overall({"claude-ok", "codex-ok"}, self.both, {"codex"}))
        self.assertEqual(review.overall({"claude-changes"}, self.both, {"codex"}), "review-changes")
        self.assertIsNone(review.overall(set(), (), set()))


class Agents(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_env_has_no_github_token(self) -> None:
        base = {"HOME": str(self.tmp), "PATH": "/usr/bin", "GH_TOKEN": "ghs_x", "GITHUB_TOKEN": "ghs_y",
                "ACTIONS_RUNTIME_TOKEN": "z", "CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat-abc"}
        with mock.patch.object(review, "ENV_FILE", self.tmp / "missing"):
            claude, codex = review.agent_env("claude", base), review.agent_env("codex", base)
        for env in (claude, codex):
            self.assertFalse({"GH_TOKEN", "GITHUB_TOKEN", "ACTIONS_RUNTIME_TOKEN"} & set(env))
        self.assertEqual(claude["CLAUDE_CODE_OAUTH_TOKEN"], "sk-ant-oat-abc")
        self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", codex)

    @unittest.skipIf(os.name == "nt", "POSIX file modes")
    def test_env_file_must_be_private(self) -> None:
        f = self.tmp / "env"
        f.write_text("CLAUDE_CODE_OAUTH_TOKEN=tok\n")
        f.chmod(0o644)
        with self.assertRaises(SystemExit):
            review.load_env_file(f)
        f.chmod(0o600)
        self.assertEqual(review.load_env_file(f), {"CLAUDE_CODE_OAUTH_TOKEN": "tok"})

    def test_claude_structured_output(self) -> None:
        out = json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "",
                          "structured_output": BAD})
        with mock.patch.object(review.subprocess, "run", return_value=done(out)) as run:
            self.assertEqual(review.run_claude("p", self.tmp, {}, []), BAD)
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[:4], ["claude", "-p", "--model", "claude-opus-5-5"])
        allowed = cmd[cmd.index("--allowedTools") + 1]
        self.assertNotIn("gh ", allowed)
        self.assertNotIn("Edit", allowed)

    def test_claude_failures(self) -> None:
        cases = [
            done(json.dumps({"type": "result", "is_error": True, "result": "Not logged in"}), code=1),
            done(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "LGTM!"})),
            done("", "boom", 1),
        ]
        for c in cases:
            with self.subTest(c=c), mock.patch.object(review.subprocess, "run", return_value=c), \
                    self.assertRaises(review.ReviewError):
                review.run_claude("p", self.tmp, {}, [])
        with mock.patch.object(review.subprocess, "run", side_effect=subprocess.TimeoutExpired("claude", 1)), \
                self.assertRaisesRegex(review.ReviewError, "timed out"):
            review.run_claude("p", self.tmp, {}, [])

    def test_codex(self) -> None:
        def fake(cmd, **kw):
            Path(cmd[cmd.index("-o") + 1]).write_text(json.dumps(GOOD))
            self.assertIn("read-only", cmd)
            return done('{"type":"turn.completed"}\n')
        with mock.patch.object(review.subprocess, "run", side_effect=fake):
            self.assertEqual(review.run_codex("p", self.tmp, {}, []), GOOD)

    def test_codex_error_is_the_reason_only(self) -> None:
        events = '{"type":"item.completed","item":{"text":"transcript"}}\n{"type":"error","message":"usage limit hit"}\n'
        with mock.patch.object(review.subprocess, "run", return_value=done(events, "lots of transcript", 1)), \
                self.assertRaises(review.ReviewError) as e:
            review.run_codex("p", self.tmp, {}, [])
        self.assertEqual(str(e.exception), "usage limit hit")

    def test_secret_in_answer_is_not_posted(self) -> None:
        leaked = {**GOOD, "summary": "token sk-ant-oat01-abcdefghijklmnop"}
        with mock.patch.dict(review.RUNNERS, {"claude": lambda *a: leaked}), \
                mock.patch.object(review, "ENV_FILE", self.tmp / "missing"), \
                self.assertRaisesRegex(review.ReviewError, "credential"):
            review.review_with("claude", "p", self.tmp)
        self.assertNotIn("abcdefghij", review.safe("bad sk-ant-oat01-abcdefghijklmnop here", []))
        self.assertEqual(review.safe("x mysecretvalue1234 y", ["mysecretvalue1234"]), "x [redacted] y")


class Main(unittest.TestCase):
    """main() end to end, with a fake gh that keeps the PR's labels and records reviews."""

    def setUp(self) -> None:
        self.labels = {"review", "claude-ok", "review-ok", "qc-requested"}
        self.reviews: list[dict] = []
        self.calls: list[list[str]] = []
        patch = mock.patch.object(review, "gh", side_effect=self.gh)
        patch.start()
        self.addCleanup(patch.stop)
        self.moves: list = []
        self.child_warnings: list[str] = []
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        for name, fn in (("diff_base", lambda *a: "b" * 40), ("pin_moves", self.fake_moves),
                         ("make_scratch", lambda *a: Path(scratch.name) / ".ef-review-x"),
                         ("rmtree", lambda *a: None),
                         ("fetch_children", lambda *a: ("", self.child_warnings))):
            p = mock.patch.object(review, name, side_effect=fn)
            p.start()
            self.addCleanup(p.stop)

    def fake_moves(self, *a):
        if isinstance(self.moves, Exception):
            raise self.moves
        return self.moves

    def gh(self, *args, input=None, check=True):
        self.calls.append(list(args))
        if args[:2] == ("pr", "view"):
            return done(json.dumps({"title": "t", "body": "Reviewers: both", "headRefOid": "abc",
                                    "baseRefName": "main", "labels": [{"name": n} for n in self.labels]}))
        if args[:2] == ("label", "list"):
            return done(json.dumps([{"name": n} for n in review.LABELS]))
        if args[:3] == ("api", "-X", "DELETE"):
            self.labels.discard(args[3].rsplit("/", 1)[1])
            return done()
        if args[:3] == ("api", "-X", "POST") and args[3].endswith("/labels"):
            self.labels.add(args[5].split("=", 1)[1])
            return done()
        if args[:3] == ("api", "-X", "POST") and args[3].endswith("/reviews"):
            self.reviews.append(json.loads(input))
            return done("{}")
        raise AssertionError(f"unexpected gh {args}")

    def run_main(self, runners: dict, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with mock.patch.dict(review.RUNNERS, runners), mock.patch.object(review, "ENV_FILE", Path("/nonexistent")), \
                contextlib.redirect_stdout(out):
            code = review.main(["--repo", "o/r", "--pr", "7", *argv])
        return code, out.getvalue()

    def fail(self, *a):
        raise review.ReviewError("Not logged in")

    def test_both_ok(self) -> None:
        code, _ = self.run_main({"claude": lambda *a: GOOD, "codex": lambda *a: GOOD}, "--label", "review")
        self.assertEqual(code, 0)
        self.assertEqual(self.labels, {"claude-ok", "codex-ok", "review-ok", "qc-requested"})
        self.assertEqual(sorted(r["body"].splitlines()[0] for r in self.reviews),
                         ["## Claude review: no P0/P1 findings", "## Codex review: no P0/P1 findings"])

    def test_changes_posts_inline(self) -> None:
        code, _ = self.run_main({"claude": lambda *a: GOOD, "codex": lambda *a: BAD})
        self.assertEqual(code, 0)
        self.assertIn("review-changes", self.labels)
        self.assertNotIn("review-ok", self.labels)
        codex = next(r for r in self.reviews if r["body"].startswith("## Codex"))
        self.assertEqual(codex["comments"][0]["path"], "a.py")
        self.assertEqual(codex["commit_id"], "abc")

    def test_failure_fails_loudly_and_never_ok(self) -> None:
        code, out = self.run_main({"claude": lambda *a: GOOD, "codex": self.fail}, "--label", "review")
        self.assertEqual(code, 1)
        self.assertIn("::error::Codex review did not run: Not logged in", out)
        self.assertNotIn("review-ok", self.labels)
        self.assertNotIn("codex-ok", self.labels)
        self.assertEqual(len(self.reviews), 1)

    def test_driver_crash_is_a_failure(self) -> None:
        def crash(*a):
            raise KeyError("x")
        code, _ = self.run_main({"claude": crash, "codex": lambda *a: GOOD}, "--label", "review")
        self.assertEqual(code, 1)
        self.assertNotIn("review-ok", self.labels)

    def test_rerun_one_agent_keeps_the_other_pair(self) -> None:
        self.labels = {"review-codex", "claude-ok", "codex-changes", "review-changes"}
        code, _ = self.run_main({"codex": lambda *a: GOOD}, "--label", "review-codex")
        self.assertEqual(code, 0)
        self.assertEqual(self.labels, {"claude-ok", "codex-ok", "review-ok"})

    def test_dry_run_writes_nothing(self) -> None:
        code, out = self.run_main({"claude": lambda *a: BAD, "codex": self.fail}, "--dry-run")
        self.assertEqual(code, 1)
        self.assertIn("would post the Claude review", out)
        self.assertEqual(self.reviews, [])
        self.assertTrue(all(c[:2] == ["pr", "view"] for c in self.calls))


    def test_release_pins_failure_is_a_warning(self) -> None:
        self.labels = {"release-pins"}
        code, out = self.run_main({"claude": lambda *a: GOOD, "codex": self.fail})
        self.assertEqual(code, 0)  # make prod-release waits on this job: never a red check
        self.assertIn("::warning::Codex review did not run", out)
        self.assertNotIn("review-ok", self.labels)

    def test_unfetched_child_blocks_review_ok(self) -> None:
        self.moves = [("kid", "o/kid", "v1.0.0", "v1.1.0")]
        self.child_warnings = ["kid v1.0.0 -> v1.1.0: could not fetch (gone)"]
        code, out = self.run_main({"claude": lambda *a: GOOD, "codex": lambda *a: GOOD})
        self.assertEqual(code, 1)
        self.assertIn("::error::kid v1.0.0 -> v1.1.0: could not fetch", out)
        self.assertEqual(len(self.reviews), 2)  # both reviews still posted
        self.assertFalse({"claude-ok", "codex-ok", "review-ok"} & self.labels)  # an incomplete review earns no -ok

    def test_rerun_after_unfetched_child_needs_every_agent_again(self) -> None:
        self.moves = [("kid", "o/kid", "v1.0.0", "v1.1.0")]
        self.child_warnings = ["kid v1.0.0 -> v1.1.0: could not fetch (gone)"]
        self.run_main({"claude": lambda *a: GOOD, "codex": lambda *a: GOOD})
        self.child_warnings = []  # the child fetches now, but only Codex is re-run
        self.labels.add("review-codex")
        self.run_main({"codex": lambda *a: GOOD}, "--label", "review-codex")
        self.assertIn("codex-ok", self.labels)
        self.assertNotIn("claude-ok", self.labels)
        self.assertNotIn("review-ok", self.labels)
        self.run_main({"claude": lambda *a: GOOD}, "--label", "review-claude")
        self.assertIn("review-ok", self.labels)

    def test_unfetched_child_keeps_changes(self) -> None:
        self.child_warnings = ["kid: could not fetch"]
        self.moves = [("kid", "o/kid", "v1.0.0", "v1.1.0")]
        self.run_main({"claude": lambda *a: BAD, "codex": lambda *a: GOOD})
        self.assertIn("claude-changes", self.labels)
        self.assertIn("review-changes", self.labels)

    def test_unfetched_child_on_release_pins_is_a_warning(self) -> None:
        self.labels = {"release-pins"}
        self.moves = [("kid", "o/kid", "v1.0.0", "v1.1.0")]
        self.child_warnings = ["kid: could not fetch"]
        code, out = self.run_main({"claude": lambda *a: GOOD, "codex": lambda *a: GOOD})
        self.assertEqual(code, 0)
        self.assertIn("::warning::kid: could not fetch", out)
        self.assertNotIn("review-ok", self.labels)

    def test_unknown_pin_moves_block_review_ok(self) -> None:
        self.moves = RuntimeError("components.toml at HEAD does not parse")
        code, out = self.run_main({"claude": lambda *a: GOOD, "codex": lambda *a: GOOD})
        self.assertEqual(code, 1)
        self.assertIn("::error::could not tell which child pins this PR moves", out)
        self.assertNotIn("review-ok", self.labels)

    def test_child_findings_go_in_the_body(self) -> None:
        child = {"path": ".ef-review-x1y2/children/wordle/app.py", "line": 9, "severity": "P0", "body": "drops scores"}
        result = {**BAD, "findings": [*BAD["findings"], child]}
        code, _ = self.run_main({"claude": lambda *a: result, "codex": lambda *a: GOOD})
        self.assertEqual(code, 0)
        claude = next(r for r in self.reviews if r["body"].startswith("## Claude"))
        self.assertEqual([c["path"] for c in claude["comments"]], ["a.py"])
        self.assertIn("`wordle/app.py:9`: drops scores", claude["body"])
        self.assertIn("review-changes", self.labels)


def sh(*args: str, cwd: Path) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout


class Children(unittest.TestCase):
    """pin_moves and fetch_children against local git repos (CHILD_URL points at them)."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        # A child repo with tags v1.0.0 and v1.1.0.
        child = self.root / "o" / "kid"
        child.mkdir(parents=True)
        sh("init", "-q", "-b", "main", cwd=child)
        (child / "app.py").write_text("x = 1\n")
        sh("add", ".", cwd=child); sh("commit", "-qm", "one", cwd=child); sh("tag", "v1.0.0", cwd=child)
        (child / "app.py").write_text("x = 2\n")
        sh("commit", "-qam", "bump x", cwd=child); sh("tag", "v1.1.0", cwd=child)
        # The site repo: main pins kid v1.0.0, the PR moves it to v1.1.0.
        origin = self.root / "site-origin"
        origin.mkdir()
        sh("init", "-q", "--bare", "-b", "main", cwd=origin)
        self.site = self.root / "site"
        sh("clone", "-q", str(origin), str(self.site), cwd=self.root)
        pins = '[kid]\nrepo = "o/kid"\ntag = "{}"\nservice = "kid"\n\n[same]\nrepo = "o/same"\ntag = "v2.0.0"\nservice = "s"\n'
        (self.site / "components.toml").write_text(pins.format("v1.0.0"))
        sh("add", ".", cwd=self.site); sh("commit", "-qm", "pins", cwd=self.site); sh("push", "-q", "origin", "HEAD:main", cwd=self.site)
        sh("fetch", "-q", "origin", cwd=self.site)
        (self.site / "components.toml").write_text(pins.format("v1.1.0"))
        sh("commit", "-qam", "Release pins: kid v1.1.0", cwd=self.site)
        p = mock.patch.object(review, "CHILD_URL", str(self.root) + "/{repo}")
        p.start()
        self.addCleanup(p.stop)

    def test_moves_survive_the_merge(self) -> None:
        """make prod-release merges on green CI, so a queued review can start once main already has the PR."""
        main_before = sh("rev-parse", "origin/main", cwd=self.site).strip()
        sh("checkout", "-q", "-b", "merged", "origin/main", cwd=self.site)
        sh("merge", "-q", "--no-ff", "-m", "Merge pull request #1", "-", cwd=self.site)
        sh("push", "-q", "origin", "HEAD:main", cwd=self.site)
        sh("checkout", "-q", "-", cwd=self.site)  # back on the PR head
        sh("fetch", "-q", "origin", cwd=self.site)
        self.assertEqual(review.diff_base(self.site, "main"), main_before)
        self.assertEqual(review.pin_moves(self.site, review.diff_base(self.site, "main")),
                         [("kid", "o/kid", "v1.0.0", "v1.1.0")])
        self.assertIn(f"git diff {main_before}...HEAD", review.build_prompt("o/site", 1, "t", "main", "", "", main_before))

    def test_pin_moves(self) -> None:
        self.assertEqual(review.pin_moves(self.site, review.diff_base(self.site, "main")), [("kid", "o/kid", "v1.0.0", "v1.1.0")])

    def test_pin_moves_raises_when_it_cannot_tell(self) -> None:
        with self.assertRaises(RuntimeError):
            review.pin_moves(self.site, None)  # no base found
        (self.site / "components.toml").write_text("[kid\n")
        sh("commit", "-qam", "broken", cwd=self.site)
        with self.assertRaises(RuntimeError):
            review.pin_moves(self.site, review.diff_base(self.site, "main"))

    def test_repo_swap_is_reviewed_as_new_source(self) -> None:
        pins = '[kid]\nrepo = "o/other"\ntag = "{}"\nservice = "kid"\n\n[same]\nrepo = "o/same"\ntag = "v2.0.0"\nservice = "s"\n'
        for tag in ("v1.0.0", "v3.0.0"):  # same tag as main, then a new one: never diffed against the old repo's tag
            (self.site / "components.toml").write_text(pins.format(tag))
            sh("commit", "-qam", f"swap repo {tag}", cwd=self.site)
            self.assertEqual(review.pin_moves(self.site, review.diff_base(self.site, "main")),
                             [("kid", "o/other", None, tag)])

    def test_child_diff_with_invalid_utf8(self) -> None:
        child = self.root / "o" / "kid"
        (child / "latin1.txt").write_bytes(b"caf\xe9\n")
        sh("add", ".", cwd=child); sh("commit", "-qm", "latin-1 file", cwd=child); sh("tag", "v1.3.0", cwd=child)
        scratch = review.make_scratch(self.site)
        _, warnings = review.fetch_children(scratch, [("kid", "o/kid", "v1.1.0", "v1.3.0")])
        self.assertEqual(warnings, [])
        self.assertIn("+caf\ufffd", (scratch / "children/kid.diff").read_text(encoding="utf-8"))

    def test_fetch_children(self) -> None:
        mine = self.site / ".ef-review"  # someone else's files in the checkout: never touched
        mine.mkdir()
        (mine / "notes.txt").write_text("keep")
        scratch = review.make_scratch(self.site)
        self.assertTrue(scratch.name.startswith(".ef-review-"))
        section, warnings = review.fetch_children(scratch, review.pin_moves(self.site, review.diff_base(self.site, "main")))
        self.assertEqual(warnings, [])
        diff = (scratch / "children/kid.diff").read_text()
        self.assertIn("bump x", diff)
        self.assertIn("+x = 2", diff)
        self.assertEqual((scratch / "children/kid/app.py").read_text(), "x = 2\n")
        self.assertFalse((scratch / "children/kid/.git").exists())
        self.assertIn(f"{scratch.name}/children/kid.diff", section)
        self.assertNotIn(scratch.name, sh("status", "--porcelain", cwd=self.site))  # excluded, never in git diff
        review.rmtree(scratch)
        self.assertEqual((mine / "notes.txt").read_text(), "keep")
        prompt = review.build_prompt("o/site", 1, "t", "main", "", section)
        self.assertIn("moves child repo pins", prompt)

    def test_big_diff_is_never_cut(self) -> None:
        child = self.root / "o" / "kid"
        (child / "big.txt").write_text("".join(f"line {n}\n" for n in range(60000)))
        sh("add", ".", cwd=child); sh("commit", "-qm", "big", cwd=child); sh("tag", "v1.1.5", cwd=child)
        (child / "big.txt").unlink()  # a deletion far past the first 400 KB
        sh("commit", "-qam", "drop big", cwd=child); sh("tag", "v1.2.0", cwd=child)
        scratch = review.make_scratch(self.site)
        _, warnings = review.fetch_children(scratch, [("kid", "o/kid", "v1.1.5", "v1.2.0")])
        diff = (scratch / "children/kid.diff").read_text()
        self.assertEqual(warnings, [])
        self.assertGreater(len(diff), 400_000)
        self.assertIn("-line 59999", diff)

    def test_unfetchable_child_is_a_warning(self) -> None:
        section, warnings = review.fetch_children(review.make_scratch(self.site), [("kid", "o/missing", "v1.0.0", "v1.1.0")])
        self.assertEqual(len(warnings), 1)
        self.assertIn("was not reviewed", section)

    def test_no_moves_no_section(self) -> None:
        self.assertEqual(review.fetch_children(self.site, []), ("", []))
        self.assertNotIn("child repo", review.build_prompt("o/site", 1, "t", "main", ""))


if __name__ == "__main__":
    unittest.main()
