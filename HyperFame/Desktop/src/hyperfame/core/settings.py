"""Small, dependency-free JSON settings store for HyperFame Studio."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def application_data_dir() -> Path:
    """Return the per-user HyperFame configuration directory."""
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    path = base / "HyperFame"
    path.mkdir(parents=True, exist_ok=True)
    return path


class SettingsStore:
    """Read and write application settings without requiring a database."""

    DEFAULTS: dict[str, Any] = {
        "features": {
            "hyperframes_enabled": False,
        },
        "projects": {
            "last_project": "",
            "recent": [],
        },
        "automation_control": {
            "enabled": False,
            "tunnel_binary": "",
            "tunnel_id": "",
            "profile_initialized": False,
        },
        "hyperframes": {
            "cli_path": "",
            "last_project": "",
        },
    }

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (application_data_dir() / "settings.json")
        self._data = self._load()

    def _load(self) -> dict[str, Any]:
        data = json.loads(json.dumps(self.DEFAULTS))
        # A fresh advanced install is ready by default; explicit saved preferences win.
        local = os.environ.get("LOCALAPPDATA")
        if local and not self.path.exists():
            marker = Path(local) / "HyperFame" / "runtime" / "hyperframes-cli" / "active.txt"
            if marker.is_file():
                data["features"]["hyperframes_enabled"] = True
        try:
            stored = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return data
        if isinstance(stored, dict):
            for key, value in stored.items():
                if isinstance(value, dict) and isinstance(data.get(key), dict):
                    data[key].update(value)
                else:
                    data[key] = value
        return data

    def get(self, key: str, default: Any = None) -> Any:
        current: Any = self._data
        for part in key.split("."):
            if not isinstance(current, dict) or part not in current:
                return default
            current = current[part]
        return current

    def set(self, key: str, value: Any) -> None:
        parts = key.split(".")
        current = self._data
        for part in parts[:-1]:
            child = current.get(part)
            if not isinstance(child, dict):
                child = {}
                current[part] = child
            current = child
        current[parts[-1]] = value
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps(self._data, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        temporary.replace(self.path)
