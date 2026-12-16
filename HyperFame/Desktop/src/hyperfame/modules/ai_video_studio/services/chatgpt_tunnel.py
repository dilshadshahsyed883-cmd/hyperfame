from __future__ import annotations

import ctypes
import json
import os
from ctypes import wintypes
from pathlib import Path
from typing import Any

# Match the existing Concat/Scene Builder credential so an already-saved
# ChatGPT tunnel profile can be reused by HyperFame.
CREDENTIAL_TARGET = "app.concat.editor/ChatGPTTunnel"
MAX_CREDENTIAL_BLOB = 2560
CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2
TUNNEL_ID_PREFIX = "tunnel_"
MCP_MODULE = "hyperfame.modules.ai_video_studio.powershell_mcp.server"


class _FILETIME(ctypes.Structure):
    _fields_ = [
        ("dwLowDateTime", wintypes.DWORD),
        ("dwHighDateTime", wintypes.DWORD),
    ]


class _CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", _FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


def _credential_api():
    if os.name != "nt":
        raise OSError("ChatGPT tunnel credentials require Windows Credential Manager.")
    advapi32 = ctypes.WinDLL("Advapi32", use_last_error=True)
    advapi32.CredWriteW.argtypes = [ctypes.POINTER(_CREDENTIALW), wintypes.DWORD]
    advapi32.CredWriteW.restype = wintypes.BOOL
    advapi32.CredReadW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.POINTER(_CREDENTIALW)),
    ]
    advapi32.CredReadW.restype = wintypes.BOOL
    advapi32.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    advapi32.CredDeleteW.restype = wintypes.BOOL
    advapi32.CredFree.argtypes = [ctypes.c_void_p]
    advapi32.CredFree.restype = None
    return advapi32


def read_saved_profile() -> dict[str, Any] | None:
    """Read the persistent ChatGPT tunnel profile from Windows Credential Manager."""
    if os.name != "nt":
        return None
    api = _credential_api()
    credential_ptr = ctypes.POINTER(_CREDENTIALW)()
    if not api.CredReadW(CREDENTIAL_TARGET, CRED_TYPE_GENERIC, 0, ctypes.byref(credential_ptr)):
        error = ctypes.get_last_error()
        if error == 1168:  # ERROR_NOT_FOUND
            return None
        raise ctypes.WinError(error)
    try:
        credential = credential_ptr.contents
        size = int(credential.CredentialBlobSize)
        if not credential.CredentialBlob or size <= 0 or size > MAX_CREDENTIAL_BLOB:
            return None
        value = json.loads(ctypes.string_at(credential.CredentialBlob, size).decode("utf-8"))
        if not isinstance(value, dict):
            return None
        return {
            "binary": str(value.get("binary") or ""),
            "id": str(value.get("id") or ""),
            "key": str(value.get("key") or "") or None,
            "headless": bool(value.get("headless", False)),
        }
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError):
        return None
    finally:
        api.CredFree(ctypes.cast(credential_ptr, ctypes.c_void_p))


def write_saved_profile(binary: str, tunnel_id: str, api_key: str | None) -> None:
    """Persist the tunnel path, ID and optional API key as one Windows credential."""
    api = _credential_api()
    profile = {
        "binary": str(binary),
        "id": str(tunnel_id),
        "key": (api_key.strip() if api_key and api_key.strip() else None),
        "headless": False,
    }
    payload = bytearray(json.dumps(profile, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    if len(payload) > MAX_CREDENTIAL_BLOB:
        payload[:] = b"\x00" * len(payload)
        raise ValueError("ChatGPT connection profile exceeds the Windows Credential Manager size limit.")
    blob = ctypes.create_string_buffer(bytes(payload))
    target = ctypes.create_unicode_buffer(CREDENTIAL_TARGET)
    username = ctypes.create_unicode_buffer("ChatGPT")
    credential = _CREDENTIALW()
    credential.Flags = 0
    credential.Type = CRED_TYPE_GENERIC
    credential.TargetName = ctypes.cast(target, wintypes.LPWSTR)
    credential.Comment = None
    credential.LastWritten = _FILETIME()
    credential.CredentialBlobSize = len(payload)
    credential.CredentialBlob = ctypes.cast(blob, ctypes.POINTER(ctypes.c_ubyte))
    credential.Persist = CRED_PERSIST_LOCAL_MACHINE
    credential.AttributeCount = 0
    credential.Attributes = None
    credential.TargetAlias = None
    credential.UserName = ctypes.cast(username, wintypes.LPWSTR)
    try:
        if not api.CredWriteW(ctypes.byref(credential), 0):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        ctypes.memset(blob, 0, len(payload))
        payload[:] = b"\x00" * len(payload)


def delete_saved_profile() -> bool:
    """Delete the saved ChatGPT tunnel credential at the user's request."""
    if os.name != "nt":
        return False
    api = _credential_api()
    if api.CredDeleteW(CREDENTIAL_TARGET, CRED_TYPE_GENERIC, 0):
        return True
    error = ctypes.get_last_error()
    if error == 1168:
        return False
    raise ctypes.WinError(error)


def valid_tunnel_id(value: str) -> bool:
    tunnel_id = str(value or "").strip()
    suffix = tunnel_id.removeprefix(TUNNEL_ID_PREFIX)
    return (
        tunnel_id.startswith(TUNNEL_ID_PREFIX)
        and bool(suffix)
        and len(suffix) <= 128
        and all(character.isascii() and (character.isalnum() or character in "_-") for character in suffix)
    )


def selected_saved_key(entered: str, tunnel_id: str, saved_profile: dict[str, Any] | None) -> str:
    value = str(entered or "").strip()
    if value:
        return value
    if saved_profile and saved_profile.get("id") == str(tunnel_id).strip():
        return str(saved_profile.get("key") or "").strip()
    return ""



def has_reusable_saved_profile(
    enabled: bool,
    binary: str,
    tunnel_id: str,
    saved_profile: dict[str, Any] | None,
) -> bool:
    """Return whether startup may safely reuse the saved ChatGPT tunnel credential."""
    return bool(
        enabled
        and str(binary or "").strip()
        and valid_tunnel_id(tunnel_id)
        and isinstance(saved_profile, dict)
        and str(saved_profile.get("id") or "").strip() == str(tunnel_id).strip()
        and str(saved_profile.get("key") or "").strip()
    )

def build_mcp_command(python_executable: str) -> str:
    """Build the tunnel client's argv string without invoking a shell."""
    path = str(python_executable or "").strip()
    if not path or any(character in path for character in ('"', "\r", "\n", "\0", "$", chr(96))):
        raise ValueError("Python executable path contains unsupported command characters.")
    escaped_path = path.replace("\\", "\\\\")
    return f'"{escaped_path}" -u -m {MCP_MODULE}'


def build_tunnel_arguments(tunnel_id: str, mcp_command: str, runtime_dir: str | Path) -> list[str]:
    if not valid_tunnel_id(tunnel_id):
        raise ValueError("Enter a valid OpenAI tunnel ID (tunnel_...).")
    runtime = Path(runtime_dir)
    return [
        "run",
        "--config", str(runtime / "config.yaml"),
        "--control-plane.tunnel-id", tunnel_id.strip(),
        "--mcp.command", mcp_command,
        "--mcp.max-concurrent-requests=1",
        "--health.listen-addr=127.0.0.1:0",
        "--health.url-file", str(runtime / "health-url"),
        "--mcp.stdio-failure-policy=restart",
    ]
