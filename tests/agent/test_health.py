"""scripts/vps/health.py: thresholds, problems, the delete guards and the tick's issue bookkeeping (no Docker, no gh)."""

from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import time
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("health", ROOT / "scripts/vps/health.py")
health = importlib.util.module_from_spec(_spec)
sys.modules["health"] = health  # dataclasses look the module up while the file runs
_spec.loader.exec_module(health)

TH = {k: v for k, v in health.DEFAULTS.items()}


def metrics(**kw) -> "health.Metrics":
    base = dict(disk_pct=50.0, disk_free_gb=10.0, mem_available_mb=2000, swap_used_mb=0, load15_per_cpu=0.1,
                build_cache_gb=1.0)
    return health.Metrics(**{**base, **kw})


class Problems(unittest.TestCase):
    def test_healthy(self) -> None:
        self.assertEqual(health.problems(metrics(), TH), [])

    def test_each_threshold(self) -> None:
        keys = [p.key for p in health.problems(
            metrics(disk_pct=91, mem_available_mb=100, swap_used_mb=4000, load15_per_cpu=3), TH)]
        self.assertEqual(keys, ["disk", "disk-critical", "memory", "swap", "load"])

    def test_env_overrides(self) -> None:
        with mock.patch.dict(os.environ, {"DISK_CLEAN_PCT": "85"}):
            self.assertEqual(health.thresholds()["DISK_CLEAN_PCT"], 85.0)
        with mock.patch.dict(os.environ, {"DISK_CLEAN_PCT": "lots"}), self.assertRaises(health.HealthError):
            health.thresholds()

    def test_parse_size(self) -> None:
        self.assertEqual(health.parse_size("4.6GB"), 4.6e9)
        self.assertEqual(health.parse_size("0B"), 0)


