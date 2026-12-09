"""Shared test helpers for tests/agent: an isolated git environment and the scripts/agent import path."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
AGENT = ROOT / "scripts" / "agent"
sys.path.insert(0, str(AGENT))


class GitTestCase(unittest.TestCase):
    """A temp dir and an environment where git ignores the user's config and commits as `t`."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        (self.tmp / "gitconfig").write_text("[init]\n\tdefaultBranch = main\n[commit]\n\tgpgsign = false\n"
                                            "[tag]\n\tgpgsign = false\n")
        env = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": str(self.tmp / "gitconfig"),
               "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
        self._env = mock.patch.dict(os.environ, env)
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def sh(self, *args: str, cwd: Path | None = None) -> str:
        return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()

    def git(self, where: Path, *args: str) -> str:
        return self.sh("git", "-C", str(where), *args)
