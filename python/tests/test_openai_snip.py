"""Tests for OpenAI Tier 2 snip parity (SNIPPABLE_TOOLS filter + read_file dedup)."""

from __future__ import annotations

import json
import sys
import time
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Allow importing mini_claude.agent in environments without optional SDK packages.
if "anthropic" not in sys.modules:
    sys.modules["anthropic"] = types.SimpleNamespace(AsyncAnthropic=object)
if "openai" not in sys.modules:
    sys.modules["openai"] = types.SimpleNamespace(AsyncOpenAI=object)

from mini_claude.agent import Agent, SNIP_PLACEHOLDER


def _make_agent(utilization: float, *, cache_cold: bool = True) -> Agent:
    agent = object.__new__(Agent)
    agent.effective_window = 100_000
    agent.last_input_token_count = int(100_000 * utilization)
    agent.last_api_call_time = time.time() - (600 if cache_cold else 10)
    agent._openai_messages = [{"role": "system", "content": "sys"}]
    return agent


def _append_tool_pair(agent: Agent, call_id: str, name: str, args: dict | str, result: str) -> int:
    raw_args = args if isinstance(args, str) else json.dumps(args)
    agent._openai_messages.append({
        "role": "assistant",
        "content": None,
        "tool_calls": [{
            "id": call_id,
            "type": "function",
            "function": {"name": name, "arguments": raw_args},
        }],
    })
    agent._openai_messages.append({
        "role": "tool",
        "tool_call_id": call_id,
        "content": result,
    })
    return len(agent._openai_messages) - 1


class TestOpenAISnip(unittest.TestCase):
    def test_only_snips_snippable_tools_and_keeps_recent_three(self) -> None:
        agent = _make_agent(0.65, cache_cold=True)
        i_skill = _append_tool_pair(agent, "c0", "skill", {"skill_name": "review"}, "important skill prompt")
        i_read1 = _append_tool_pair(agent, "c1", "read_file", {"file_path": "a.py"}, "content a")
        i_agent = _append_tool_pair(agent, "c2", "agent", {"type": "explore"}, "subagent summary")
        i_grep = _append_tool_pair(agent, "c3", "grep_search", {"pattern": "x"}, "grep result")
        i_list = _append_tool_pair(agent, "c4", "list_files", {"pattern": "*"}, "list result")
        i_shell = _append_tool_pair(agent, "c5", "run_shell", {"command": "pytest"}, "shell result")

        agent._snip_stale_results_openai()

        # Non-snippable tools stay intact even though they are older.
        self.assertEqual(agent._openai_messages[i_skill]["content"], "important skill prompt")
        self.assertEqual(agent._openai_messages[i_agent]["content"], "subagent summary")
        # Oldest snippable result is snipped; latest 3 snippable results remain.
        self.assertEqual(agent._openai_messages[i_read1]["content"], SNIP_PLACEHOLDER)
        self.assertEqual(agent._openai_messages[i_grep]["content"], "grep result")
        self.assertEqual(agent._openai_messages[i_list]["content"], "list result")
        self.assertEqual(agent._openai_messages[i_shell]["content"], "shell result")

    def test_deduplicates_earlier_read_file_even_within_recent_three(self) -> None:
        agent = _make_agent(0.65, cache_cold=True)
        i_a_old = _append_tool_pair(agent, "c1", "read_file", {"file_path": "a.py"}, "old a")
        i_b = _append_tool_pair(agent, "c2", "read_file", {"file_path": "b.py"}, "b")
        i_a_new = _append_tool_pair(agent, "c3", "read_file", {"file_path": "a.py"}, "new a")
        i_c = _append_tool_pair(agent, "c4", "grep_search", {"pattern": "z"}, "grep z")

        agent._snip_stale_results_openai()

        # Older read of a.py is snipped; newer read of a.py, b.py, and grep stay.
        self.assertEqual(agent._openai_messages[i_a_old]["content"], SNIP_PLACEHOLDER)
        self.assertEqual(agent._openai_messages[i_b]["content"], "b")
        self.assertEqual(agent._openai_messages[i_a_new]["content"], "new a")
        self.assertEqual(agent._openai_messages[i_c]["content"], "grep z")

    def test_respects_cache_hot_gate_and_hot_override(self) -> None:
        agent = _make_agent(0.65, cache_cold=False)
        i_read1 = _append_tool_pair(agent, "c1", "read_file", {"file_path": "1.py"}, "1")
        _append_tool_pair(agent, "c2", "read_file", {"file_path": "2.py"}, "2")
        _append_tool_pair(agent, "c3", "read_file", {"file_path": "3.py"}, "3")
        _append_tool_pair(agent, "c4", "read_file", {"file_path": "4.py"}, "4")

        agent._snip_stale_results_openai()
        self.assertEqual(agent._openai_messages[i_read1]["content"], "1")

        # Crossing SNIP_HOT_OVERRIDE (0.75) forces snip even when cache is hot.
        agent.last_input_token_count = 75_000
        agent._snip_stale_results_openai()
        self.assertEqual(agent._openai_messages[i_read1]["content"], SNIP_PLACEHOLDER)

    def test_handles_malformed_json_arguments_safely(self) -> None:
        agent = _make_agent(0.65, cache_cold=True)
        i_bad = _append_tool_pair(agent, "c1", "read_file", "{not-json", "bad args read")
        _append_tool_pair(agent, "c2", "read_file", {"file_path": "2.py"}, "2")
        _append_tool_pair(agent, "c3", "read_file", {"file_path": "3.py"}, "3")
        _append_tool_pair(agent, "c4", "read_file", {"file_path": "4.py"}, "4")

        agent._snip_stale_results_openai()
        self.assertEqual(agent._openai_messages[i_bad]["content"], SNIP_PLACEHOLDER)


