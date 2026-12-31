"""Tests for Tier 1-3 -> Tier 4 threshold feedback, mid-turn compaction, and circuit breaker."""

from __future__ import annotations

import json
import sys
import time
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if "anthropic" not in sys.modules:
    sys.modules["anthropic"] = types.SimpleNamespace(AsyncAnthropic=object)
if "openai" not in sys.modules:
    sys.modules["openai"] = types.SimpleNamespace(AsyncOpenAI=object)

from mini_claude.agent import Agent, COMPACT_MAX_FAILURES, SNIP_PLACEHOLDER


class _FakeAnthropicMessages:
    def __init__(self, reply_text: str = "summary", error: Exception | None = None):
        self.calls: list[dict] = []
        self.reply_text = reply_text
        self.error = error

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return types.SimpleNamespace(content=[types.SimpleNamespace(type="text", text=self.reply_text)])


class _FakeOpenAICompletions:
    def __init__(self, reply_text: str = "summary", error: Exception | None = None):
        self.calls: list[dict] = []
        self.reply_text = reply_text
        self.error = error

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return types.SimpleNamespace(
            choices=[types.SimpleNamespace(message=types.SimpleNamespace(content=self.reply_text))]
        )


def _new_openai_agent(utilization: float, *, cache_cold: bool = False, error: Exception | None = None) -> tuple[Agent, _FakeOpenAICompletions]:
    agent = object.__new__(Agent)
    agent.use_openai = True
    agent.model = "test-model"
    agent.effective_window = 100_000
    agent.last_input_token_count = int(100_000 * utilization)
    agent._freed_tokens_since_api = 0
    agent._compact_failures = 0
    agent.last_api_call_time = time.time() - (600 if cache_cold else 10)
    agent._loaded_nested_claude_md = set()
    agent._openai_messages = [{"role": "system", "content": "sys"}]
    comp = _FakeOpenAICompletions(error=error)
    agent._openai_client = types.SimpleNamespace(chat=types.SimpleNamespace(completions=comp))
    return agent, comp


def _new_anthropic_agent(utilization: float, *, cache_cold: bool = False, error: Exception | None = None) -> tuple[Agent, _FakeAnthropicMessages]:
    agent = object.__new__(Agent)
    agent.use_openai = False
    agent.model = "test-model"
    agent.effective_window = 100_000
    agent.last_input_token_count = int(100_000 * utilization)
    agent._freed_tokens_since_api = 0
    agent._compact_failures = 0
    agent.last_api_call_time = time.time() - (600 if cache_cold else 10)
    agent._loaded_nested_claude_md = set()
    agent._anthropic_messages = []
    msgs = _FakeAnthropicMessages(error=error)
    agent._anthropic_client = types.SimpleNamespace(messages=msgs)
    return agent, msgs


def _append_oai_tool_pair(agent: Agent, cid: str, name: str, args: dict, result: str) -> int:
    agent._openai_messages.append({
        "role": "assistant",
        "content": None,
        "tool_calls": [{
            "id": cid,
            "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)},
        }],
    })
    agent._openai_messages.append({"role": "tool", "tool_call_id": cid, "content": result})
    return len(agent._openai_messages) - 1


