import asyncio
import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mini_claude import memory
from mini_claude.tools import _auto_update_memory_index


class TestMemoryEncoding(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Windows profile and code page behavior")
    def test_cli_starts_with_utf8_memory_index_in_gbk_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            project_hash = hashlib.sha256(str(project).encode()).hexdigest()[:16]
            memory_dir = project / ".mini-claude" / "projects" / project_hash / "memory"
            memory_dir.mkdir(parents=True)
            (memory_dir / "MEMORY.md").write_text("# 中文记忆 — project", encoding="utf-8")
            env = os.environ.copy()
            env.update({
                "USERPROFILE": str(project),
                "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
                "PYTHONUTF8": "0",
                "PYTHONIOENCODING": "utf-8",
                "OPENAI_API_KEY": "test-key",
                "OPENAI_BASE_URL": "https://example.invalid/v1",
            })
            result = subprocess.run(
                [sys.executable, "-B", "-m", "mini_claude"],
                cwd=project, env=env, input="exit\n", capture_output=True,
                encoding="utf-8", errors="replace", timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("UnicodeDecodeError", result.stderr)

    def test_utf8_index_and_mixed_memory_files(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "MEMORY.md").write_text("# 记忆 — 项目", encoding="utf-8")
            (folder / "utf8.md").write_text("---\nname: 中文\ndescription: 测试\ntype: project\n---\n内容", encoding="utf-8")
            (folder / "legacy.md").write_bytes("---\nname: 旧记忆\ndescription: 旧内容\ntype: project\n---\n内容".encode("gbk"))
            with patch.object(memory, "get_memory_dir", return_value=folder), patch("mini_claude.tools.get_memory_dir", return_value=folder), patch("locale.getencoding", return_value="cp936"):
                self.assertIn("记忆 — 项目", memory.build_memory_prompt_section())
                self.assertEqual({entry.name for entry in memory.list_memories()}, {"中文", "旧记忆"})
                self.assertEqual(len(memory.scan_memory_headers()), 2)
                async def choose(system, user):
                    return '{"selected_memories": ["legacy.md", "utf8.md"]}'
                selected = asyncio.run(memory.select_relevant_memories("测试", choose, set()))
                self.assertEqual(len(selected), 2)
                _auto_update_memory_index(str(folder / "utf8.md"))
                index = (folder / "MEMORY.md").read_text(encoding="utf-8")
                self.assertIn("旧记忆", index)
                self.assertIn("中文", index)

    def test_save_memory_writes_utf8(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            with patch.object(memory, "get_memory_dir", return_value=folder):
                filename = memory.save_memory("project", "项目说明", "project", "中文内容")
                self.assertIn("中文内容", (folder / filename).read_text(encoding="utf-8"))
                self.assertIn("项目说明", (folder / "MEMORY.md").read_text(encoding="utf-8"))
