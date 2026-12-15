# SPDX-License-Identifier: AGPL-3.0-or-later
"""stdio MCP transport for the HyperFame Headless registry."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from .services import HeadlessMCPError, build_services
from .tools import ToolRegistry, register_tools


def create_registry() -> tuple[ToolRegistry, Any]:
    services = build_services()
    registry = ToolRegistry()
    register_tools(registry, services)
    return registry, services


def create_server():
    """Create the MCP SDK server lazily so importing the services needs no MCP SDK."""
    try:
        from mcp.server import Server
        from mcp.types import TextContent, Tool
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
        return [TextContent(type="text", text=json.dumps(payload, ensure_ascii=False, default=str))]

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


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    asyncio.run(run_stdio())


if __name__ == "__main__":
    main()