class TestMicrocompactFilter(unittest.TestCase):
    def test_microcompact_openai_protects_non_snippable_tools(self) -> None:
        agent = _make_agent(0.20, cache_cold=True)
        i_skill = _append_tool_pair(agent, "c0", "skill", {"skill_name": "review"}, "skill body")
        i_plan = _append_tool_pair(agent, "c1", "exit_plan_mode", {}, "approved plan")
        i_read1 = _append_tool_pair(agent, "c2", "read_file", {"file_path": "1.py"}, "1")
        i_read2 = _append_tool_pair(agent, "c3", "read_file", {"file_path": "2.py"}, "2")
        i_read3 = _append_tool_pair(agent, "c4", "read_file", {"file_path": "3.py"}, "3")
        i_read4 = _append_tool_pair(agent, "c5", "read_file", {"file_path": "4.py"}, "4")

        agent._microcompact_openai()

        self.assertEqual(agent._openai_messages[i_skill]["content"], "skill body")
        self.assertEqual(agent._openai_messages[i_plan]["content"], "approved plan")
        self.assertEqual(agent._openai_messages[i_read1]["content"], "[Old result cleared]")
        self.assertEqual(agent._openai_messages[i_read2]["content"], "2")
        self.assertEqual(agent._openai_messages[i_read3]["content"], "3")
        self.assertEqual(agent._openai_messages[i_read4]["content"], "4")

    def test_microcompact_anthropic_protects_non_snippable_tools(self) -> None:
        agent = object.__new__(Agent)
        agent.last_api_call_time = time.time() - 600
        agent._anthropic_messages = [
            {"role": "assistant", "content": [
                {"type": "tool_use", "id": "t0", "name": "agent", "input": {}},
                {"type": "tool_use", "id": "t1", "name": "read_file", "input": {"file_path": "1.py"}},
                {"type": "tool_use", "id": "t2", "name": "read_file", "input": {"file_path": "2.py"}},
                {"type": "tool_use", "id": "t3", "name": "read_file", "input": {"file_path": "3.py"}},
                {"type": "tool_use", "id": "t4", "name": "read_file", "input": {"file_path": "4.py"}},
            ]},
            {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "t0", "content": "subagent summary"},
                {"type": "tool_result", "tool_use_id": "t1", "content": "1"},
                {"type": "tool_result", "tool_use_id": "t2", "content": "2"},
                {"type": "tool_result", "tool_use_id": "t3", "content": "3"},
                {"type": "tool_result", "tool_use_id": "t4", "content": "4"},
            ]},
        ]

        agent._microcompact_anthropic()

        blocks = agent._anthropic_messages[1]["content"]
        self.assertEqual(blocks[0]["content"], "subagent summary")
        self.assertEqual(blocks[1]["content"], "[Old result cleared]")
        self.assertEqual(blocks[2]["content"], "2")
        self.assertEqual(blocks[3]["content"], "3")
        self.assertEqual(blocks[4]["content"], "4")


if __name__ == "__main__":
    unittest.main()
