"""Feature-gate and status reporting for the optional HyperFrames module."""

from __future__ import annotations

from dataclasses import dataclass

from hyperfame.core.settings import SettingsStore
from hyperfame.integrations.hyperframes.adapter import HyperFramesAdapter


@dataclass(frozen=True)
class HyperFramesStatus:
    enabled: bool
    installed: bool
    executable: str | None
    message: str


class HyperFramesFeature:
    """Keeps HyperFrames optional and isolated from the base application."""

    def __init__(self, settings: SettingsStore) -> None:
        self.settings = settings
        self.adapter = HyperFramesAdapter(
            str(settings.get("hyperframes.cli_path", "") or "")
        )

    def enabled(self) -> bool:
        return bool(self.settings.get("features.hyperframes_enabled", False))

    def set_enabled(self, enabled: bool) -> None:
        self.settings.set("features.hyperframes_enabled", bool(enabled))

    def status(self) -> HyperFramesStatus:
        executable = self.adapter.executable()
        enabled = self.enabled()
        if not enabled:
            return HyperFramesStatus(
                False,
                executable is not None,
                executable,
                "HyperFrames is disabled. The rest of HyperFame remains available.",
            )
        if executable is None:
            return HyperFramesStatus(
                True,
                False,
                None,
                "Enabled, but the official HyperFrames CLI is not installed or configured.",
            )
        return HyperFramesStatus(
            True,
            True,
            executable,
            "HyperFrames module enabled and CLI detected.",
        )
