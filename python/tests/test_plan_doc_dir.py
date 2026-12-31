"""Tests for doc/plan/ directory mode, exit_plan_mode display selection, and UI escaping."""

from __future__ import annotations

import os
import sys
import tempfile
import types
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if "anthropic" not in sys.modules:
    sys.modules["anthropic"] = types.SimpleNamespace(AsyncAnthropic=object)
if "openai" not in sys.modules:
    sys.modules["openai"] = types.SimpleNamespace(AsyncOpenAI=object)

from rich.console import Console

from mini_claude import tools, ui
from mini_claude.agent import Agent


class TestPlanDocDirPermissions(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.plan_dir = self.root / "doc" / "plan"
        self.plan_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_allows_multiple_md_files_inside_doc_plan(self) -> None:
        for rel in ("architecture.md", "api-design.md", "sub/migration.md"):
            with self.subTest(file=rel):
                p = str(self.plan_dir / rel)
                res = tools.check_permission("write_file", {"file_path": p}, mode="plan", plan_file_path=str(self.plan_dir))
                self.assertEqual(res["action"], "allow")

    def test_blocks_path_traversal_and_non_md_and_outside_files(self) -> None:
        cases = [
            str(self.plan_dir / ".." / "secret.md"),
            str(self.plan_dir / "script.py"),
            str(self.root / "README.md"),
            str(self.root / "doc" / "other.md"),
        ]
        for p in cases:
            with self.subTest(file=p):
                res = tools.check_permission("write_file", {"file_path": p}, mode="plan", plan_file_path=str(self.plan_dir))
                self.assertEqual(res["action"], "deny")

    def test_allows_windows_style_slashes_and_case_variant(self) -> None:
        p = str(self.plan_dir / "design.md").replace("\\", "/")
        if os.name == "nt":
            p = p[0].lower() + p[1:]
        res = tools.check_permission("edit_file", {"file_path": p}, mode="plan", plan_file_path=str(self.plan_dir))
        self.assertEqual(res["action"], "allow")


class TestExitPlanModeDisplay(unittest.IsolatedAsyncioTestCase):
    def _make_plan_agent(self, plan_dir: Path) -> Agent:
        agent = object.__new__(Agent)
        agent.permission_mode = "plan"
        agent._pre_plan_mode = "default"
        agent._plan_file_path = str(plan_dir)
        agent._written_plan_files = []
        agent._base_system_prompt = "BASE"
        agent._system_prompt = "BASE + PLAN"
        agent.use_openai = False
        agent._openai_messages = []
        agent._plan_approval_fn = None
        return agent

    async def test_agent_selected_plan_files_and_inline_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plan_dir = Path(tmp) / "doc" / "plan"
            plan_dir.mkdir(parents=True)
            f1 = plan_dir / "arch.md"
            f2 = plan_dir / "extra.md"
            outside = Path(tmp) / "outside.md"
            f1.write_text("# Arch Plan", encoding="utf-8")
            f2.write_text("# Extra Notes", encoding="utf-8")
            outside.write_text("# Should Not Leak", encoding="utf-8")

            agent = self._make_plan_agent(plan_dir)
            agent._written_plan_files = [str(f1.resolve()), str(f2.resolve())]
            captured = []

            async def approve(content: str) -> dict:
                captured.append(content)
                return {"choice": "execute"}

            agent._plan_approval_fn = approve
            await agent._execute_plan_mode_tool(
                "exit_plan_mode",
                {"plan_text": "Summary [TODO]", "plan_files": [str(f1), str(outside)]},
            )

            self.assertEqual(len(captured), 1)
            shown = captured[0]
            self.assertIn("Summary [TODO]", shown)
            self.assertIn("# Arch Plan", shown)
            self.assertNotIn("# Extra Notes", shown)
            self.assertNotIn("# Should Not Leak", shown)
            self.assertEqual(agent.permission_mode, "acceptEdits")
            self.assertEqual(agent._written_plan_files, [])

    async def test_fallback_shows_written_files_when_no_args(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plan_dir = Path(tmp) / "doc" / "plan"
            plan_dir.mkdir(parents=True)
            f1 = plan_dir / "one.md"
            f2 = plan_dir / "two.md"
            f1.write_text("Plan One", encoding="utf-8")
            f2.write_text("Plan Two", encoding="utf-8")

            agent = self._make_plan_agent(plan_dir)
            agent._written_plan_files = [str(f1.resolve()), str(f2.resolve())]
            captured = []

            async def approve(content: str) -> dict:
                captured.append(content)
                return {"choice": "manual-execute"}

            agent._plan_approval_fn = approve
            await agent._execute_plan_mode_tool("exit_plan_mode", {})

            self.assertIn("Plan One", captured[0])
            self.assertIn("Plan Two", captured[0])
            self.assertEqual(agent.permission_mode, "default")

    def test_print_plan_for_approval_allows_200_lines_and_escapes_brackets(self) -> None:
        buf = StringIO()
        test_console = Console(file=buf, highlight=False, force_terminal=False)
        content = "\n".join([f"line {i} [TODO]" for i in range(1, 206)])
        with patch.object(ui, "console", test_console):
            ui.print_plan_for_approval(content)
        out = buf.getvalue()
        self.assertIn("line 150 [TODO]", out)
        self.assertIn("line 200 [TODO]", out)
        self.assertNotIn("line 201 [TODO]", out)
        self.assertIn("... (5 more lines)", out)


if __name__ == "__main__":
    unittest.main()
