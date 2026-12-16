"""Adapter to the pinned upstream Concat headless MCP renderer.

This module does not implement rendering. It stages the current HyperFame
project as a native concat.json document and proxies the original Concat MCP
tools to the upstream concat-mcp executable.
"""
from __future__ import annotations

import atexit
import hashlib
import json
import os
from pathlib import Path
import queue
import shlex
import shutil
import subprocess
import sys
import threading
import time
from typing import Any
from uuid import uuid4

from .catalog import NATIVE_EXPORT_PREVIEW_TOOL_NAMES
from .context import project_context, resolve_path


class NativeConcatUnavailable(RuntimeError):
    """The pinned native Concat MCP executable is not available."""


class _ConcatMCPProcess:
    """Small synchronous MCP stdio client; calls are serialized per process."""

    def __init__(self, command: list[str], *, cwd: Path, roots: list[Path]) -> None:
        env = os.environ.copy()
        env["CONCAT_MCP_ROOTS"] = os.pathsep.join(str(path) for path in roots)
        executable = Path(shutil.which(command[0]) or command[0]).expanduser()
        if executable.is_file():
            binary_dir = str(executable.resolve().parent)
            loader_key = "PATH" if os.name == "nt" else (
                "DYLD_LIBRARY_PATH" if sys.platform == "darwin" else "LD_LIBRARY_PATH"
            )
            env[loader_key] = os.pathsep.join(
                item for item in (binary_dir, env.get(loader_key, "")) if item
            )
        self.process = subprocess.Popen(
            command,
            cwd=str(cwd),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        self._responses: queue.Queue[Any] = queue.Queue()
        self._lock = threading.RLock()
        self._next_id = 0
        self._reader = threading.Thread(
            target=self._read_stdout,
            name="hyperfame-concat-mcp-reader",
            daemon=True,
        )
        self._reader.start()
        try:
            self._rpc(
                "initialize",
                {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "HyperFame", "version": "1"},
                },
                timeout=30,
            )
            self._notify("notifications/initialized", {})
        except Exception:
            self.close()
            raise

    @property
    def alive(self) -> bool:
        return self.process.poll() is None

    def _read_stdout(self) -> None:
        stream = self.process.stdout
        if stream is None:
            self._responses.put(EOFError("Concat MCP stdout is unavailable."))
            return
        try:
            for line in stream:
                if not line.strip():
                    continue
                try:
                    message = json.loads(line)
                except json.JSONDecodeError as exc:
                    self._responses.put(RuntimeError(
                        f"Original Concat MCP emitted invalid JSON-RPC: {exc}"
                    ))
                    continue
                if isinstance(message, dict) and "id" in message:
                    self._responses.put(message)
                # Progress notifications are intentionally consumed here.
        finally:
            self._responses.put(EOFError("Original Concat MCP process exited."))

    def _notify(self, method: str, params: dict[str, Any]) -> None:
        if not self.alive or self.process.stdin is None:
            raise NativeConcatUnavailable("Original Concat MCP process is not running.")
        self.process.stdin.write(json.dumps({
            "jsonrpc": "2.0", "method": method, "params": params,
        }, separators=(",", ":")) + "\n")
        self.process.stdin.flush()

    def _rpc(self, method: str, params: dict[str, Any], *, timeout: float = 60) -> dict[str, Any]:
        with self._lock:
            if not self.alive or self.process.stdin is None:
                raise NativeConcatUnavailable("Original Concat MCP process is not running.")
            self._next_id += 1
            request_id = self._next_id
            self.process.stdin.write(json.dumps({
                "jsonrpc": "2.0",
                "id": request_id,
                "method": method,
                "params": params,
            }, separators=(",", ":")) + "\n")
            self.process.stdin.flush()
            deadline = time.monotonic() + timeout
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"Timed out waiting for original Concat MCP method {method}.")
                try:
                    message = self._responses.get(timeout=remaining)
                except queue.Empty as exc:
                    raise TimeoutError(
                        f"Timed out waiting for original Concat MCP method {method}."
                    ) from exc
                if isinstance(message, BaseException):
                    raise NativeConcatUnavailable(str(message))
                if message.get("id") != request_id:
                    continue
                if "error" in message:
                    error = message["error"]
                    raise RuntimeError(
                        f"Original Concat MCP {method} failed: "
                        f"{error.get('message', error)}"
                    )
                result = message.get("result")
                if not isinstance(result, dict):
                    raise RuntimeError(f"Original Concat MCP {method} returned no result object.")
                return result

    def call_tool(self, name: str, arguments: dict[str, Any], *, timeout: float = 180) -> dict[str, Any]:
        response = self._rpc(
            "tools/call",
            {"name": name, "arguments": arguments},
            timeout=timeout,
        )
        if response.get("isError") is True:
            details = " ".join(
                str(block.get("text", "")) for block in response.get("content", [])
                if isinstance(block, dict)
            ).strip()
            raise RuntimeError(details or f"Original Concat tool {name} failed.")
        structured = response.get("structuredContent")
        result = dict(structured) if isinstance(structured, dict) else {}
        result["content"] = response.get("content", [])
        result["success"] = True
        return result

    def close(self) -> None:
        process = getattr(self, "process", None)
        if process is None or process.poll() is not None:
            return
        try:
            if process.stdin is not None:
                process.stdin.close()
        except OSError:
            pass
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)


