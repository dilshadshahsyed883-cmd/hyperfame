"""Headless engine MCP integrations; no GUI or second MCP server is created."""

from .catalog import TOOLS, TOOL_NAMES
from .register import register_tools

__all__ = ["TOOLS", "TOOL_NAMES", "register_tools"]
