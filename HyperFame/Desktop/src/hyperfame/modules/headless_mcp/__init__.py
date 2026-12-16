# SPDX-License-Identifier: AGPL-3.0-or-later
"""HyperFame native Headless MCP integration.

This package is deliberately independent of PySide6 and the desktop GUI.
"""

from .services import HeadlessMCPError, HeadlessServices, build_services
from .tools import ToolRegistry, register_tools

__all__ = [
    "HeadlessMCPError", "HeadlessServices", "ToolRegistry",
    "build_services", "register_tools",
]
