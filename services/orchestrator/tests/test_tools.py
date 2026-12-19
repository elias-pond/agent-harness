import json
import sys

import pytest
import tiktoken
from langchain_core.utils.function_calling import convert_to_openai_tool

from agent_harness.context import SYSTEM_PROMPT
from agent_harness.tools import ToolPolicy, core_tools


def test_scoped_file_tools_round_trip_and_reject_ambiguous_edits(tmp_path):
    tools = {tool.name: tool for tool in core_tools(ToolPolicy(tmp_path, frozenset({"src/demo.txt"})))}
    assert set(tools) == {"read", "write", "edit", "bash"}
    path = "src/demo.txt"
    assert tools["write"].invoke({"path": path, "content": "old\r\n"}) == "Written."
    assert tools["edit"].invoke({"path": path, "old": "old", "new": "new"}) == "Edited."
    assert tools["read"].invoke({"path": path}) == "new\r\n"
    assert tools["edit"].invoke({"path": path, "old": "", "new": "bad"}) == "Expected one exact match."
    assert tools["write"].invoke({"path": "other.txt", "content": "bad"}) == "File is outside the task scope."
    assert not (tmp_path / "other.txt").exists()


@pytest.mark.parametrize("path", ["../outside", ".git/config", ".env", "C:drive", "note.txt:stream"])
def test_tool_rejects_private_or_escaping_paths(tmp_path, path):
    read, *_ = core_tools(ToolPolicy(tmp_path, frozenset({"note.txt"})))
    assert read.invoke({"path": path}) in {
        "Use a workspace-relative file path.",
        "Path is reserved for local state or credentials.",
    }


def test_bash_checks_host_approval_and_does_not_forward_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    argv = (sys.executable, "-c", "import os; print('OPENAI_API_KEY' in os.environ)")
    *_, denied = core_tools(ToolPolicy(tmp_path, frozenset()))
    assert denied.invoke({"argv": list(argv)}) == "Host approval required."
    *_, approved = core_tools(ToolPolicy(tmp_path, frozenset(), frozenset({argv})))
    result = approved.invoke({"argv": list(argv)})
    assert result["exit_code"] == 0
    assert result["output"].strip() == "False"


@pytest.mark.parametrize("encoding", ["cl100k_base", "o200k_base"])
def test_core_prompt_and_tool_schema_fit_budget(tmp_path, encoding):
    tools = core_tools(ToolPolicy(tmp_path, frozenset()))
    serialized = json.dumps([convert_to_openai_tool(tool) for tool in tools], separators=(",", ":"))
    count = len(tiktoken.get_encoding(encoding).encode(f"{SYSTEM_PROMPT}\n{serialized}"))
    assert count < 1_000
