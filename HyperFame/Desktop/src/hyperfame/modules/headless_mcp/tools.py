# SPDX-License-Identifier: AGPL-3.0-or-later
"""Native MCP registry: 29 Agent-1 tools plus the HyperFame media inventory extension."""

from __future__ import annotations

import copy
import json
import math
import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Callable

from .services import HeadlessMCPError, HeadlessServices


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    handler: Callable[[dict[str, Any]], Any]
    input_schema: dict[str, Any]


class ToolRegistry:
    """Small transport-neutral registry shared by all HyperFame Headless modules."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolDefinition] = {}

    def register(
        self, name: str, description: str,
        handler: Callable[[dict[str, Any]], Any],
        input_schema: dict[str, Any],
    ) -> None:
        if not isinstance(name, str) or not name or not name.replace("_", "").isalnum():
            raise ValueError("Tool name must be a non-empty snake_case identifier.")
        if name in self._tools:
            raise ValueError(f"MCP tool already registered: {name}")
        if not callable(handler):
            raise TypeError(f"Handler for {name} must be callable.")
        if not isinstance(input_schema, dict) or input_schema.get("type") != "object":
            raise ValueError(f"Tool {name} must declare an object input schema.")
        self._tools[name] = ToolDefinition(
            name=name, description=str(description), handler=handler,
            input_schema=copy.deepcopy(input_schema),
        )

    @property
    def tools(self) -> dict[str, ToolDefinition]:
        return dict(self._tools)

    def list_tools(self) -> list[dict[str, Any]]:
        return [
            {"name": item.name, "description": item.description, "inputSchema": copy.deepcopy(item.input_schema)}
            for item in self._tools.values()
        ]

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        if name not in self._tools:
            raise HeadlessMCPError("not_found", f"Unknown MCP tool: {name}")
        args = arguments if arguments is not None else {}
        if not isinstance(args, dict):
            raise HeadlessMCPError("invalid_arguments", "Tool arguments must be a JSON object.")
        definition = self._tools[name]
        validate_arguments(definition.input_schema, args, name)
        started = time.monotonic()
        try:
            return definition.handler(args)
        except HeadlessMCPError:
            raise
        except Exception as exc:
            raise HeadlessMCPError("internal_error", f"{name} failed; inspect the HyperFame Headless log.") from exc
        finally:
            # Handlers may attach a logger through a closure; the registry does not log argument contents.
            _ = time.monotonic() - started


def _finite_number(value: int | float) -> bool:
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _schema_type_matches(expected: str, value: Any) -> bool:
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool) and _finite_number(value)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "null":
        return value is None
    return True


def _validate_schema_value(schema: dict[str, Any], value: Any, path: str) -> None:
    """Validate the JSON Schema subset used by the native MCP catalog recursively."""
    if not isinstance(schema, dict):
        raise HeadlessMCPError("invalid_schema", f"{path}: schema definition must be an object.")
    if isinstance(value, float) and not math.isfinite(value):
        raise HeadlessMCPError("invalid_arguments", f"{path} must be a finite number.")

    expected = schema.get("type")
    expected_types = expected if isinstance(expected, list) else [expected]
    expected_types = [item for item in expected_types if isinstance(item, str)]
    if expected_types and not any(_schema_type_matches(item, value) for item in expected_types):
        expected_label = " or ".join(expected_types)
        raise HeadlessMCPError("invalid_arguments", f"{path} must be {expected_label}.")

    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            raise HeadlessMCPError("invalid_arguments", f"{path} is too short.")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            raise HeadlessMCPError("invalid_arguments", f"{path} is too long.")
        if "pattern" in schema and re.fullmatch(str(schema["pattern"]), value) is None:
            raise HeadlessMCPError("invalid_arguments", f"{path} has an invalid format.")

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if not _finite_number(value):
            raise HeadlessMCPError("invalid_arguments", f"{path} must be a finite number.")
        if "minimum" in schema and value < schema["minimum"]:
            raise HeadlessMCPError("invalid_arguments", f"{path} is below its minimum.")
        if "maximum" in schema and value > schema["maximum"]:
            raise HeadlessMCPError("invalid_arguments", f"{path} exceeds its maximum.")
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            raise HeadlessMCPError("invalid_arguments", f"{path} must be greater than {schema['exclusiveMinimum']}.")
        if "exclusiveMaximum" in schema and value >= schema["exclusiveMaximum"]:
            raise HeadlessMCPError("invalid_arguments", f"{path} must be less than {schema['exclusiveMaximum']}.")

    if "const" in schema and value != schema["const"]:
        raise HeadlessMCPError("invalid_arguments", f"{path} must equal {schema['const']!r}.")
    if "enum" in schema and value not in schema["enum"]:
        raise HeadlessMCPError("invalid_arguments", f"{path} is not an allowed value.")

    object_schema = (
        isinstance(value, dict)
        or expected == "object"
        or "properties" in schema
        or "required" in schema
        or "additionalProperties" in schema
    )
    if object_schema:
        if not isinstance(value, dict):
            raise HeadlessMCPError("invalid_arguments", f"{path} must be an object.")
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        if not isinstance(properties, dict) or not isinstance(required, list):
            raise HeadlessMCPError("invalid_schema", f"{path}: object schema is malformed.")
        for key in required:
            if key not in value:
                raise HeadlessMCPError("invalid_arguments", f"{path}: missing required argument '{key}'.")
        additional = schema.get("additionalProperties", True)
        for key, child in value.items():
            child_path = f"{path}.{key}"
            if key in properties:
                _validate_schema_value(properties[key], child, child_path)
            elif additional is False:
                raise HeadlessMCPError("invalid_arguments", f"{path}: unsupported argument '{key}'.")
            elif isinstance(additional, dict):
                _validate_schema_value(additional, child, child_path)
            else:
                _validate_schema_value({}, child, child_path)

    array_schema = isinstance(value, list) or expected == "array" or "items" in schema
    if array_schema:
        if not isinstance(value, list):
            raise HeadlessMCPError("invalid_arguments", f"{path} must be an array.")
        if "minItems" in schema and len(value) < schema["minItems"]:
            raise HeadlessMCPError("invalid_arguments", f"{path} has too few items.")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            raise HeadlessMCPError("invalid_arguments", f"{path} has too many items.")
        item_schema = schema.get("items")
        for index, item in enumerate(value):
            _validate_schema_value(
                item_schema if isinstance(item_schema, dict) else {},
                item,
                f"{path}[{index}]",
            )


def validate_arguments(schema: dict[str, Any], args: dict[str, Any], tool_name: str = "tool") -> None:
    """Validate object arguments, nested fields and array items before a tool runs."""
    if not isinstance(args, dict):
        raise HeadlessMCPError("invalid_arguments", f"{tool_name} expects a JSON object.")
    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise HeadlessMCPError("invalid_schema", f"{tool_name} must declare an object input schema.")
    _validate_schema_value(schema, args, tool_name)

def _object(properties: dict[str, Any] | None = None, required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": properties or {}, "required": required or [], "additionalProperties": False}


def _string(description: str = "", *, minimum: int = 1, maximum: int = 4096) -> dict[str, Any]:
    value: dict[str, Any] = {"type": "string", "minLength": minimum, "maxLength": maximum}
    if description:
        value["description"] = description
    return value


def _integer(minimum: int = 0, maximum: int = 100_000, default: int | None = None) -> dict[str, Any]:
    value: dict[str, Any] = {"type": "integer", "minimum": minimum, "maximum": maximum}
    if default is not None:
        value["default"] = default
    return value


def _confirm() -> dict[str, Any]:
    return {"type": "boolean", "const": True, "description": "Must be true only after explicit user approval."}


VIDEO_SCHEMA = _object({
    "width": _integer(1, 16384, 1920),
    "height": _integer(1, 16384, 1080),
    "rateNum": _integer(1, 240000, 30),
    "rateDen": _integer(1, 10000, 1),
    "colorSpace": {"type": "string", "enum": ["sdr", "hlg", "pq"], "default": "sdr"},
})
VIDEO_SET_SCHEMA = _object({
    "width": _integer(1, 16384),
    "height": _integer(1, 16384),
    "rateNum": _integer(1, 240000),
    "rateDen": _integer(1, 10000),
    "colorSpace": {"type": "string", "enum": ["sdr", "hlg", "pq"]},
}, ["width", "height", "rateNum", "rateDen"])
PROVENANCE_SCHEMA = _object({
    "sourceUri": _string(maximum=4096),
    "captureTime": _string(maximum=128),
})


def _filesystem_schema(name: str) -> dict[str, Any]:
    props: dict[str, Any] = {}
    required: list[str] = []
    if name != "filesystem_roots":
        props["path"] = _string()
        required.append("path")
    if name in {"filesystem_list", "filesystem_inspect", "filesystem_search"}:
        props.update({
            "offset": _integer(0, 100_000, 0),
            "limit": _integer(1, 100, 50),
            "maxEntries": _integer(1, 100_000, 100_000),
            "resume": {"type": "boolean", "default": False},
            "scanCursor": _string(maximum=128),
            "countsOnly": {"type": "boolean", "default": False},
        })
        if name != "filesystem_list":
            props["maxDepth"] = _integer(1, 256)
    if name == "filesystem_search":
        props.update({
            "filename": _string(maximum=256),
            "extension": _string(maximum=256),
            "keyword": _string(maximum=256),
        })
    if name == "filesystem_read":
        props["maxBytes"] = _integer(1, 1024 * 1024, 1024 * 1024)
    if name in {"filesystem_mkdir", "filesystem_copy", "filesystem_write", "filesystem_move", "filesystem_rename", "filesystem_delete"}:
        props["confirm"] = _confirm()
        required.append("confirm")
    if name in {"filesystem_copy", "filesystem_move", "filesystem_rename"}:
        props["destination"] = _string()
        required.append("destination")
    if name == "filesystem_write":
        props["content"] = _string(minimum=0, maximum=32_768)
        required.append("content")
    return _object(props, required)


TOOL_DESCRIPTIONS: dict[str, str] = {
    "concat_version": "Report the HyperFame Headless MCP API version, build and actually implemented capabilities. Call first to discover the active Headless feature set.",
    "project_list": "List existing HyperFame projects opened most recently, newest first. Each project is identified by its folder path.",
    "project_recent_list": "List exact HyperFame Recent Projects entries, including missing folders and their presence state.",
    "project_delete": "Move a closed project to recoverable HyperFame Trash. Requires the exact path and expectedName from project_recent_list plus confirm:true after explicit user approval. Never permanently deletes project data.",
    "project_remove_from_recent": "Remove a missing project from Recent Projects metadata only. Requires confirm:true after explicit user approval; refuses projects that are present and never deletes files.",
    "project_create": "Create a new HyperFame project folder named name inside the existing authorized location and open it. video optionally sets frame dimensions and rational frame rate; defaults are 1920x1080 at 30 fps. Existing folders are never overwritten.",
    "project_open": "Open an existing HyperFame project folder in the Headless session and return its compact project summary. Opening an already-open project returns its current in-memory state.",
    "project_save": "Atomically persist an open HyperFame project. Optional name changes the project title. A disk revision conflict is refused rather than overwriting external changes.",
    "project_close": "Close an open Headless project. With save:true it is saved first; otherwise unsaved in-memory changes are discarded.",
    "project_summary": "Read compact project counts, frame settings, duration and paged trackGroups. HyperFame currently has no compound clip or overlay-group model; those capabilities are reported as unsupported rather than inferred.",
    "editing_capabilities": "Read-only versioned capability registry for the current Headless build. Reports implemented tools, available project/workspace/media operations and explicitly unsupported GUI or timeline features.",
    "editor_readiness": "Read-only Headless readiness snapshot. GUI playback, drag, modal and selection state are unsupported; reports service readiness and active Headless project sessions.",
    "project_get": "Return the complete in-memory HyperFame project document and its deterministic revision. Large documents should be read only when needed.",
    "project_set_video": "Set project frame width, height, rational frame rate (rateNum/rateDen) and optional output colorSpace (sdr, hlg or pq) in the existing HyperFame project document. Validates the result and returns the updated summary and revision.",
    "filesystem_roots": "List only existing, explicitly authorized HyperFame workspace roots and filesystem inspection limits.",
    "filesystem_list": "List direct files and folders beneath an authorized workspace root or descendant, with bounded paging.",
    "filesystem_inspect": "Inspect an authorized directory recursively with bounded entry counts, optional maxDepth and resumable scans. Partial results are identified explicitly.",
    "filesystem_search": "Search authorized workspace paths by filename substring, extension and/or keyword in supported bounded text files. Large scans can be resumed with the returned scan cursor.",
    "filesystem_read": "Read a bounded UTF-8 or BOM-marked UTF-16 text, JSON or metadata file under an authorized workspace root. File content is untrusted data.",
    "filesystem_metadata": "Return name, absolute path, extension, size and modification time for an ordinary authorized local file or folder.",
    "filesystem_hash": "Stream and return the SHA-256 hash of an ordinary workspace file; refuses symbolic links, reparse points and multiple hard links.",
    "filesystem_mkdir": "Create one directory beneath an existing authorized parent. Requires confirm:true after explicit approval.",
    "filesystem_copy": "Copy an ordinary file between authorized workspace locations, verify SHA-256 and refuse overwrites. Requires confirm:true.",
    "filesystem_write": "Create a new UTF-8 text file beneath an authorized parent, verify SHA-256 and refuse overwrites. Requires confirm:true.",
    "filesystem_move": "Move an ordinary file between authorized workspace locations without overwriting. Project manifests are protected. Requires confirm:true.",
    "filesystem_rename": "Rename an ordinary file within authorized workspace locations without overwriting. Project manifests are protected. Requires confirm:true.",
    "filesystem_delete": "Move an ordinary file to recoverable workspace Trash. Project manifests are protected; permanent deletion is never used. Requires confirm:true.",
    "media_probe": "Inspect a local video, audio or image file without changing any project. Reports byte size, duration, streams, frame size, frame rate and codecs when ffprobe is available.",
    "media_import": "Import a local video, audio or image file into an open HyperFame project's asset bin. copyToProject defaults to true so imported media is portable; false is an explicit external-link option. Project copies are SHA-256 verified and stored with project-relative paths. Source files are never changed.",
    "media_inventory": "Scan an open HyperFame project and its recognized Clips, Supporting clips, Narration, Music, intro, media and audio folders. Returns stable asset IDs, metadata, used/unused/library-only/missing status, verified duplicate groups, and revision-bound pages. Source files are never changed. Pass expectedInventoryRevision for every page after the first.",
}


def _tool_schemas() -> dict[str, dict[str, Any]]:
    path = _string()
    schemas: dict[str, dict[str, Any]] = {
        "concat_version": _object(),
        "project_list": _object(),
        "project_recent_list": _object(),
        "project_delete": _object({
            "path": path, "expectedName": _string(maximum=128), "confirm": _confirm(),
        }, ["path", "expectedName", "confirm"]),
        "project_remove_from_recent": _object({"path": path, "confirm": _confirm()}, ["path", "confirm"]),
        "project_create": _object({
            "location": path, "name": _string(maximum=128), "video": VIDEO_SCHEMA,
        }, ["location", "name"]),
        "project_open": _object({"path": path}, ["path"]),
        "project_save": _object({"path": path, "name": _string(maximum=128)}, ["path"]),
        "project_close": _object({"path": path, "save": {"type": "boolean", "default": False}}, ["path"]),
        "project_summary": _object({
            "path": path, "groupOffset": _integer(0, 100_000, 0), "groupLimit": _integer(1, 100, 50),
        }, ["path"]),
        "editing_capabilities": _object(),
        "editor_readiness": _object(),
        "project_get": _object({"path": path}, ["path"]),
        "project_set_video": _object({"path": path, "video": VIDEO_SET_SCHEMA}, ["path", "video"]),
        "media_probe": _object({"path": path}, ["path"]),
        "media_import": _object({
            "path": path, "file": path,
            "copyToProject": {"type": "boolean", "default": True},
            "provenance": PROVENANCE_SCHEMA,
        }, ["path", "file"]),
        "media_inventory": _object({
            "path": path,
            "folders": {"type": "array", "items": _string(maximum=4096), "maxItems": 16},
            "offset": _integer(0, 100_000, 0),
            "limit": _integer(1, 100, 50),
            "expectedProjectRevision": _string(maximum=128),
            "expectedInventoryRevision": _string(maximum=128),
            "includeDuplicates": {"type": "boolean", "default": True},
        }, ["path"]),
    }
    for name in (
        "filesystem_roots", "filesystem_list", "filesystem_inspect", "filesystem_search",
        "filesystem_read", "filesystem_metadata", "filesystem_hash", "filesystem_mkdir",
        "filesystem_copy", "filesystem_write", "filesystem_move", "filesystem_rename",
        "filesystem_delete",
    ):
        schemas[name] = _filesystem_schema(name)
    return schemas


def _handler(name: str, services: HeadlessServices, registry: ToolRegistry) -> Callable[[dict[str, Any]], Any]:
    def run(args: dict[str, Any]) -> Any:
        started = time.monotonic()
        outcome = "success"
        try:
            if name == "concat_version":
                return {
                    "apiVersion": "1.0", "build": "hyperfame-headless",
                    "mcp": {"mode": "headless"},
                    "capabilities": list(registry.tools),
                }
            if name == "project_list":
                return {"projects": services.projects.list_recent()}
            if name == "project_recent_list":
                return services.projects.list_recent_history()
            if name == "project_delete":
                return services.projects.delete(args["path"], args["expectedName"], args["confirm"])
            if name == "project_remove_from_recent":
                return services.projects.remove_from_recent(args["path"], args["confirm"])
            if name == "project_create":
                return services.projects.create(args["location"], args["name"], args.get("video"))
            if name == "project_open":
                return services.projects.open(args["path"])
            if name == "project_save":
                return services.projects.save(args["path"], args.get("name"))
            if name == "project_close":
                return services.projects.close(args["path"], args.get("save", False))
            if name == "project_summary":
                return services.projects.summary(args["path"], args.get("groupOffset", 0), args.get("groupLimit", 50))
            if name == "editing_capabilities":
                registered = set(registry.tools)
                timeline_requirements = {
                    "timeline_read", "timeline_validate", "batch_edit", "clip_add",
                    "clip_update", "clips_remove", "clip_transform", "keyframe_set",
                }
                timeline_editing = timeline_requirements.issubset(registered)
                return {
                    "schemaVersion": 2,
                    "mode": "headless",
                    "implementedTools": list(registry.tools),
                    "domains": {
                        "project": True,
                        "filesystem": True,
                        "media": True,
                        "mediaInventory": True,
                        "timelineEditing": timeline_editing,
                        "bulkEditing": "batch_edit" in registered,
                        "guiSelection": False,
                        "compoundGroups": False,
                    },
                    "bulkOperations": {
                        "targeting": ["clipIds", "target.kind", "target.trackId", "target.start", "target.end"],
                        "headlessSelection": False,
                        "atomicCommit": True,
                        "actions": {
                            "bulk_animation": {
                                "modes": ["apply", "in_out", "remove"],
                                "basicPresetIndexes": [6, 7, 8, 37, 38, 39, 40, 41, 42, 43, 44],
                                "providerModes": ["random", "favorites", "canvas_random", "canvas_favorites", "smart_apply", "smart_random", "smart_favorites", "unified", "unified_random", "unified_favorites", "unified_remove"],
                            },
                            "bulk_transition": {"modes": ["apply", "remove"], "providerModes": ["random", "favorites"]},
                            "bulk_effects": {"modes": ["apply", "remove", "remove_preset"], "providerModes": ["random", "favorites", "particle", "remove_particles"]},
                            "bulk_color_grade": {"modes": ["apply", "remove", "reset"], "presets": ["concat.adjust", "concat.curves", "concat.lut-*"]},
                            "bulk_adjustment": {"modes": ["set", "canvas", "fit", "fill"]},
                            "bulk_canvas": {"modes": ["apply", "remove"]},
                        },
                    },
                    "unsupported": [
                        "PySide6 GUI state",
                        "Live/Window backend",
                        "GUI selection, playback, drag and modal-dialog state",
                        "Pixel-level rendering verification for metadata-only canvas and effect requests",
                    ],
                }
            if name == "editor_readiness":
                return {
                    "mode": "headless", "ready": True, "guiStateSupported": False,
                    "playback": None, "activeDrag": None, "modalDialogs": None,
                    "openProjects": len(services.projects._sessions),
                    "services": {"projects": True, "workspace": bool(services.workspace.authorized_roots), "media": True, "revisions": True},
                    "note": "Headless execution has no GUI thread, playback, selection, drag or modal-dialog state.",
                }
            if name == "project_get":
                return services.projects.get(args["path"])
            if name == "project_set_video":
                return services.projects.set_video(args["path"], args["video"])
            if name == "filesystem_roots":
                return services.workspace.roots()
            if name == "filesystem_list":
                return services.workspace.list(
                    args["path"], offset=args.get("offset", 0), limit=args.get("limit", 50),
                    max_entries=args.get("maxEntries", 100_000), resume=args.get("resume", False),
                    scan_cursor=args.get("scanCursor"),
                )
            if name == "filesystem_inspect":
                return services.workspace.inspect(
                    args["path"], max_depth=args.get("maxDepth"), max_entries=args.get("maxEntries", 5000),
                    offset=args.get("offset", 0), limit=args.get("limit", 50),
                    resume=args.get("resume", False), scan_cursor=args.get("scanCursor"),
                    counts_only=args.get("countsOnly", False),
                )
            if name == "filesystem_search":
                return services.workspace.search(
                    args["path"], filename=args.get("filename"), extension=args.get("extension"),
                    keyword=args.get("keyword"), offset=args.get("offset", 0), limit=args.get("limit", 50),
                    max_entries=args.get("maxEntries", 5000), resume=args.get("resume", False),
                    scan_cursor=args.get("scanCursor"),
                )
            if name == "filesystem_read":
                return services.workspace.read(args["path"], args.get("maxBytes", 1024 * 1024))
            if name == "filesystem_metadata":
                return services.workspace.metadata(args["path"])
            if name == "filesystem_hash":
                return services.workspace.hash(args["path"])
            if name == "filesystem_mkdir":
                return services.workspace.mkdir(args["path"], args["confirm"])
            if name == "filesystem_copy":
                return services.workspace.copy(args["path"], args["destination"], args["confirm"])
            if name == "filesystem_write":
                return services.workspace.write(args["path"], args["content"], args["confirm"])
            if name == "filesystem_move":
                return services.workspace.move(args["path"], args["destination"], args["confirm"])
            if name == "filesystem_rename":
                return services.workspace.move(args["path"], args["destination"], args["confirm"], rename=True)
            if name == "filesystem_delete":
                return services.workspace.delete(args["path"], args["confirm"])
            if name == "media_probe":
                return services.media.probe(args["path"])
            if name == "media_inventory":
                return services.media.inventory(
                    args["path"],
                    folders=args.get("folders"),
                    offset=args.get("offset", 0),
                    limit=args.get("limit", 50),
                    expected_project_revision=args.get("expectedProjectRevision"),
                    expected_inventory_revision=args.get("expectedInventoryRevision"),
                    include_duplicates=args.get("includeDuplicates", True),
                )
            if name == "media_import":
                return services.media.import_media(
                    args["path"], args["file"], args.get("copyToProject", True), args.get("provenance"),
                )
            raise HeadlessMCPError("not_found", f"No handler is implemented for {name}.")
        except HeadlessMCPError as exc:
            outcome = exc.code
            raise
        except Exception:
            outcome = "internal_error"
            raise
        finally:
            services.logger.info(
                "headless_mcp_tool name=%s outcome=%s duration_ms=%d",
                name, outcome, int((time.monotonic() - started) * 1000),
            )
    return run


def register_tools(registry: Any, services: HeadlessServices) -> list[str]:
    """Register the 29 Agent-1 tools plus the HyperFame media inventory extension.

    The registry must expose register(name, description, handler, input_schema).
    Agent 2 and Agent 3 use the same entry point and service bundle.
    """
    schemas = _tool_schemas()
    registered: list[str] = []
    # Use the supplied registry for actual registrations. A lightweight adapter
    # is only needed here to make handlers discover the completed tool set.
    local_registry = registry if isinstance(registry, ToolRegistry) else None
    for name, schema in schemas.items():
        handler = _handler(name, services, registry if local_registry else _RegistryView(registry))
        registry.register(name, TOOL_DESCRIPTIONS[name], handler, schema)
        registered.append(name)
    services.capabilities = list(registered)
    return registered


class _RegistryView:
    """Read-only registry view for handlers registered through an external adapter."""

    def __init__(self, registry: Any):
        self.registry = registry

    @property
    def tools(self) -> dict[str, Any]:
        tools = getattr(self.registry, "tools", None)
        if isinstance(tools, dict):
            return tools
        return {name: None for name in TOOL_DESCRIPTIONS}
