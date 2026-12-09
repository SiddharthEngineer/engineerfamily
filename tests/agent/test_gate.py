"""scripts/agent/gate.py: the risk gate against agents/gate.toml (ported from agent-runner's tests/test_runner.py)."""

from __future__ import annotations

import json
import subprocess
import sys

from helpers import AGENT, ROOT, GitTestCase

import gate  # noqa: E402


class GateDiff(GitTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.git(self.repo, "init", "-q", "-b", "main")
        (self.repo / "tests").mkdir()
        (self.repo / "tests" / "test_x.py").write_text("def test_a():\n    assert 1\n")
        (self.repo / "plan.md").write_text("# Plan\n**Risk:** low (docs)\n")
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-qm", "base")
        self.git(self.repo, "branch", "base")

    def commit(self, path: str, content: str) -> None:
        (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
        (self.repo / path).write_text(content)
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-qm", f"change {path}")

    def gate(self, *extra: str) -> tuple[int, dict]:
        out = subprocess.run([sys.executable, str(AGENT / "gate.py"), "plan.md", "--base", "base", *extra],
                             cwd=self.repo, capture_output=True, text=True)
        return out.returncode, json.loads(out.stdout)

    def test_low_for_docs(self):
        self.commit("docs/notes.md", "hello\n")
        self.assertEqual(self.gate(), (0, {"tier": "low", "reasons": [], "code_lines": 0}))

    def test_high_risk_path_needs_review(self):
        self.commit("docker-compose.prod.yml", "services: {}\n")
        code, verdict = self.gate()
        self.assertEqual((code, verdict["tier"]), (1, "review"))
        self.assertIn("touches high-risk path docker-compose.prod.yml", verdict["reasons"])

    def test_agent_scripts_and_gate_rules_are_high_risk(self):
        self.commit("scripts/agent/gate.py", "x = 1\n")
        self.commit("agents/gate.toml", "x = 1\n")
        reasons = self.gate()[1]["reasons"]
        self.assertIn("touches high-risk path scripts/agent/gate.py", reasons)
        self.assertIn("touches high-risk path agents/gate.toml", reasons)

    def test_weakened_test_needs_review(self):
        self.commit("tests/test_x.py", "def test_a():\n    pass\n")
        self.assertIn("test diff removes an assert", self.gate()[1]["reasons"])

    def test_skip_marker_needs_review(self):
        self.commit("tests/test_x.py", "import pytest\n@pytest.mark.skip\ndef test_a():\n    assert 1\n")
        self.assertIn("test diff adds a skip/xfail marker", self.gate()[1]["reasons"])

    def test_over_budget_needs_review(self):
        self.commit("services/app/big.py", "x = 1\n" * 300)
        code, verdict = self.gate()
        self.assertEqual(code, 1)
        self.assertIn("300 changed code lines > budget 250", verdict["reasons"])

    def test_respects_declared_review(self):
        (self.repo / "plan.md").write_text("# Plan\n**Risk:** review (schema)\n")
        self.commit("docs/notes.md", "hello\n")
        self.assertEqual(self.gate()[1]["reasons"], ["plan declares risk review"])

    def test_missing_plan_is_usage_error(self):
        out = subprocess.run([sys.executable, str(AGENT / "gate.py"), "nope.md"], cwd=self.repo,
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 2)

    def test_config_flag_is_gone(self):
        out = subprocess.run([sys.executable, str(AGENT / "gate.py"), "plan.md", "--config", "x"], cwd=self.repo,
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 2)
        self.assertIn("unrecognized arguments", out.stderr)


class GatePlan(GitTestCase):
    def plan_gate(self, files: str) -> tuple[int, dict]:
        plan = self.tmp / "p.md"
        plan.write_text(f"# Plan\n**Risk:** low (small)\n\n### Task 1: x\n**Files:** {files}\n")
        out = subprocess.run([sys.executable, str(AGENT / "gate.py"), str(plan), "--plan"], capture_output=True,
                             text=True)
        return out.returncode, json.loads(out.stdout)

    def test_low_plan_listing_high_risk_file_needs_review(self):
        code, verdict = self.plan_gate("services/nginx/nginx.prod.conf (modify), tests/x.sh (modify)")
        self.assertEqual((code, verdict["tier"]), (1, "review"))
        self.assertEqual(verdict["reasons"], ["touches high-risk path services/nginx/nginx.prod.conf"])

    def test_low_plan_listing_tests_and_docs_stays_low(self):
        code, verdict = self.plan_gate("tests/test_x.py (new), docs/notes.md (modify), `README.md` (modify)")
        self.assertEqual((code, verdict), (0, {"tier": "low", "reasons": [], "split": []}))

    def test_over_size_budget_says_split_without_changing_tier(self):
        code, verdict = self.plan_gate(", ".join(f"tests/test_{i}.py (new)" for i in range(13)))
        self.assertEqual((code, verdict["tier"]), (0, "low"))
        self.assertEqual(verdict["split"], ["13 planned files > budget 12"])

    def test_planned_files_strips_suffixes_across_tasks(self):
        plan = self.tmp / "p.md"
        plan.write_text(
            "**Files:** a.py (new), b/c.py (modify)\n**What:** x, y\n\n**Files:** a.py (modify), `d.md` (modify); e.py,\n"
            "f.py (new, user data)\n**Status:** x\n**Files:**\n- g.py (new)\n- `h.py` (modify)\n\nother, text\n"
        )
        self.assertEqual(gate.planned_files(plan), ["a.py", "b/c.py", "d.md", "e.py", "f.py", "g.py", "h.py"])


class GateRules(GitTestCase):
    def test_gate_toml_has_runner_rules_and_budgets(self):
        rules = gate.load_rules(ROOT / "agents" / "gate.toml")
        self.assertEqual((rules.code_line_budget, rules.tests_dir, rules.base), (250, "tests/", "origin/main"))
        self.assertEqual((rules.file_budget, rules.task_budget, rules.byte_budget), (12, 4, 10_000))
        self.assertIn("Makefile", rules.high_risk)
        self.assertEqual(len(rules.weakening), 4)

    def test_bad_toml_is_a_config_error(self):
        bad = self.tmp / "gate.toml"
        bad.write_text("high_risk = 1\n")
        with self.assertRaises(gate.ConfigError):
            gate.load_rules(bad)
