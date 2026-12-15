"""Safe process adapter for the official HyperFrames CLI.

HyperFrames remains an upstream dependency. This module does not reimplement
its composition runtime, browser capture, encoding or audio pipeline.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Sequence


class HyperFramesUnavailable(RuntimeError):
    """Raised when the optional HyperFrames CLI is not installed."""


class HyperFramesAdapter:
    """Discover and prepare allow-listed HyperFrames CLI commands."""

    ALLOWED_COMMANDS = frozenset(
        {
            "add",
            "audio",
            "benchmark",
            "beats",
            "browser",
            "catalog",
            "check",
            "cloud",
            "cloudrun",
            "compositions",
            "doctor",
            "info",
            "init",
            "keyframes",
            "lambda",
            "lint",
            "normalize-audio",
            "preview",
            "render",
            "snapshot",
            "timeline",
            "transcribe",
            "tts",
        }
    )

    def __init__(self, configured_path: str | None = None) -> None:
        self.configured_path = configured_path or ""

    def executable(self) -> str | None:
        """Return the configured or PATH-discovered CLI executable."""
        candidates = [self.configured_path] if self.configured_path else []
        candidates.extend(("hyperframes", "hyperframes.cmd", "hyperframes.exe"))
        for candidate in candidates:
            if not candidate:
                continue
            candidate_path = Path(candidate).expanduser()
            if candidate_path.is_file():
                return str(candidate_path.resolve())
            located = shutil.which(candidate)
            if located:
                return located
        return None

    def is_available(self) -> bool:
        return self.executable() is not None

    def command(self, arguments: Sequence[str]) -> list[str]:
        """Build an argv list; never invoke a shell or accept arbitrary commands."""
        if not arguments:
            raise ValueError("A HyperFrames command is required.")
        command_name = str(arguments[0]).strip().lower()
        if command_name not in self.ALLOWED_COMMANDS:
            raise ValueError(f"Unsupported HyperFrames command: {command_name}")
        executable = self.executable()
        if executable is None:
            raise HyperFramesUnavailable(
                "HyperFrames CLI was not found. Install the official HyperFrames "
                "CLI or configure its executable path in HyperFame settings."
            )
        return [executable, command_name, *(str(item) for item in arguments[1:])]

    @staticmethod
    def project_directory(value: str | Path) -> Path:
        if not str(value).strip():
            raise ValueError("Choose a HyperFrames project folder first.")
        path = Path(value).expanduser().resolve()
        if not path.exists() or not path.is_dir():
            raise ValueError(f"HyperFrames project directory does not exist: {path}")
        return path

    def preview_command(self, project_dir: str | Path) -> tuple[list[str], Path]:
        project = self.project_directory(project_dir)
        return self.command(["preview"]), project

    def check_command(self, project_dir: str | Path) -> tuple[list[str], Path]:
        project = self.project_directory(project_dir)
        return self.command(["check"]), project

    def render_command(
        self, project_dir: str | Path, output_file: str | Path
    ) -> tuple[list[str], Path]:
        project = self.project_directory(project_dir)
        output = Path(output_file).expanduser().resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        return self.command(["render", "--output", str(output)]), project

    @staticmethod
    def process_environment() -> dict[str, str]:
        """Return a copy of the current environment for QProcess/subprocess use."""
        return dict(os.environ)
