"""Check that the Python CLI can start using model settings from .env."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mini_claude import __main__ as cli


class TestCliDotenv(unittest.TestCase):
    def test_loads_checkout_dotenv_into_openai_client(self):
        async def check_config(agent, prompt):
            self.assertEqual(agent.model, "dotenv-model")
            self.assertEqual(agent._openai_client.api_key, "dotenv-key")
            self.assertEqual(str(agent._openai_client.base_url), "https://example.invalid/v1/")

        self.run_cli(check_config)

    def test_preserves_shell_credentials_and_explicit_model(self):
        async def check_config(agent, prompt):
            self.assertEqual(agent.model, "cli-model")
            self.assertEqual(agent._openai_client.api_key, "shell-key")
            self.assertEqual(str(agent._openai_client.base_url), "https://shell.example.invalid/v1/")

        self.run_cli(
            check_config,
            env={
                "OPENAI_API_KEY": "shell-key",
                "OPENAI_BASE_URL": "https://shell.example.invalid/v1",
                "MINI_CLAUDE_MODEL": "shell-model",
            },
            options=("--model", "cli-model"),
        )

    def run_cli(self, check_config, *, env=None, options=()):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            cli_path = repo / "python" / "mini_claude" / "__main__.py"
            cli_path.parent.mkdir(parents=True)
            (repo / "python" / "pyproject.toml").touch()
            (repo / ".env").write_text(
                "OPENAI_API_KEY=dotenv-key\n"
                "OPENAI_BASE_URL=https://example.invalid/v1\n"
                "MINI_CLAUDE_MODEL=dotenv-model\n",
                encoding="utf-8-sig",
            )

            with (
                patch.dict(os.environ, env or {}, clear=True),
                patch.object(cli, "__file__", str(cli_path)),
                patch.object(Path, "home", return_value=repo / "test-home"),
                patch.object(sys, "argv", ["mini-claude-py", *options, "hello"]),
                patch.object(cli.Agent, "chat", check_config),
            ):
                try:
                    cli.main()
                except SystemExit as exc:
                    self.fail(f"CLI exited before completing the prompt (status {exc.code})")
