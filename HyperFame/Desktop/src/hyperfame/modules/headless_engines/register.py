"""Agent-1-compatible registration adapter for the headless engine tool group.

The central registry remains owned by the MCP foundation. This module only
registers its own 44 handlers and accepts the shared services container.
"""
from __future__ import annotations

from typing import Any, Callable

from .catalog import TOOLS
from .service import dispatch


def _handler(name: str, services: Any) -> Callable[[dict[str, Any]], dict[str, Any]]:
    def invoke(arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        return dispatch(name, arguments or {}, services)
    invoke.__name__ = name
    invoke.__doc__ = next(item.description for item in TOOLS if item.name == name)
    return invoke


def _register_one(registry: Any, spec: Any, handler: Callable[..., Any]) -> None:
    """Support the foundation's explicit registry protocol and FastMCP-like adapters."""
    register_tool = getattr(registry, "register_tool", None)
    if callable(register_tool):
        register_tool(
            name=spec.name,
            handler=handler,
            description=spec.description,
            input_schema=spec.input_schema,
            read_only=spec.read_only,
            idempotent=spec.idempotent,
            mode="headless",
        )
        return

    register = getattr(registry, "register", None)
    if callable(register):
        register(
            name=spec.name,
            handler=handler,
            description=spec.description,
            input_schema=spec.input_schema,
            read_only=spec.read_only,
            idempotent=spec.idempotent,
            mode="headless",
        )
        return

    tool = getattr(registry, "tool", None)
    if callable(tool):
        decorator = tool(name=spec.name, description=spec.description)
        decorator(handler)
        return

    raise TypeError(
        "MCP registry must expose register_tool(name, handler, description, "
        "input_schema, ...) or register(...), or a FastMCP-compatible tool decorator."
    )


def register_tools(registry: Any, services: Any) -> int:
    """Register all 44 headless tools without mutating the central registry."""
    count = 0
    for spec in TOOLS:
        _register_one(registry, spec, _handler(spec.name, services))
        count += 1
    return count
