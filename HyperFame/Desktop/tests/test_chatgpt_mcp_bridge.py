from __future__ import annotations

import asyncio
from importlib import import_module

import pytest

pytest.importorskip("mcp")


def test_chatgpt_mcp_server_exposes_native_and_windows_tools(monkeypatch, tmp_path):
    monkeypatch.setenv("HYPERFAME_MCP_ROOTS", str(tmp_path))
    module = import_module(
        "hyperfame.modules.ai_video_studio.powershell_mcp.server"
    )

    assert module.mcp.name == "HyperFame MCP"
    tools = asyncio.run(module.mcp.list_tools())
    names = [tool.name for tool in tools]
    available = set(names)
    native_names = set(module.HEADLESS_MCP_TOOL_NAMES)

    assert len(module.HEADLESS_MCP_TOOL_NAMES) >= 109
    assert len(names) >= len(module.HEADLESS_MCP_TOOL_NAMES) + 46
    assert native_names.issubset(available)
    assert {"run_powershell", "get_system_info"}.issubset(available)
    assert len(names) == len(available)

    # Verify a real, read-only native tool can execute through the same server.
    result = asyncio.run(module.mcp.call_tool("concat_version", {}))
    assert result
