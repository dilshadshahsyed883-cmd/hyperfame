from __future__ import annotations

from pathlib import Path

from hyperfame.modules.ai_video_studio.services import subprocess_utils


def test_windows_subprocesses_do_not_create_console_windows(monkeypatch):
    monkeypatch.setattr(subprocess_utils.os, "name", "nt")
    monkeypatch.setattr(
        subprocess_utils.subprocess,
        "CREATE_NO_WINDOW",
        0x08000000,
        raising=False,
    )

    assert subprocess_utils.hidden_subprocess_options() == {
        "creationflags": 0x08000000
    }


def test_non_windows_subprocess_options_remain_unchanged(monkeypatch):
    monkeypatch.setattr(subprocess_utils.os, "name", "posix")

    assert subprocess_utils.hidden_subprocess_options() == {}


def test_power_shell_entrypoints_use_shared_hidden_process_options():
    desktop_root = Path(__file__).resolve().parents[1]
    server = (
        desktop_root
        / "src/hyperfame/modules/ai_video_studio/powershell_mcp/server.py"
    ).read_text(encoding="utf-8")
    diagnostics = (
        desktop_root
        / "src/hyperfame/modules/ai_video_studio/services/powershell_mcp_control.py"
    ).read_text(encoding="utf-8")

    assert "**hidden_subprocess_options()," in server
    assert "**hidden_subprocess_options()," in diagnostics
