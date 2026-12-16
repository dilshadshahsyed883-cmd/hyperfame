# SPDX-License-Identifier: AGPL-3.0-or-later
"""Expose the native Headless registry through the existing ChatGPT FastMCP server.

The bridge keeps one authenticated tunnel and one MCP endpoint for both the
existing Windows automation tools and HyperFame's native production tools.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
from typing import Any

logger = logging.getLogger("hyperfame.headless_mcp.bridge")


def _content_blocks(result: Any) -> list[Any]:
    """Convert registry results to MCP content blocks across supported SDK versions."""
    from mcp.types import ImageContent, TextContent

    if result is None:
        return []
    if not isinstance(result, dict) or not isinstance(result.get("content"), list):
        return [TextContent(type="text", text=json.dumps(result, ensure_ascii=False, default=str))]

    payload = copy.deepcopy(result)
    images: list[Any] = []
    safe_content: list[Any] = []
    for block in payload["content"]:
        if (
            isinstance(block, dict)
            and block.get("type") == "image"
            and isinstance(block.get("data"), str)
        ):
            mime_type = block.get("mimeType") or block.get("mime_type") or ""
            if isinstance(mime_type, str) and mime_type.startswith("image/"):
                images.append(
                    ImageContent(
                        type="image",
                        data=block["data"],
                        mimeType=mime_type,
                    )
                )
                safe_content.append(
                    {
                        key: value
                        for key, value in block.items()
                        if key not in {"data", "mime_type"}
                    }
                )
                continue
        safe_content.append(block)

    payload["content"] = safe_content
    text = TextContent(
        type="text",
        text=json.dumps(payload, ensure_ascii=False, default=str),
    )
    return [text, *images]


class _NativeRegistryTool:
    """FastMCP-compatible tool that delegates raw arguments to the native registry."""

    def __init__(self, definition: dict[str, Any], registry: Any) -> None:
        self.name = str(definition["name"])
        self.title = None
        self.description = str(definition.get("description") or "")
        self.parameters = copy.deepcopy(definition["inputSchema"])
        self.output_schema = None
        self.annotations = None
        self.icons = None
        self.meta = None
        self._registry = registry

    async def run(
        self,
        arguments: dict[str, Any],
        context: Any = None,
        convert_result: bool = False,
    ) -> Any:
        result = await asyncio.to_thread(
            self._registry.call_tool,
            self.name,
            arguments or {},
        )
        return _content_blocks(result)


def register_native_tools(fastmcp_server: Any, registry: Any | None = None) -> tuple[str, ...]:
    """Attach every currently available native registry tool to a FastMCP server.

    The existing MCP endpoint retains its original Windows automation tools.
    Native handlers receive the original unmodified JSON arguments and execute
    in worker threads so media operations do not block the MCP event loop.
    """
    if registry is None:
        from .server import create_registry

        registry, _services = create_registry()

    definitions = registry.list_tools()
    names = [str(item["name"]) for item in definitions]
    if len(names) != len(set(names)):
        raise RuntimeError("The native Headless MCP registry contains duplicate tool names.")
    if len(names) < 109:
        raise RuntimeError(
            f"Expected at least 109 registered native Headless tools; found {len(names)}."
        )

    manager = getattr(fastmcp_server, "_tool_manager", None)
    tool_store = getattr(manager, "_tools", None)
    if not isinstance(tool_store, dict) or not callable(getattr(manager, "list_tools", None)):
        raise TypeError("The connected FastMCP server does not expose the supported tool manager API.")

    existing = {tool.name for tool in manager.list_tools()}
    collisions = sorted(existing.intersection(names))
    if collisions:
        raise RuntimeError(
            "Native Headless MCP tool names collide with existing automation tools: "
            + ", ".join(collisions)
        )

    registered: list[str] = []
    for definition in definitions:
        tool_name = str(definition["name"])
        tool_store[tool_name] = _NativeRegistryTool(definition, registry)
        registered.append(tool_name)

    logger.info("Registered %d native HyperFame Headless MCP tools", len(registered))
    return tuple(registered)
