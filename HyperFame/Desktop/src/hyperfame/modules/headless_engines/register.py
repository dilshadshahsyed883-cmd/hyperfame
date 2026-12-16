"""Agent-1-compatible registration adapter for the headless engine tool group.

The central registry remains owned by the MCP foundation. This module registers implemented handlers from its 44-tool catalogue and accepts the shared services container. The 11 native export/preview tools remain hidden until their provider is available.
"""
from __future__ import annotations

from typing import Any, Callable

from .catalog import NATIVE_EXPORT_PREVIEW_TOOL_NAMES, TOOLS
from .concat_mcp import ensure_native_provider
from .service import dispatch


def _handler(name: str, services: Any) -> Callable[[dict[str, Any]], dict[str, Any]]:
    def invoke(arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        return dispatch(name, arguments or {}, services)
    invoke.__name__ = name
    invoke.__doc__ = next(item.description for item in TOOLS if item.name == name)
    return invoke


def _register_one(registry: Any, spec: Any, handler: Callable[..., Any]) -> None:
    """Use Agent 1's transport-neutral registry contract, with Agent 2 adapter support."""
    register = getattr(registry, "register", None)
    if callable(register):
        register(spec.name, spec.description, handler, spec.input_schema)
        return
    register_tool = getattr(registry, "register_tool", None)
    if callable(register_tool):
        register_tool(
            name=spec.name,
            description=spec.description,
            input_schema=spec.input_schema,
            handler=handler,
        )
        return
    raise TypeError(
        "MCP registry must expose register(name, description, handler, input_schema) "
        "or register_tool(name=..., description=..., input_schema=..., handler=...)."
    )


def _native_export_preview_ready(services: Any) -> bool:
    providers = services.get("providers") if isinstance(services, dict) else getattr(services, "providers", None)
    backend = None
    for name in ("headless_backend", "concat_backend", "native_backend",
                 "export_preview_backend", "renderer"):
        backend = services.get(name) if isinstance(services, dict) else getattr(services, name, None)
        if backend is not None:
            break
    if backend is None and isinstance(providers, dict):
        if set(NATIVE_EXPORT_PREVIEW_TOOL_NAMES).issubset(providers):
            backend = {name: providers[name] for name in NATIVE_EXPORT_PREVIEW_TOOL_NAMES}
        else:
            backend = providers.get("export_preview") or providers.get("headless_export_preview")
    if backend is None:
        return False
    available = getattr(backend, "available", True)
    if callable(available):
        available = available()
    if not available:
        return False
    names = getattr(backend, "tool_names", None) or getattr(backend, "supported_tools", None)
    if callable(names):
        names = names()
    if names is not None:
        return set(NATIVE_EXPORT_PREVIEW_TOOL_NAMES).issubset(set(names))
    supports = getattr(backend, "supports_tool", None)
    if callable(supports):
        return all(bool(supports(name)) for name in NATIVE_EXPORT_PREVIEW_TOOL_NAMES)
    if isinstance(backend, dict):
        def provider_ready(provider: Any) -> bool:
            return callable(provider) or any(
                callable(getattr(provider, method, None)) for method in ("call", "invoke", "execute", "run")
            )
        return all(provider_ready(backend.get(name)) for name in NATIVE_EXPORT_PREVIEW_TOOL_NAMES)
    return all(callable(getattr(backend, name, None)) for name in NATIVE_EXPORT_PREVIEW_TOOL_NAMES)


def register_tools(registry: Any, services: Any) -> list[str]:
    """Register implemented headless tools; native export/preview is provider-gated."""
    registered: list[str] = []
    ensure_native_provider(services)
    native_ready = _native_export_preview_ready(services)
    for spec in TOOLS:
        if spec.name in NATIVE_EXPORT_PREVIEW_TOOL_NAMES and not native_ready:
            continue
        _register_one(registry, spec, _handler(spec.name, services))
        registered.append(spec.name)
    capabilities = services.get("capabilities") if isinstance(services, dict) else getattr(services, "capabilities", None)
    if isinstance(capabilities, list):
        for name in registered:
            if name not in capabilities:
                capabilities.append(name)
    return registered