class NativeConcatMCPProvider:
    """Expose the original Concat export/preview tools through HyperFame MCP."""

    tool_names = NATIVE_EXPORT_PREVIEW_TOOL_NAMES
    MAX_SESSIONS = 8

    def __init__(self, services: Any = None) -> None:
        self.services = services
        self._lock = threading.RLock()
        self._instance_id = uuid4().hex[:12]
        self._sessions: dict[tuple[str, str, tuple[str, ...]], dict[str, Any]] = {}
        self._job_sessions: dict[str, tuple[str, str, tuple[str, ...]]] = {}
        self._custom_command = self._configured_command()
        self._source_root = self._find_source_root()
        self._binary = self._find_binary()
        build_opt_in = os.environ.get("HYPERFAME_BUILD_CONCAT_MCP", "").strip().lower() in {
            "1", "true", "yes",
        }
        self._available = bool(
            self._custom_command
            or self._binary
            or (build_opt_in and self._source_root and shutil.which("cargo"))
        )
        atexit.register(self.close)

    @property
    def available(self) -> bool:
        return self._available

    def supports_tool(self, name: str) -> bool:
        return name in self.tool_names and self.available

    def _configured_command(self) -> list[str] | None:
        value = self.services.get("concat_mcp_command") if isinstance(self.services, dict) else getattr(
            self.services, "concat_mcp_command", None
        )
        if not value:
            return None
        if isinstance(value, str):
            return shlex.split(value, posix=(os.name != "nt"))
        if isinstance(value, (list, tuple)) and value:
            return [str(part) for part in value]
        raise ValueError("concat_mcp_command must be a command string or a non-empty argument list.")

    @staticmethod
    def _find_source_root() -> Path | None:
        configured = os.environ.get("HYPERFAME_SCENE_BUILDER_UPSTREAM")
        candidates = [Path(configured).expanduser()] if configured else []
        try:
            repository_root = Path(__file__).resolve().parents[6]
            candidates.append(repository_root / "Source" / "Scene-Builder" / "upstream" / "src")
        except IndexError:
            pass
        for candidate in candidates:
            if (candidate / "Cargo.toml").is_file() and (
                candidate / "crates" / "concat-mcp" / "Cargo.toml"
            ).is_file():
                return candidate.resolve()
        return None

    def _find_binary(self) -> Path | None:
        configured = os.environ.get("HYPERFAME_CONCAT_MCP_EXECUTABLE")
        candidates = [Path(configured).expanduser()] if configured else []
        if self.services is not None:
            value = self.services.get("concat_mcp_executable") if isinstance(self.services, dict) else getattr(
                self.services, "concat_mcp_executable", None
            )
            if value:
                candidates.append(Path(str(value)).expanduser())
        try:
            desktop = Path(__file__).resolve().parents[4]
            candidates.extend([
                desktop / "bin" / ("concat-mcp.exe" if os.name == "nt" else "concat-mcp"),
                desktop / "vendor" / "bin" / ("concat-mcp.exe" if os.name == "nt" else "concat-mcp"),
            ])
        except IndexError:
            pass
        if self._source_root:
            suffix = ".exe" if os.name == "nt" else ""
            candidates.extend([
                self._source_root / "target" / "release" / f"concat-mcp{suffix}",
                self._source_root / "target" / "debug" / f"concat-mcp{suffix}",
            ])
        located = shutil.which("concat-mcp")
        if located:
            candidates.append(Path(located))
        for candidate in candidates:
            try:
                if candidate.is_file():
                    return candidate.resolve()
            except OSError:
                continue
        return None

    def _command(self) -> tuple[list[str], Path]:
        if self._custom_command:
            cwd = self._source_root or Path.cwd()
            return list(self._custom_command), cwd
        binary = self._find_binary()
        if binary is None:
            build_opt_in = os.environ.get("HYPERFAME_BUILD_CONCAT_MCP", "").strip().lower() in {
                "1", "true", "yes",
            }
            if not self._source_root or not shutil.which("cargo") or not build_opt_in:
                raise NativeConcatUnavailable(
                    "The original Concat MCP executable is not installed. Run "
                    "HyperFame/Desktop/scripts/build_concat_mcp.py and restart the Headless server, "
                    "or explicitly set HYPERFAME_BUILD_CONCAT_MCP=1 to allow a first-use source build."
                )
            build_env = os.environ.copy()
            build_env.setdefault("CARGO_BUILD_JOBS", "1")
            build_env.setdefault("CARGO_INCREMENTAL", "0")
            try:
                completed = subprocess.run(
                    ["cargo", "build", "--locked", "--release", "-p", "concat-mcp", "--bin", "concat-mcp"],
                    cwd=str(self._source_root),
                    env=build_env,
                    capture_output=True,
                    text=True,
                    timeout=1800,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise NativeConcatUnavailable("Building the pinned native Concat MCP exceeded 30 minutes.") from exc
            if completed.returncode != 0:
                detail = (completed.stderr or completed.stdout or "Cargo build failed.")[-5000:]
                raise NativeConcatUnavailable(f"Unable to build original concat-mcp:\n{detail}")
            binary = self._find_binary()
            if binary is None:
                raise NativeConcatUnavailable("Cargo succeeded but concat-mcp was not found in its target directory.")
            self._binary = binary
        return [str(binary), "headless"], self._source_root or binary.parent

    def _stage_project(
        self, root: Path, project: dict[str, Any], revision: str, allowed_roots: list[Path]
    ) -> Path:
        from hyperfame.modules.c_builder.concat_bridge import export_concat_document

        roots_key = os.pathsep.join(str(item) for item in allowed_roots)
        token = hashlib.sha256(
            f"{root}\0{revision}\0{roots_key}\0{self._instance_id}".encode("utf-8")
        ).hexdigest()[:24]
        stage = root / ".hyperfame" / "native-concat" / token
        stage = resolve_path(stage, self.services, allow_missing=True)
        stage.mkdir(parents=True, exist_ok=True)
        manifest = export_concat_document(project, stage / "concat.json")
        document = json.loads(manifest.read_text(encoding="utf-8"))
        media = document.get("media", [])
        if not isinstance(media, list):
            raise ValueError("The native Concat bridge did not produce a media array.")
        for item in media:
            if not isinstance(item, dict):
                raise ValueError("The native Concat bridge produced an invalid media entry.")
            raw = str(item.get("path") or "").strip()
            if not raw:
                raise FileNotFoundError(f"Native Concat media {item.get('id')!r} has no source path.")
            candidate = Path(raw).expanduser()
            if not candidate.is_absolute():
                candidate = root / candidate
            resolved = resolve_path(candidate, self.services, allow_missing=False)
            if not resolved.is_file():
                raise FileNotFoundError(f"Native Concat media file does not exist: {resolved}")
            item["path"] = str(resolved)
        temporary = manifest.with_name("concat.json.tmp")
        temporary.write_text(
            json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, manifest)
        return stage

    def _session_for(
        self, path: str | Path, extra_roots: list[Path] | None = None
    ) -> tuple[dict[str, Any], Path, dict[str, Any], str]:
        root, project, revision = project_context(path, self.services)
        root = Path(root).resolve()
        allowed_roots = [root]
        for extra in extra_roots or []:
            resolved = resolve_path(extra, self.services, allow_missing=False)
            if resolved not in allowed_roots:
                allowed_roots.append(resolved)
        key = (str(root), str(revision), tuple(str(item) for item in allowed_roots))
        with self._lock:
            current = self._sessions.get(key)
            if current and current["process"].alive:
                return current, root, project, str(revision)
            if current:
                self._sessions.pop(key, None)
                for job, owner in list(self._job_sessions.items()):
                    if owner == key:
                        self._job_sessions.pop(job, None)
                shutil.rmtree(current["stage"], ignore_errors=True)
            stage = self._stage_project(root, project, str(revision), allowed_roots)
            command, cwd = self._command()
            process = _ConcatMCPProcess(command, cwd=cwd, roots=allowed_roots)
            try:
                process.call_tool("project_open", {"path": str(stage)}, timeout=60)
            except Exception:
                process.close()
                raise
            current = {
                "process": process,
                "stage": stage,
                "root": root,
                "revision": str(revision),
                "active_jobs": set(),
                "key": key,
            }
            self._sessions[key] = current
            self._trim_sessions()
            return current, root, project, str(revision)

    def _trim_sessions(self) -> None:
        if len(self._sessions) <= self.MAX_SESSIONS:
            return
        for key, session in list(self._sessions.items()):
            if len(self._sessions) <= self.MAX_SESSIONS:
                break
            if session["active_jobs"]:
                continue
            session["process"].close()
            shutil.rmtree(session["stage"], ignore_errors=True)
            self._sessions.pop(key, None)
            for job, owner in list(self._job_sessions.items()):
                if owner == key:
                    self._job_sessions.pop(job, None)

    @staticmethod
    def _image_count(result: dict[str, Any]) -> int:
        return sum(
            1 for block in result.get("content", [])
            if isinstance(block, dict) and block.get("type") == "image"
        )

    def _media_visual_previews(self, arguments: dict[str, Any]) -> dict[str, Any]:
        paths = arguments.get("paths")
        if not isinstance(paths, list) or not paths:
            raise ValueError("media_visual_previews requires one or more exact media paths.")
        resolved_paths: list[str] = []
        roots: list[Path] = []
        for raw in paths:
            target = resolve_path(str(raw), self.services, allow_missing=False)
            if not target.is_file():
                raise FileNotFoundError(f"Media preview source does not exist: {target}")
            resolved_paths.append(str(target))
            if target.parent not in roots:
                roots.append(target.parent)
        command, cwd = self._command()
        process = _ConcatMCPProcess(command, cwd=cwd, roots=roots)
        try:
            result = process.call_tool(
                "media_visual_previews",
                {
                    "paths": resolved_paths,
                    "framesPerVideo": int(arguments.get("maxFrames", 6)),
                    "height": 160,
                },
                timeout=300,
            )
            result["verified"] = (
                result.get("complete") is True
                and self._image_count(result) >= len(resolved_paths)
            )
            result["verifiedPreviewCount"] = self._image_count(result)
            return result
        finally:
            process.close()

    @staticmethod
    def _output_path(root: Path, value: Any, services: Any) -> Path:
        if not value:
            raise ValueError("A destination output path is required.")
        candidate = Path(str(value)).expanduser()
        if not candidate.is_absolute():
            candidate = root / candidate
        target = resolve_path(candidate, services, allow_missing=True)
        if target.exists() or target.is_symlink():
            raise FileExistsError(f"Refusing to overwrite an existing output: {target}")
        if not target.parent.is_dir():
            raise FileNotFoundError(f"Output directory does not exist: {target.parent}")
        return target

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name not in self.tool_names:
            raise ValueError(f"Unsupported native Concat tool: {name}")
        args = dict(arguments or {})
        if name == "media_visual_previews":
            return self._media_visual_previews(args)

        job_key = str(args.get("job") or args.get("sourceJob") or "")
        session = None
        session_key = self._job_sessions.get(job_key) if job_key else None
        if session_key:
            session = self._sessions.get(session_key)
            if session is None or not session["process"].alive:
                raise NativeConcatUnavailable(
                    "The original Concat job-owner process exited; this job cannot be recovered."
                )
        native_args = dict(args)
        if session is None:
            if not args.get("path"):
                raise ValueError(f"{name} needs a project path or a job created by this MCP process.")
            extra_roots: list[Path] = []
            if name in {"export_start", "preview_frame"} and args.get("output"):
                project_root, _project, _revision = project_context(str(args["path"]), self.services)
                target = self._output_path(Path(project_root), args["output"], self.services)
                native_args["output"] = str(target)
                extra_roots.append(target.parent)
            session, root, _project, _revision = self._session_for(
                str(args["path"]), extra_roots=extra_roots
            )
            session_key = session["key"]
        else:
            root = Path(session["root"])
            session_key = session["key"]

        native_args["path"] = str(session["stage"])

        if name in {"export_status", "export_wait", "export_cancel"}:
            native_args.pop("path", None)
        if name == "preview_frames_resume":
            native_args["job"] = str(native_args.pop("sourceJob"))
        if name in {"preview_frames", "preview_frames_start"}:
            width = native_args.pop("width", None)
            height = native_args.pop("height", None)
            if width is not None or height is not None:
                native_args["maxSide"] = max(int(width or 0), int(height or 0))
        if name == "media_visual_previews":
            native_args["framesPerVideo"] = int(native_args.pop("maxFrames", 6))
        if name == "preview_frame":
            width, height = native_args.get("width"), native_args.get("height")
            if (width is None) != (height is None):
                raise ValueError("preview_frame width and height must be supplied together.")

        timeout = 300 if name == "preview_frames" else 180
        if name == "export_wait":
            timeout = min(610, max(10, int(native_args.get("timeoutSeconds", 60)) + 10))
        result = session["process"].call_tool(name, native_args, timeout=timeout)

        if name in {"export_start", "preview_frames_start", "preview_frames_resume"}:
            job = str(result.get("job") or result.get("jobId") or result.get("id") or "")
            if not job:
                raise RuntimeError(f"Original Concat {name} did not return a job identifier.")
            self._job_sessions[job] = session_key
            session["active_jobs"].add(job)

        if name in {"export_status", "export_wait", "preview_frames_status"}:
            state = str(result.get("state") or "").casefold()
            if state in {"done", "completed", "cancelled", "canceled", "failed"}:
                job = str(result.get("job") or args.get("job") or "")
                session["active_jobs"].discard(job)

        if name == "preview_frame":
            if result.get("path"):
                target = Path(str(result["path"]))
                result["verified"] = target.is_file() and target.stat().st_size > 0
            else:
                result["verified"] = self._image_count(result) > 0
        elif name in {"preview_frames", "preview_frames_status"}:
            images = self._image_count(result)
            expected = int(
                result.get("selectedCount")
                or result.get("totalFrames")
                or result.get("completedCount")
                or 0
            )
            complete = result.get("complete") is True or result.get("batchComplete") is True
            result["verified"] = images > 0 and (complete or (expected > 0 and images >= expected))
            result["verifiedFrameCount"] = images

        if name in {"export_cancel", "preview_frames_cancel"}:
            job = str(args.get("job") or "")
            if name == "export_cancel":
                status = session["process"].call_tool("export_status", {"job": job}, timeout=30)
            else:
                status = session["process"].call_tool(
                    "preview_frames_status",
                    {"path": str(session["stage"]), "job": job, "includeFrames": False},
                    timeout=30,
                )
            status["cancelRequested"] = True
            status["cancellationConfirmed"] = str(status.get("state", "")).casefold() in {
                "cancelled", "canceled"
            }
            if status["cancellationConfirmed"]:
                session["active_jobs"].discard(job)
            return status
        return result

    def close(self) -> None:
        with self._lock:
            for session in self._sessions.values():
                session["process"].close()
                shutil.rmtree(session["stage"], ignore_errors=True)
            self._sessions.clear()
            self._job_sessions.clear()


def ensure_native_provider(services: Any) -> NativeConcatMCPProvider | None:
    """Attach the pinned native provider when its binary or build toolchain exists."""
    if isinstance(services, dict):
        if services.get("disable_auto_concat_provider") is True:
            return None
        providers = services.setdefault("providers", {})
    else:
        providers = getattr(services, "providers", None)
        if providers is None and services is not None:
            providers = {}
            try:
                setattr(services, "providers", providers)
            except (AttributeError, TypeError):
                return None
    if not isinstance(providers, dict):
        return None
    existing = providers.get("export_preview") or providers.get("headless_export_preview")
    if existing is not None:
        return existing if getattr(existing, "available", True) else None
    provider = NativeConcatMCPProvider(services)
    if not provider.available:
        return None
    providers["export_preview"] = provider
    return provider
