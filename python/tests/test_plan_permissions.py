"""Tests for Plan Mode whitelist enforcement in check_permission()."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mini_claude import tools


class TestPlanModePermissions(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.plan_path = str(Path(self._tmp.name) / "plan-abc123.md")
        self.other_path = str(Path(self._tmp.name) / "app.py")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_allowed_readonly_and_control_tools(self) -> None:
        for name in (
            "read_file",
            "list_files",
            "grep_search",
            "web_fetch",
            "enter_plan_mode",
            "exit_plan_mode",
            "tool_search",
        ):
            with self.subTest(tool=name):
                res = tools.check_permission(name, {}, mode="plan", plan_file_path=self.plan_path)
                self.assertEqual(res["action"], "allow")

    def test_plan_file_edit_allowed_with_path_normalization(self) -> None:
        # Exact path
        self.assertEqual(
            tools.check_permission("write_file", {"file_path": self.plan_path}, mode="plan", plan_file_path=self.plan_path)["action"],
            "allow",
        )
        # Forward slashes / alternate casing (Windows)
        variant = self.plan_path.replace("\\", "/")
        if os.name == "nt":
            variant = variant[0].lower() + variant[1:]
        self.assertEqual(
            tools.check_permission("edit_file", {"file_path": variant}, mode="plan", plan_file_path=self.plan_path)["action"],
            "allow",
        )
        # Relative path resolving to the same plan file
        rel_plan = os.path.relpath(self.plan_path, os.getcwd())
        self.assertEqual(
            tools.check_permission("write_file", {"file_path": rel_plan}, mode="plan", plan_file_path=self.plan_path)["action"],
            "allow",
        )

    def test_non_plan_file_edits_denied(self) -> None:
        for name in ("write_file", "edit_file"):
            with self.subTest(tool=name, case="other_file"):
                res = tools.check_permission(name, {"file_path": self.other_path}, mode="plan", plan_file_path=self.plan_path)
                self.assertEqual(res["action"], "deny")
            with self.subTest(tool=name, case="missing_path"):
                res = tools.check_permission(name, {}, mode="plan", plan_file_path=self.plan_path)
                self.assertEqual(res["action"], "deny")
            with self.subTest(tool=name, case="no_plan_file_configured"):
                res = tools.check_permission(name, {"file_path": self.plan_path}, mode="plan", plan_file_path=None)
                self.assertEqual(res["action"], "deny")

    def test_agent_only_allows_explore_and_plan(self) -> None:
        self.assertEqual(
            tools.check_permission("agent", {"type": "explore"}, mode="plan", plan_file_path=self.plan_path)["action"],
            "allow",
        )
        self.assertEqual(
            tools.check_permission("agent", {"type": "plan"}, mode="plan", plan_file_path=self.plan_path)["action"],
            "allow",
        )
        self.assertEqual(
            tools.check_permission("agent", {"type": "general"}, mode="plan", plan_file_path=self.plan_path)["action"],
            "deny",
        )
        self.assertEqual(
            tools.check_permission("agent", {}, mode="plan", plan_file_path=self.plan_path)["action"],
            "deny",
        )

    def test_dangerous_mcp_skill_and_unknown_tools_denied(self) -> None:
        for name in ("run_shell", "skill", "schedule_wakeup", "mcp__db__execute", "future_mutating_tool"):
            with self.subTest(tool=name):
                res = tools.check_permission(name, {}, mode="plan", plan_file_path=self.plan_path)
                self.assertEqual(res["action"], "deny")

    def test_deny_rule_still_beats_plan_whitelist(self) -> None:
        with patch.object(tools, "_check_permission_rules", return_value="deny"):
            res = tools.check_permission("read_file", {"file_path": self.other_path}, mode="plan", plan_file_path=self.plan_path)
            self.assertEqual(res["action"], "deny")
            self.assertIn("Denied by permission rule", res["message"])

    def test_allow_rule_cannot_bypass_plan_mode(self) -> None:
        with patch.object(tools, "_check_permission_rules", return_value="allow"):
            res = tools.check_permission("mcp__db__execute", {}, mode="plan", plan_file_path=self.plan_path)
            self.assertEqual(res["action"], "deny")


if __name__ == "__main__":
    unittest.main()
