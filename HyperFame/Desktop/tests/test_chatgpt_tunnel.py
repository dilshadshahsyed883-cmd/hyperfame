from __future__ import annotations

from hyperfame.core.settings import SettingsStore
from hyperfame.modules.ai_video_studio.services.chatgpt_tunnel import (
    build_mcp_command,
    build_tunnel_arguments,
    selected_saved_key,
    valid_tunnel_id,
    has_reusable_saved_profile,
)


def test_tunnel_id_validation():
    assert valid_tunnel_id("tunnel_6b1a9d3fbb8481919f55b61208a6f349")
    assert valid_tunnel_id("tunnel_test-123")
    assert not valid_tunnel_id("6b1a9d3f")
    assert not valid_tunnel_id("tunnel_")
    assert not valid_tunnel_id("tunnel_has spaces")
    assert not valid_tunnel_id("tunnel_" + ("x" * 129))


def test_saved_runtime_key_is_only_reused_for_matching_tunnel_id():
    profile = {"id": "tunnel_existing", "key": "saved-secret"}
    assert selected_saved_key("", "tunnel_existing", profile) == "saved-secret"
    assert selected_saved_key("", "tunnel_changed", profile) == ""
    assert selected_saved_key("new-secret", "tunnel_changed", profile) == "new-secret"


def test_auto_connect_requires_enabled_and_matching_saved_key():
    profile = {
        "binary": r"C:\\ConcatTunnel\\tunnel-client.exe",
        "id": "tunnel_saved123",
        "key": "saved-secret",
    }
    assert has_reusable_saved_profile(
        True, profile["binary"], "tunnel_saved123", profile
    )
    assert not has_reusable_saved_profile(
        False, profile["binary"], "tunnel_saved123", profile
    )
    assert not has_reusable_saved_profile(
        True, profile["binary"], "tunnel_other123", profile
    )
    assert not has_reusable_saved_profile(
        True, profile["binary"], "tunnel_saved123", {**profile, "key": ""}
    )


def test_mcp_command_quotes_and_escapes_windows_executable_path():
    command = build_mcp_command(r"C:\Program Files\Python\python.exe")
    assert command.startswith('"C:\\\\Program Files\\\\Python\\\\python.exe"')
    assert command.endswith(
        "-u -m hyperfame.modules.ai_video_studio.powershell_mcp.server"
    )


def test_mcp_command_rejects_unsafe_command_characters():
    import pytest

    with pytest.raises(ValueError):
        build_mcp_command(r"C:\Program Files\Python\bad$path\python.exe")
    with pytest.raises(ValueError):
        build_mcp_command('C:\\Python\\"bad.exe')


def test_tunnel_arguments_use_loopback_health_listener(tmp_path):
    args = build_tunnel_arguments(
        "tunnel_test123",
        '"python.exe" -u -m hyperfame.modules.ai_video_studio.powershell_mcp.server',
        tmp_path,
    )
    assert "--control-plane.tunnel-id" in args
    assert "tunnel_test123" in args
    assert "--health.listen-addr=127.0.0.1:0" in args
    assert "--mcp.stdio-failure-policy=restart" in args


def test_automation_tunnel_settings_persist_until_changed(tmp_path):
    path = tmp_path / "settings.json"
    first = SettingsStore(path)
    first.set("automation_control.tunnel_binary", r"C:\ConcatTunnel\tunnel-client.exe")
    first.set("automation_control.tunnel_id", "tunnel_saved123")
    first.set("automation_control.profile_initialized", True)

    reopened = SettingsStore(path)
    assert reopened.get("automation_control.tunnel_binary") == r"C:\ConcatTunnel\tunnel-client.exe"
    assert reopened.get("automation_control.tunnel_id") == "tunnel_saved123"
