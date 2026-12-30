import asyncio
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mini_claude.tools import execute_tool


class TestToolOutput(unittest.TestCase):
    def test_write_returns_path_and_writes_contents(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.txt"
            result = asyncio.run(execute_tool("write_file", {
                "file_path": str(path), "content": "first\nsecond\n",
            }))
            self.assertEqual(result, f"Successfully wrote to {path}")
            self.assertEqual(path.read_text(encoding="utf-8"), "first\nsecond\n")

    def test_read_and_edit_system_encoded_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.txt"
            path.write_bytes("第一行\n中文旧内容".encode("gbk"))
            with patch("locale.getencoding", return_value="cp936"):
                read = asyncio.run(execute_tool("read_file", {"file_path": str(path)}))
                edited = asyncio.run(execute_tool("edit_file", {
                    "file_path": str(path), "old_string": "中文旧内容", "new_string": "中文新内容",
                }))
            self.assertIn("中文旧内容", read)
            self.assertIn("Successfully edited", edited)
            self.assertEqual(path.read_text(encoding="gbk"), "第一行\n中文新内容")

    def test_edit_unrepresentable_character_preserves_original(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.txt"
            original = "中文".encode("gbk")
            path.write_bytes(original)
            with patch("locale.getencoding", return_value="cp936"):
                result = asyncio.run(execute_tool("edit_file", {
                    "file_path": str(path), "old_string": "中文", "new_string": "😀",
                }))
            self.assertIn("Error", result)
            self.assertEqual(path.read_bytes(), original)

    def test_write_new_file_as_utf8_and_preserve_existing_encoding(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.txt"
            with patch("locale.getencoding", return_value="cp936"):
                asyncio.run(execute_tool("write_file", {"file_path": str(path), "content": "你好"}))
                self.assertEqual(path.read_bytes(), "你好".encode("utf-8"))
                path.write_bytes("旧内容".encode("gbk"))
                asyncio.run(execute_tool("write_file", {"file_path": str(path), "content": "新内容"}))
                self.assertEqual(path.read_bytes(), "新内容".encode("gbk"))

    def test_search_utf8_and_system_encoded_files(self):
        with tempfile.TemporaryDirectory() as directory:
            utf8_path = Path(directory) / "utf8.txt"
            gbk_path = Path(directory) / "gbk.txt"
            utf8_path.write_bytes("中文".encode("utf-8"))
            gbk_path.write_bytes("中文".encode("gbk"))
            with patch("locale.getencoding", return_value="cp936"), patch("mini_claude.tools.IS_WIN", True):
                result = asyncio.run(execute_tool("grep_search", {"pattern": "中文", "path": directory}))
            self.assertIn(f"{utf8_path}:1:中文", result)
            self.assertIn(f"{gbk_path}:1:中文", result)

    def test_edit_preserves_utf8_bom(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.txt"
            path.write_bytes("旧内容".encode("utf-8-sig"))
            result = asyncio.run(execute_tool("edit_file", {
                "file_path": str(path), "old_string": "旧内容", "new_string": "新内容",
            }))
            self.assertIn("Successfully edited", result)
            self.assertEqual(path.read_bytes(), "新内容".encode("utf-8-sig"))

    def test_write_rejects_undecodable_existing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.txt"
            original = b"\xff\xff"
            path.write_bytes(original)
            with patch("locale.getencoding", return_value="utf-8"):
                result = asyncio.run(execute_tool("write_file", {"file_path": str(path), "content": "hello"}))
            self.assertIn("Error", result)
            self.assertEqual(path.read_bytes(), original)

    def test_shell_preserves_utf8_and_successful_stderr(self):
        script = "import sys; sys.stdout.buffer.write('中文'.encode('utf-8')); sys.stderr.buffer.write(b'warning')"
        command = subprocess.list2cmdline([sys.executable, "-c", script])
        with patch("locale.getencoding", return_value="cp936"):
            result = asyncio.run(execute_tool("run_shell", {"command": command}))
        self.assertIn("中文", result)
        self.assertIn("warning", result)

    def test_shell_decodes_local_encoding_when_not_utf8(self):
        script = "import sys; sys.stdout.buffer.write(bytes([0xd6,0xd0,0xce,0xc4]))"
        command = subprocess.list2cmdline([sys.executable, "-c", script])
        with patch("locale.getencoding", return_value="cp936"):
            result = asyncio.run(execute_tool("run_shell", {"command": command}))
        self.assertIn("中文", result)

    def test_shell_reports_failure_and_both_streams(self):
        script = "import sys; print('output'); print('problem', file=sys.stderr); sys.exit(7)"
        command = subprocess.list2cmdline([sys.executable, "-c", script])
        result = asyncio.run(execute_tool("run_shell", {"command": command}))
        self.assertIn("exit code 7", result)
        self.assertIn("output", result)
        self.assertIn("problem", result)

    def test_search_explicit_file_with_windows_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.txt"
            path.write_text("first\nfind me\n", encoding="utf-8")
            with patch("mini_claude.tools.IS_WIN", True):
                result = asyncio.run(execute_tool("grep_search", {"pattern": "find", "path": str(path)}))
            self.assertEqual(result, f"{path}:2:find me")

    def test_search_directory_respects_include(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.txt"
            path.write_text("find me", encoding="utf-8")
            (Path(directory) / "skip.py").write_text("find me", encoding="utf-8")
            with patch("mini_claude.tools.IS_WIN", True):
                result = asyncio.run(execute_tool("grep_search", {
                    "pattern": "find", "path": directory, "include": "*.txt",
                }))
            self.assertEqual(result, f"{path}:1:find me")


if __name__ == "__main__":
    unittest.main()