class TestContextCompactionFix(unittest.IsolatedAsyncioTestCase):
    async def test_snip_freed_tokens_skips_tier4_compaction(self) -> None:
        agent, comp = _new_openai_agent(0.88, cache_cold=False)
        huge = "x" * 24_000  # ~6000 tokens each
        i1 = _append_oai_tool_pair(agent, "c1", "read_file", {"file_path": "a.py"}, huge)
        _append_oai_tool_pair(agent, "c2", "read_file", {"file_path": "b.py"}, "b")
        _append_oai_tool_pair(agent, "c3", "read_file", {"file_path": "c.py"}, "c")
        _append_oai_tool_pair(agent, "c4", "read_file", {"file_path": "d.py"}, "d")
        agent._openai_messages.append({"role": "user", "content": "continue"})

        await agent._check_and_compact()

        self.assertEqual(agent._openai_messages[i1]["content"], SNIP_PLACEHOLDER)
        self.assertGreater(agent._freed_tokens_since_api, 3_000)
        self.assertLessEqual(agent._effective_input_tokens, 85_000)
        # Raw API anchor stays intact while effective watermark dropped.
        self.assertEqual(agent.last_input_token_count, 88_000)
        self.assertEqual(len(comp.calls), 0)

    async def test_microcompact_runs_before_tier4_when_cache_cold(self) -> None:
        agent, comp = _new_openai_agent(0.88, cache_cold=True)
        # 20k chars -> ~5000 tokens freed (drops 88k -> ~83k <= 85k).
        i1 = _append_oai_tool_pair(agent, "c1", "read_file", {"file_path": "1.py"}, "y" * 20_000)
        _append_oai_tool_pair(agent, "c2", "read_file", {"file_path": "2.py"}, "2")
        _append_oai_tool_pair(agent, "c3", "read_file", {"file_path": "3.py"}, "3")
        _append_oai_tool_pair(agent, "c4", "read_file", {"file_path": "4.py"}, "4")
        agent._openai_messages.append({"role": "user", "content": "hi again"})

        await agent._check_and_compact()

        self.assertIn(agent._openai_messages[i1]["content"], (SNIP_PLACEHOLDER, "[Old result cleared]"))
        self.assertLessEqual(agent._effective_input_tokens, 85_000)
        self.assertEqual(len(comp.calls), 0)

    async def test_still_triggers_tier4_when_lightweight_not_enough(self) -> None:
        agent, comp = _new_openai_agent(0.92, cache_cold=False)
        agent._openai_messages.extend([
            {"role": "user", "content": "q1"},
            {"role": "assistant", "content": "a1"},
            {"role": "user", "content": "q2"},
            {"role": "assistant", "content": "a2"},
            {"role": "user", "content": "q3"},
        ])

        await agent._check_and_compact()

        self.assertEqual(len(comp.calls), 1)
        self.assertEqual(agent.last_input_token_count, 0)
        self.assertEqual(agent._freed_tokens_since_api, 0)
        self.assertEqual(agent._openai_messages[-1]["content"], "q3")

    async def test_mid_turn_openai_compact_keeps_tool_pair_intact(self) -> None:
        agent, comp = _new_openai_agent(0.92, cache_cold=False)
        _append_oai_tool_pair(agent, "c1", "read_file", {"file_path": "a.py"}, "small")

        await agent._check_and_compact()

        self.assertEqual(len(comp.calls), 1)
        sent = comp.calls[0]["messages"]
        # Summarizer received assistant(tool_calls) followed immediately by tool result.
        roles = [m["role"] for m in sent]
        self.assertEqual(roles, ["system", "assistant", "tool", "user"])
        # Rebuilt history ends with a plain user continuation prompt.
        self.assertEqual(agent._openai_messages[-1]["role"], "user")
        self.assertIn("Continue working", agent._openai_messages[-1]["content"])

    async def test_mid_turn_anthropic_compact_keeps_tool_pair_intact(self) -> None:
        agent, msgs = _new_anthropic_agent(0.92, cache_cold=False)
        agent._anthropic_messages = [
            {"role": "user", "content": "read a.py"},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "read_file", "input": {"file_path": "a.py"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "print(1)"}]},
        ]

        await agent._check_and_compact()

        self.assertEqual(len(msgs.calls), 1)
        sent = msgs.calls[0]["messages"]
        # Full history including tool_result is kept before the summarize prompt.
        self.assertEqual(sent[2]["content"][0]["type"], "tool_result")
        self.assertEqual(agent._anthropic_messages[-1]["role"], "user")
        self.assertIn("Continue working", agent._anthropic_messages[-1]["content"])

    async def test_pipeline_is_idempotent_no_double_deduction(self) -> None:
        agent, _ = _new_openai_agent(0.80, cache_cold=False)
        _append_oai_tool_pair(agent, "c1", "read_file", {"file_path": "a.py"}, "z" * 20_000)
        _append_oai_tool_pair(agent, "c2", "read_file", {"file_path": "b.py"}, "b")
        _append_oai_tool_pair(agent, "c3", "read_file", {"file_path": "c.py"}, "c")
        _append_oai_tool_pair(agent, "c4", "read_file", {"file_path": "d.py"}, "d")

        freed1 = agent._run_compression_pipeline()
        after1 = agent._freed_tokens_since_api
        freed2 = agent._run_compression_pipeline()

        self.assertGreater(freed1, 0)
        self.assertEqual(freed2, 0)
        self.assertEqual(agent._freed_tokens_since_api, after1)

    async def test_circuit_breaker_stops_after_three_failures(self) -> None:
        agent, comp = _new_openai_agent(0.95, cache_cold=False, error=RuntimeError("boom"))
        agent._openai_messages.extend([
            {"role": "user", "content": "q1"},
            {"role": "assistant", "content": "a1"},
            {"role": "user", "content": "q2"},
            {"role": "assistant", "content": "a2"},
            {"role": "user", "content": "q3"},
        ])

        for _ in range(COMPACT_MAX_FAILURES + 2):
            await agent._check_and_compact()

        self.assertEqual(len(comp.calls), COMPACT_MAX_FAILURES)
        self.assertEqual(agent._compact_failures, COMPACT_MAX_FAILURES)


if __name__ == "__main__":
    unittest.main()
