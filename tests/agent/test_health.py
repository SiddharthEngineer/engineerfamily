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
        patches = [
            mock.patch.object(health, "STATE_DIR", Path(self._tmp.name)),
            mock.patch.object(health, "clean", lambda: []),
            mock.patch.object(health, "claude_sessions", lambda: []),
            mock.patch.object(health, "biggest", lambda: ""),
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

    def test_load_needs_confirming(self) -> None:
        state = self.run_tick(metrics(load15_per_cpu=5))
        self.assertNotIn("load", state["open"])
        self.assertIn("load_since", state)
        state["load_since"] = (health.now() - timedelta(minutes=20)).isoformat()
        health.save_state(state)
        state = self.run_tick(metrics(load15_per_cpu=5))
        self.assertIn("load", state["open"])


if __name__ == "__main__":
    unittest.main()
