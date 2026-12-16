# SPDX-License-Identifier: AGPL-3.0-or-later
"""Expose the native Headless registry through the existing ChatGPT FastMCP server.

The bridge keeps one authenticated tunnel and one MCP endpoint for both the
existing Windows automation tools and HyperFame's native production tools.
"""

from __future__ import annotations

import asyncio
import base64
import copy
import inspect
import keyword
import logging
import re
from typing import Any, Optional

logger = logging.getLogger("hyperfame.headless_mcp.bridge")


def _allows_null(schema: dict[str, Any]) -> bool:
    schema_type = schema.get("type")
    if isinstance(schema_type, list) and "null" in schema_type:
        return True
    for key in ("anyOf", "oneOf"):
        variants = schema.get(key)
        if isinstance(variants, list) and any(
            isinstance(item, dict) and item.get("type") == "null"
            for item in variants
        ):
            return True
    return False


def _python_type(schema: dict[str, Any]) -> Any:
    """Map JSON Schema primitives to FastMCP/Pydantic annotations.

    The exact source JSON Schema is restored on the registered FastMCP tool
    after registration. The annotation exists to let FastMCP validate and
    dispatch keyword arguments; the native registry performs authoritative
    schema validation before executing a handler.
    """
    schema_type = schema.get("type")
    if isinstance(schema_type, list):
        schema_type = next((item for item in schema_type if item != "null"), None)
    if schema_type == "string":
        return str
    if schema_type == "integer":
        return int
    if schema_type == "number":
        return float
    if schema_type == "boolean":
        return bool
    if schema_type == "array":
        return list[Any]
    if schema_type == "object":
        return dict[str, Any]
    for key in ("anyOf", "oneOf"):
        variants = schema.get(key)
        if isinstance(variants, list):
            non_null = [item for item in variants if isinstance(item, dict) and item.get("type") != "null"]
            if len(non_null) == 1:
                return _python_type(non_null[0])
    return Any


def _safe_parameter_name(name: str, used: set[str]) -> str:
    candidate = name
    if not candidate.isidentifier() or keyword.iskeyword(candidate) or candidate.startswith("_"):
        candidate = re.sub(r"\\W", "_", candidate)
        if not candidate or candidate[0].isdigit():
            candidate = f"arg_{candidate}"
    base = candidate
    suffix = 2
    while candidate in used:
        candidate = f"{base}_{suffix}"
        suffix += 1
    used.add(candidate)
    return candidate


def _tool_signature(
    definition: dict[str, Any],
) -> tuple[inspect.Signature, dict[str, str], dict[str, dict[str, Any]]]:
    schema = definition.get("inputSchema") or {"type": "object", "properties": {}}
    properties = schema.get("properties") or {}
    required = set(schema.get("required") or [])
    used: set[str] = set()
    safe_to_original: dict[str, str] = {}
    property_schemas: dict[str, dict[str, Any]] = {}
    parameters: list[inspect.Parameter] = []

    for original_name, raw_property_schema in properties.items():
        property_schema = raw_property_schema if isinstance(raw_property_schema, dict) else {}
        safe_name = _safe_parameter_name(str(original_name), used)
        safe_to_original[safe_name] = str(original_name)
        property_schemas[str(original_name)] = property_schema
        annotation = _python_type(property_schema)
        if _allows_null(property_schema):
            annotation = Optional[annotation]
        default = (
            inspect.Parameter.empty
            if original_name in required
            else property_schema.get("default", None)
        )
        parameters.append(
            inspect.Parameter(
                safe_name,
                kind=inspect.Parameter.POSITIONAL_OR_KEYWORD,
                default=default,
                annotation=annotation,
            )
        )

    return inspect.Signature(parameters), safe_to_original, property_schemas


def _convert_native_result(result: Any) -> Any:
    """Preserve native MCP image blocks when returning through FastMCP."""
    if not isinstance(result, dict) or not isinstance(result.get("content"), list):
        return result

    from mcp.server.fastmcp import Image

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
            try:
                image_bytes = base64.b64decode(block["data"], validate=True)
            except (ValueError, TypeError):
                safe_content.append(block)
                continue
            if not isinstance(mime_type, str) or not mime_type.startswith("image/"):
                safe_content.append(block)
                continue
            image_format = mime_type.split("/", 1)[1].split(";", 1)[0].strip() or "png"
            images.append(Image(data=image_bytes, format=image_format))
            safe_content.append(
                {
                    key: value
                    for key, value in block.items()
                    if key not in {"data", "mime_type"}
                }
            )
        else:
            safe_content.append(block)

    payload["content"] = safe_content
    import json

    return [json.dumps(payload, ensure_ascii=False, default=str), *images]


def register_native_tools(fastmcp_server: Any, registry: Any | None = None) -> tuple[str, ...]:
    """Attach every currently available native registry tool to a FastMCP server.

    The existing MCP endpoint retains its original Windows automation tools.
    Native handlers execute in worker threads so long-running media operations
    do not block the MCP event loop.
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
    if manager is None or not callable(getattr(manager, "get_tool", None)):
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
        signature, safe_to_original, property_schemas = _tool_signature(definition)

        async def invoke(_name=tool_name, _mapping=safe_to_original,
                         _schemas=property_schemas, **kwargs):
            arguments: dict[str, Any] = {}
            for safe_name, original_name in _mapping.items():
                if safe_name not in kwargs:
                    continue
                value = kwargs[safe_name]
                property_schema = _schemas[original_name]
                if value is None and not _allows_null(property_schema):
                    if "default" not in property_schema:
                        continue
                arguments[original_name] = value
            result = await asyncio.to_thread(registry.call_tool, _name, arguments)
            return _convert_native_result(result)

        invoke.__name__ = tool_name
        invoke.__doc__ = str(definition.get("description") or "")
        invoke.__signature__ = signature

        fastmcp_server.add_tool(
            invoke,
            name=tool_name,
            description=str(definition.get("description") or ""),
        )
        registered_tool = manager.get_tool(tool_name)
        if registered_tool is None:
            raise RuntimeError(f"FastMCP failed to register native tool '{tool_name}'.")
        # Keep the original JSON Schema, including enums, bounds, const values,
        # nested object constraints and descriptions, visible to MCP clients.
        registered_tool.parameters = copy.deepcopy(definition["inputSchema"])
        registered.append(tool_name)

    logger.info("Registered %d native HyperFame Headless MCP tools", len(registered))
    return tuple(registered)
