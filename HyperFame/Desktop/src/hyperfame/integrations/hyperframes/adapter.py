"""Process adapter for the official, optional HyperFrames CLI.

The renderer, browser capture, composition runtime and encoding pipeline remain
owned by the upstream HyperFrames project. This adapter only discovers and
launches its supported CLI surface.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
import shutil
import signal
import subprocess
from typing import Sequence

from hyperfame.integrations.hyperframes.render_config import HyperFramesRenderConfig


class HyperFramesUnavailable(RuntimeError):
    """Raised when the optional HyperFrames CLI is not installed."""


class HyperFramesAdapter:
    """Discover the official CLI and build constrained process invocations."""

    ALLOWED_COMMANDS = frozenset({
        "add", "audio", "benchmark", "beats", "browser", "catalog", "check",
        "cloud", "cloudrun", "compositions", "doctor", "info", "init",
        "keyframes", "lambda", "lint", "media-treatment", "normalize-audio", "preview", "render",
        "snapshot", "timeline", "transcribe", "tts",
    })

    def __init__(self, configured_path: str | None = None) -> None:
        self.configured_path = configured_path or ""

    @staticmethod
    def _repository_root() -> Path:
        return Path(__file__).resolve().parents[4]

    @staticmethod
    def _managed_runtime() -> Path | None:
        local = os.environ.get("LOCALAPPDATA")
        return Path(local) / "HyperFame" / "runtime" if local else None

    def _node_executable(self) -> str | None:
        runtime = self._managed_runtime()
        if runtime:
            node = runtime / "node" / "node.exe"
            if node.is_file():
                return str(node)
        return shutil.which("node")

    def _managed_cli(self) -> Path | None:
        runtime = self._managed_runtime()
        if runtime is None:
            return None
        try:
            prefix = runtime / "hyperframes-cli"
            version = (prefix / "active.txt").read_text(encoding="ascii").strip()
            if not re.fullmatch(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?", version):
                return None
            cli = prefix / version / "node_modules" / "hyperframes" / "bin" / "hyperframes.mjs"
            return cli if cli.is_file() and self._node_executable() else None
        except (OSError, UnicodeError):
            return None

    def _local_upstream_cli(self) -> Path | None:
        script = self._repository_root() / "vendor" / "HyperFrames" / "packages" / "cli" / "bin" / "hyperframes.mjs"
        distribution = script.parent.parent / "dist" / "cli.js"
        if script.is_file() and distribution.is_file() and self._node_executable():
            return script
        return None

    def executable(self) -> str | None:
        """Return a configured CLI, PATH installation, or prepared submodule CLI."""
        if self.configured_path:
            configured = Path(self.configured_path).expanduser()
            if configured.is_file():
                return str(configured.resolve())
            located = shutil.which(self.configured_path)
            if located:
                return located
        managed = self._managed_cli()
        if managed:
            return str(managed)
        candidates = ("hyperframes", "hyperframes.cmd", "hyperframes.exe")
        for candidate in candidates:
            if not candidate:
                continue
            candidate_path = Path(candidate).expanduser()
            if candidate_path.is_file():
                return str(candidate_path.resolve())
            located = shutil.which(candidate)
            if located:
                return located
        local_cli = self._local_upstream_cli()
        return str(local_cli) if local_cli else None

    def is_available(self) -> bool:
        executable = self.executable()
        if executable and executable.lower().endswith(".mjs"):
            return self._node_executable() is not None
        return executable is not None

    def command(self, arguments: Sequence[str]) -> list[str]:
        """Build an argv vector for a known CLI command; never accept shell snippets."""
        if not arguments:
            raise ValueError("A HyperFrames command is required.")
        command_name = str(arguments[0]).strip().lower()
        if command_name not in self.ALLOWED_COMMANDS:
            raise ValueError(f"Unsupported HyperFrames command: {command_name}")
        executable = self.executable()
        if executable is None:
            raise HyperFramesUnavailable(
                "Official HyperFrames CLI was not found. Install HyperFrames or set "
                "the executable path in HyperFame settings. The upstream submodule "
                "can be initialized and built independently."
            )
        suffix = Path(executable).suffix.lower()
        values = [str(item) for item in arguments]
        if suffix == ".mjs":
            node = self._node_executable()
            if not node:
                raise HyperFramesUnavailable("Node.js is required to run the upstream HyperFrames CLI.")
            return [node, executable, *values]
        if suffix in {".cmd", ".bat"}:
            # Execute Windows npm shims through CALL. Passing a pre-quoted command
            # string to cmd.exe /s /c double-quotes the shim path and causes cmd.exe
            # to treat the quotes as part of the executable name on paths with spaces.
            # Keep argv separate so subprocess performs Windows argument quoting.
            if any(any(char in value for char in '&|<>^%!"\r\n') for value in [executable, *values]):
                raise ValueError("The CLI path or arguments contain characters unsupported by the Windows command shim.")
            shell = os.environ.get("COMSPEC", "cmd.exe")
            return [shell, "/d", "/c", "call", executable, *values]
        return [executable, *values]

    @staticmethod
    def project_directory(value: str | Path) -> Path:
        if not str(value).strip():
            raise ValueError("Choose or synchronize a HyperFrames project first.")
        path = Path(value).expanduser().resolve()
        if not path.exists() or not path.is_dir():
            raise ValueError(f"HyperFrames project directory does not exist: {path}")
        if not (path / "index.html").is_file():
            raise ValueError(f"HyperFrames project has no index.html composition: {path}")
        return path

    def preview_command(self, project_dir: str | Path) -> tuple[list[str], Path]:
        project = self.project_directory(project_dir)
        # --no-open keeps the official Studio server inside HyperFame's embedded browser.
        return self.command(["preview", "--foreground", "--no-open", "--json"]), project

    def check_command(self, project_dir: str | Path) -> tuple[list[str], Path]:
        project = self.project_directory(project_dir)
        return self.command(["check"]), project

    def render_command(
        self,
        project_dir: str | Path,
        output_file: str | Path,
        config: HyperFramesRenderConfig | None = None,
    ) -> tuple[list[str], Path]:
        project = self.project_directory(project_dir)
        output = Path(output_file).expanduser().resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        settings = config or HyperFramesRenderConfig()
        return self.command(settings.to_arguments(output)), project

    @staticmethod
    def process_environment() -> dict[str, str]:
        """Return an independent environment mapping for QProcess/subprocess use."""
        return {**os.environ, "HYPERFRAMES_NO_TELEMETRY": "1", "DO_NOT_TRACK": "1"}

    @staticmethod
    def stop_process_tree(process_id: int) -> None:
        """Stop a CLI process and its descendants without affecting other app jobs."""
        if process_id <= 0:
            return
        if os.name == "nt":
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(process_id), "/T", "/F"],
                    capture_output=True, text=True, timeout=8, check=False,
                )
            except subprocess.TimeoutExpired:
                pass
            return
        try:
            os.kill(process_id, signal.SIGTERM)
        except ProcessLookupError:
            pass
