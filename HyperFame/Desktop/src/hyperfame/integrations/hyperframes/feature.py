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
        installed = self.adapter.is_available()
        enabled = self.enabled()
        if not enabled:
            return HyperFramesStatus(
                False,
                installed,
                executable,
                "HyperFrames is disabled. The rest of HyperFame remains available.",
            )
        if not installed:
            return HyperFramesStatus(
                True,
                False,
                executable,
                "Enabled, but the official HyperFrames CLI or its Node.js runtime is not installed or configured.",
            )
        return HyperFramesStatus(
            True,
            True,
            executable,
            "HyperFrames module enabled and CLI detected.",
        )