class Deletes(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()
        self.addCleanup(self._tmp.cleanup)
        self._state = mock.patch.object(health, "STATE_DIR", self.tmp / "state")
        self._state.start()
        self.addCleanup(self._state.stop)

    def test_refuses_outside_root_and_symlinks(self) -> None:
        root, other = self.tmp / "root", self.tmp / "other"
        root.mkdir(), other.mkdir()
        (other / "keep").write_text("x")
        (root / "link").symlink_to(other)
        (root / "gone").write_text("abc")
        freed = health.delete_under(root, [root / "link", other / "keep", root, root / "gone"], dry_run=False)
        self.assertEqual(freed, 3)
        self.assertTrue((other / "keep").exists())
        self.assertTrue(root.exists())
        self.assertFalse((root / "gone").exists())

    def test_dry_run_deletes_nothing(self) -> None:
        root = self.tmp / "root"
        root.mkdir()
        (root / "f").write_text("abcd")
        self.assertEqual(health.delete_under(root, [root / "f"], dry_run=True), 4)
        self.assertTrue((root / "f").exists())

    def test_playwright_keeps_newest_build(self) -> None:
        for name in ("chromium-1100", "chromium-1200", "firefox-10", "ffmpeg"):
            (self.tmp / name).mkdir()
        old = health.playwright_old_builds(self.tmp)
        self.assertEqual([p.name for p in old], ["chromium-1100"])

    def test_tmp_skips_claude_and_recent(self) -> None:
        stale = time.time() - 5 * health.DAY
        for name in ("claude-abc", "old", "new"):
            (self.tmp / name).mkdir()
        for name in ("claude-abc", "old"):
            os.utime(self.tmp / name, (stale, stale))
        self.assertEqual([p.name for p in health.tmp_targets(self.tmp)], ["old"])

    def test_no_rule_touches_backups(self) -> None:
        names = " ".join(r.name for r in health.all_rules())
        self.assertNotIn("backup", names)
        self.assertNotIn("volume", names)


class Tick(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.calls: list[tuple] = []
        self.diagnosis: Path | None = None
        patches = [
            mock.patch.object(health, "STATE_DIR", Path(self._tmp.name)),
            mock.patch.object(health, "clean", lambda: []),
            mock.patch.object(health, "claude_sessions", lambda: []),
            mock.patch.object(health, "biggest", lambda: "du listing"),
            mock.patch.object(health, "diagnose", lambda *a, **k: self.diagnosis),
            mock.patch.object(health, "gh", self.fake_gh),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def fake_gh(self, *args: str) -> str:
        self.calls.append(args)
        return "https://github.com/o/r/issues/7" if args[:2] == ("issue", "create") else ""

    def run_tick(self, m) -> dict:
        with mock.patch.object(health, "measure", lambda: m):
            self.assertEqual(health.tick(), 0)
        return health.load_state()

    def test_open_then_quiet_then_close(self) -> None:
        state = self.run_tick(metrics(mem_available_mb=100))
        self.assertEqual(state["open"]["memory"]["issue"], 7)
        self.assertEqual(sum(c[:2] == ("issue", "create") for c in self.calls), 1)
        self.calls.clear()
        self.run_tick(metrics(mem_available_mb=100))  # still open, under RENOTIFY: no new issue, no comment
        self.assertEqual(self.calls, [])
        state = self.run_tick(metrics())
        self.assertEqual(state["open"], {})
        self.assertEqual(self.calls[-1][:3], ("issue", "close", "7"))

    def body_of_new_issue(self) -> str:
        create = next(c for c in self.calls if c[:2] == ("issue", "create"))
        return create[create.index("--body") + 1]

    def test_issue_opens_first_then_the_diagnosis_note(self) -> None:
        self.diagnosis = Path(self._tmp.name) / "diagnoses" / "20261216T000000Z.md"
        seen = []

        def diagnose(*a, **k):  # by now the issue is open and saved
            seen.append((any(c[:2] == ("issue", "create") for c in self.calls), health.load_state().get("open", {})))
            return self.diagnosis
        with mock.patch.object(health, "diagnose", diagnose):
            self.run_tick(metrics(disk_pct=85))
        self.assertEqual(seen, [(True, {"disk": mock.ANY})])
        self.assertIn("du listing", self.body_of_new_issue())
        comment = next(c for c in self.calls if c[:3] == ("issue", "comment", "7"))
        note = comment[comment.index("--body") + 1]
        self.assertIn("Codex looked into it", note)
        self.assertIn("20261216T000000Z.md", note)
        self.assertIn("health.py report", note)

    def test_listing_when_codex_cannot_run(self) -> None:
        self.run_tick(metrics(disk_pct=85))
        self.assertIn("du listing", self.body_of_new_issue())
        self.assertFalse(any(c[:2] == ("issue", "comment") for c in self.calls))

    def test_failed_diagnosis_still_opens_the_issue(self) -> None:
        def full_disk(*a, **k):
            raise OSError(28, "No space left on device")
        with mock.patch.object(health, "diagnose", full_disk):
            state = self.run_tick(metrics(disk_pct=95))
        self.assertIn("disk", state["open"])
        self.assertIn("du listing", self.body_of_new_issue())

    def test_tick_waits_for_a_diagnosis(self) -> None:
        held = health.locked()
        self.assertIsNotNone(held)
        try:
            self.assertIsNone(health.locked())
            self.assertEqual(health.tick(), 0)  # skipped: nothing measured, nothing filed
            self.assertEqual(self.calls, [])
        finally:
            held.close()

    def test_load_needs_confirming(self) -> None:
        state = self.run_tick(metrics(load15_per_cpu=5))
        self.assertNotIn("load", state["open"])
        self.assertIn("load_since", state)
        state["load_since"] = (health.now() - timedelta(minutes=20)).isoformat()
        health.save_state(state)
        state = self.run_tick(metrics(load15_per_cpu=5))
        self.assertIn("load", state["open"])


class Diagnose(unittest.TestCase):
    """health.diagnose with a fake codex: full access, a private report, 6 h spacing and failures."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state_dir = Path(tmp.name)
        self.argv: list[str] = []
        self.reply, self.rc = "Biggest: /var/lib/docker 9 GB", 0
        for p in (mock.patch.object(health, "STATE_DIR", self.state_dir),
                  mock.patch.object(health, "DIAGNOSES", self.state_dir / "diagnoses"),
                  mock.patch.object(health.shutil, "which", lambda name: f"/usr/bin/{name}"),
                  mock.patch.object(health.subprocess, "run", self.fake_run)):
            p.start()
            self.addCleanup(p.stop)

    def fake_run(self, argv, **kw):
        self.argv = argv
        self.assertIn("disk: disk 85", kw["input"])  # the problem is in the prompt
        Path(argv[argv.index("--output-last-message") + 1]).write_text(self.reply)
        return mock.Mock(returncode=self.rc, stdout="", stderr="boom")

    def run_diagnose(self, state: dict, force: bool = False):
        found = [health.Problem("disk", "disk 85% used (cleanup at 80%)", True)]
        return health.diagnose(found, metrics(disk_pct=85), [], state, force)

    def test_spacing_is_saved_before_codex_starts(self) -> None:
        def killed(argv, **kw):  # systemd stops the tick while Codex runs
            raise KeyboardInterrupt
        with mock.patch.object(health.subprocess, "run", killed), self.assertRaises(KeyboardInterrupt):
            self.run_diagnose({})
        self.argv = []
        self.assertIsNone(self.run_diagnose(health.load_state()))  # the next tick still waits 6 h
        self.assertEqual(self.argv, [])

    def test_killed_run_keeps_the_last_good_report(self) -> None:
        good = self.run_diagnose({})
        def killed(argv, **kw):  # Codex has written half a reply when systemd stops the tick
            Path(argv[argv.index("--output-last-message") + 1]).write_text("half")
            raise KeyboardInterrupt
        with mock.patch.object(health.subprocess, "run", killed), self.assertRaises(KeyboardInterrupt):
            self.run_diagnose({}, force=True)
        self.assertEqual(sorted((self.state_dir / "diagnoses").glob("*.md")), [good])  # what `report` reads
        self.assertEqual(good.read_text(), self.reply)
        self.assertIsNotNone(self.run_diagnose({}, force=True))  # the next run clears the leftover
        self.assertEqual(list((self.state_dir / "diagnoses").glob("*.partial")), [])

    def test_failed_reply_leaves_no_report(self) -> None:
        self.rc = 1
        self.assertIsNone(self.run_diagnose({}))
        self.assertEqual(list((self.state_dir / "diagnoses").iterdir()), [])

    def test_prompt_never_asks_for_command_lines(self) -> None:
        prompt = health.PROMPT.read_text().format(problems="", metrics="", cleaned="")
        self.assertIn("ps -eo pid,user,rss,comm", prompt)
        self.assertIn("docker ps -a --format '{{.Names}}", prompt)
        self.assertNotIn("`ps aux --sort", prompt)
        self.assertIn("`docker system df` (not `-v`)", prompt)
        self.assertNotIn("`docker system df -v`,", prompt.split("Never list")[0])  # only named as forbidden

    def test_full_access_private_report_and_spacing(self) -> None:
        state: dict = {}
        saved = self.run_diagnose(state)
        self.assertEqual(saved.read_text(), self.reply)
        self.assertEqual(saved.parent, self.state_dir / "diagnoses")
        if os.name == "posix":
            self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
            self.assertEqual(saved.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.argv[2:6], ["codex", "exec", "--sandbox", "danger-full-access"])
        self.assertIn("--ephemeral", self.argv)
        self.argv = []
        self.assertIsNone(self.run_diagnose(state))  # under 6 h since the last one
        self.assertEqual(self.argv, [])
        self.assertIsNotNone(self.run_diagnose(state, force=True))

    def test_failure_and_no_codex(self) -> None:
        self.rc = 1
        with mock.patch.object(health.subprocess, "run", lambda argv, **kw: mock.Mock(
                returncode=1, stdout="ps: --token=s3cret-value", stderr="Authorization: Bearer s3cret-value")):
            self.assertIsNone(self.run_diagnose({}))
        log = (self.state_dir / "health.log").read_text()
        self.assertIn("codex exit 1", log)
        self.assertNotIn("s3cret", log)  # Codex's output never reaches the (non-private) log
        self.assertIsNone(self.run_diagnose({}, force=True))
        self.assertEqual(list((self.state_dir / "diagnoses").glob("*.md")), [])  # no empty report left behind
        with mock.patch.object(health.shutil, "which", lambda name: None):
            self.assertIsNone(self.run_diagnose({}))

    def test_keeps_the_newest_reports(self) -> None:
        d = self.state_dir / "diagnoses"
        d.mkdir()
        for n in range(health.KEEP_DIAGNOSES + 5):
            (d / f"2020{n:04d}.md").write_text("old")
        saved = self.run_diagnose({})
        kept = sorted(d.glob("*.md"))
        self.assertEqual(len(kept), health.KEEP_DIAGNOSES)
        self.assertEqual(kept[-1], saved)

    def test_prompt_formats(self) -> None:
        text = health.PROMPT.read_text().format(problems="- p", metrics="{}", cleaned="- none")
        self.assertIn("Never touch", text)


if __name__ == "__main__":
    unittest.main()
