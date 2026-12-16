# SPDX-License-Identifier: AGPL-3.0-or-later
"""stdio MCP transport for the HyperFame Headless registry."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from .services import HeadlessMCPError, build_services
from .tools import ToolRegistry, register_tools
from hyperfame.modules.headless_engines.register import register_tools as register_headless_engine_tools
from hyperfame.modules.headless_production import register_tools as register_production_tools
from hyperfame.modules.headless_engines.service import shutdown_runtime


def create_registry() -> tuple[ToolRegistry, Any]:
    services = build_services()
    registry = ToolRegistry()
    register_tools(registry, services)
    register_headless_engine_tools(registry, services)
    register_production_tools(registry, services)
    return registry, services


def _tool_response_content(payload: dict[str, Any], TextContent: Any, ImageContent: Any) -> list[Any]:
    """Serialize tool metadata as text and preserve upstream image blocks as MCP images."""
    result = payload.get("result")
    image_items: list[Any] = []
    if isinstance(result, dict) and isinstance(result.get("content"), list):
        result = dict(result)
        safe_content = []
        for block in result["content"]:
            if isinstance(block, dict) and block.get("type") == "image":
                data = block.get("data")
                mime_type = block.get("mimeType") or block.get("mime_type")
                if isinstance(data, str) and data and isinstance(mime_type, str) and mime_type:
                    image_items.append(ImageContent(type="image", data=data, mimeType=mime_type))
                    safe_content.append({
                        key: value for key, value in block.items()
                        if key not in {"data", "mime_type"}
                    })
                    continue
            safe_content.append(block)
        result["content"] = safe_content
        payload = {**payload, "result": result}
    text_item = TextContent(
        type="text",
        text=json.dumps(payload, ensure_ascii=False, default=str),
    )
    return [text_item, *image_items]


def create_server():
    """Create the MCP SDK server lazily so importing the services needs no MCP SDK."""
    try:
        from mcp.server import Server
        from mcp.types import ImageContent, TextContent, Tool
    except ImportError as exc:
        raise RuntimeError(
            "The MCP SDK is not installed. Install requirements/headless-mcp.txt."
        ) from exc

    registry, services = create_registry()
    server = Server("hyperfame-headless")

    @server.list_tools()
    async def list_tools() -> list[Tool]:
        return [
            Tool(
                name=definition["name"],
                description=definition["description"],
                inputSchema=definition["inputSchema"],
            )
            for definition in registry.list_tools()
        ]

    @server.call_tool()
    async def call_tool(name: str, arguments: dict[str, Any] | None = None):
        try:
            result = await asyncio.to_thread(registry.call_tool, name, arguments or {})
            payload = {"ok": True, "result": result}
        except HeadlessMCPError as exc:
            payload = {"ok": False, "error": {"code": exc.code, "message": exc.message}}
        except Exception:
            services.logger.exception("Unhandled MCP transport failure for %s", name)
            payload = {"ok": False, "error": {"code": "internal_error", "message": "Tool execution failed."}}
        return _tool_response_content(payload, TextContent, ImageContent)

    return server, services


async def run_stdio() -> None:
    try:
        from mcp.server.stdio import stdio_server
        from mcp.server.models import InitializationOptions
        from mcp.server.lowlevel.server import NotificationOptions
    except ImportError as exc:
        raise RuntimeError(
            "The MCP SDK is not installed. Install requirements/headless-mcp.txt."
        ) from exc

    server, services = create_server()
    logger = logging.getLogger("hyperfame.headless_mcp")
    logger.info("Starting HyperFame Headless MCP with %d registered tools", len(services.capabilities))
    try:
        async with stdio_server() as (read_stream, write_stream):
            await server.run(
                read_stream,
                write_stream,
                InitializationOptions(
                    server_name="hyperfame-headless",
                    server_version="1.0.0",
                    capabilities=server.get_capabilities(
                        notification_options=NotificationOptions(),
                        experimental_capabilities={},
                    ),
                ),
            )
    finally:
        # MCP clients may disconnect while render, narration or preview work is
        # active. Shut down only the jobs and preview sessions owned by this
        # server process; never adopt or terminate unrelated user processes.
        shutdown_runtime(services)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    asyncio.run(run_stdio())


if __name__ == "__main__":
    main()
