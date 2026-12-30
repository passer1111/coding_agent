import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mini_claude.tools import execute_tool
from mini_claude.agent import Agent


class TestReadBeforeEdit(unittest.TestCase):
    def test_agent_history_reset_clears_read_records(self):
        agent = Agent.__new__(Agent)
        agent.use_openai = False
        agent._loaded_nested_claude_md = set()
        agent._anthropic_messages = []
        agent._openai_messages = []
        for reset in (agent.clear_history, agent._clear_history_keep_system, lambda: agent.restore_session({})):
            agent._read_file_state = {"file": "digest"}
            with patch("mini_claude.agent.print_info"):
                reset()
            self.assertEqual(agent._read_file_state, {})

    def test_same_file_relative_and_absolute_paths_share_record(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as directory:
            path = Path(directory) / "file.txt"
            path.write_text("first", encoding="utf-8")
            state = {}
            relative = os.path.relpath(path, Path.cwd())
            asyncio.run(execute_tool("read_file", {"file_path": relative}, state))
            result = asyncio.run(execute_tool("edit_file", {
                "file_path": str(path), "old_string": "first", "new_string": "second",
            }, state))
            self.assertIn("Successfully edited", result)

    def test_external_change_with_restored_timestamp_requires_reread(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "file.txt"
            path.write_text("first", encoding="utf-8")
            state = {}
            async def run(name, **kwargs):
                return await execute_tool(name, kwargs, state)
            edit = {"file_path": str(path), "old_string": "first", "new_string": "second"}
            self.assertIn("read", asyncio.run(run("edit_file", **edit)).lower())
            self.assertIn("first", asyncio.run(run("read_file", file_path=str(path))))
            timestamp = path.stat().st_mtime_ns
            path.write_text("third", encoding="utf-8")
            os.utime(path, ns=(timestamp, timestamp))
            result = asyncio.run(run("edit_file", **edit))
            self.assertIn("read", result.lower())
            self.assertEqual(path.read_text(encoding="utf-8"), "third")
            asyncio.run(run("read_file", file_path=str(path)))
            edit.update(old_string="third", new_string="fourth")
            self.assertIn("Successfully edited", asyncio.run(run("edit_file", **edit)))
            edit.update(old_string="fourth", new_string="fifth")
            self.assertIn("Successfully edited", asyncio.run(run("edit_file", **edit)))

    def test_failed_read_invalidates_existing_record(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "file.txt"
            path.write_text("first", encoding="utf-8")
            state = {}
            asyncio.run(execute_tool("read_file", {"file_path": str(path)}, state))
            path.unlink()
            asyncio.run(execute_tool("read_file", {"file_path": str(path)}, state))
            path.write_text("first", encoding="utf-8")
            result = asyncio.run(execute_tool("write_file", {"file_path": str(path), "content": "new"}, state))
            self.assertIn("read", result.lower())
            self.assertEqual(path.read_text(encoding="utf-8"), "first")

    def test_new_file_can_be_written_and_edited(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "new.txt"
            state = {}
            result = asyncio.run(execute_tool("write_file", {"file_path": str(path), "content": "one"}, state))
            self.assertIn("Successfully wrote", result)
            result = asyncio.run(execute_tool("edit_file", {"file_path": str(path), "old_string": "one", "new_string": "two"}, state))
            self.assertIn("Successfully edited", result)
