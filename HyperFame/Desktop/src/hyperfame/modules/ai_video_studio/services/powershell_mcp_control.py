from __future__ import annotations

import ctypes
import json
import os
import shutil
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path

from .subprocess_utils import hidden_subprocess_options

APPDATA = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
LOCALAPPDATA = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
SECRET_PATH = APPDATA / "powershell-mcp" / "secrets" / "control-plane-api-key.dpapi"
TUNNEL_PROFILE_DIR = APPDATA / "tunnel-client"
CONFIG_PATH = Path.home() / ".codex" / "config.toml"
DASHBOARD_URL = "http://127.0.0.1:8080/ui"
MCP_MODULE = "hyperfame.modules.ai_video_studio.powershell_mcp.server"


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi_transform(data: bytes, protect: bool) -> bytes:
    if os.name != "nt":
        raise OSError("Windows DPAPI is available only on Windows.")
    crypt32 = ctypes.WinDLL("Crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("Kernel32", use_last_error=True)
    input_buffer = ctypes.create_string_buffer(data, len(data))
    input_blob = _DATA_BLOB(len(data), ctypes.cast(input_buffer, ctypes.POINTER(ctypes.c_ubyte)))
    output_blob = _DATA_BLOB()
    description = wintypes.LPWSTR()
    if protect:
        fn = crypt32.CryptProtectData
        fn.argtypes = [ctypes.POINTER(_DATA_BLOB), wintypes.LPCWSTR, ctypes.POINTER(_DATA_BLOB),
                       wintypes.LPVOID, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(_DATA_BLOB)]
        fn.restype = wintypes.BOOL
        ok = fn(ctypes.byref(input_blob), "PowerShell MCP Runtime API Key", None,
                None, None, 0x1, ctypes.byref(output_blob))
    else:
        fn = crypt32.CryptUnprotectData
        fn.argtypes = [ctypes.POINTER(_DATA_BLOB), ctypes.POINTER(wintypes.LPWSTR), ctypes.POINTER(_DATA_BLOB),
                       wintypes.LPVOID, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(_DATA_BLOB)]
        fn.restype = wintypes.BOOL
        ok = fn(ctypes.byref(input_blob), ctypes.byref(description), None,
                None, None, 0x1, ctypes.byref(output_blob))
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(output_blob.pbData, output_blob.cbData)
    finally:
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        if output_blob.pbData:
            kernel32.LocalFree(ctypes.cast(output_blob.pbData, ctypes.c_void_p))
        if description:
            kernel32.LocalFree(ctypes.cast(description, ctypes.c_void_p))


def save_api_key_encrypted(api_key: str) -> None:
    encrypted = _dpapi_transform(api_key.encode("utf-8"), protect=True)
    SECRET_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp_path = SECRET_PATH.with_suffix(".tmp")
    temp_path.write_bytes(encrypted)
    os.replace(temp_path, SECRET_PATH)


def load_api_key_encrypted() -> str:
    return _dpapi_transform(SECRET_PATH.read_bytes(), protect=False).decode("utf-8")


def forget_saved_api_key() -> bool:
    if SECRET_PATH.exists():
        SECRET_PATH.unlink()
        return True
    return False


def saved_api_key_exists() -> bool:
    return SECRET_PATH.is_file()


def resolve_runtime_api_key(entered: str = "", remember: bool = True) -> str:
    value = entered.strip()
    if value:
        if remember:
            save_api_key_encrypted(value)
        return value
    if remember and saved_api_key_exists():
        return load_api_key_encrypted()
    return os.environ.get("CONTROL_PLANE_API_KEY", "").strip()


def detect_tunnel_client() -> str:
    managed = LOCALAPPDATA / "ConcatTunnel" / "v0.0.21" / "tunnel-client.exe"
    if managed.is_file() and not managed.is_symlink():
        return str(managed)
    candidates = list((LOCALAPPDATA / "ConcatTunnel").glob("*/tunnel-client.exe"))
    candidates.extend((LOCALAPPDATA / "ConcatTunnel").glob("tunnel-client.exe"))
    candidates = [p for p in candidates if p.is_file() and not p.is_symlink()]
    if candidates:
        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return str(candidates[0])
    return shutil.which("tunnel-client") or ""


def profile_path(profile_name: str) -> Path:
    name = profile_name.strip()
    allowed = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
    if not name or any(ch not in allowed for ch in name):
        raise ValueError("Profile name may contain only letters, numbers, underscores and hyphens.")
    return TUNNEL_PROFILE_DIR / f"{name}.yaml"


def python_package_root(core_dir: str | Path) -> Path:
    """Resolve the src directory that contains the importable hyperfame package."""
    start = Path(core_dir).expanduser().resolve()
    for candidate in (start, *start.parents):
        if (candidate / "hyperfame" / "modules").is_dir():
            return candidate
    raise FileNotFoundError(f"Could not locate the HyperFame src package above: {start}")


def make_server_block(name: str, python: str, cwd: str) -> str:
    safe_name = "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in name.strip())
    if not safe_name:
        raise ValueError("Server name cannot be empty.")
    return (
        f"[mcp_servers.{safe_name}]\n"
        f"command = {json.dumps(python, ensure_ascii=False)}\n"
        f'args = ["-u", "-m", {json.dumps(MCP_MODULE)}]\n'
        f"cwd = {json.dumps(cwd, ensure_ascii=False)}\n"
        "enabled = true\n"
        "startup_timeout_sec = 120\n"
        'default_tools_approval_mode = "prompt"\n'
    )


def replace_toml_section(existing: str, section: str, new_block: str) -> str:
    lines = existing.splitlines()
    output: list[str] = []
    index = 0
    header = f"[{section}]"
    while index < len(lines):
        if lines[index].strip() == header:
            index += 1
            while index < len(lines) and not lines[index].lstrip().startswith("["):
                index += 1
            continue
        output.append(lines[index])
        index += 1
    if output and output[-1].strip():
        output.append("")
    output.extend(new_block.rstrip().splitlines())
    return "\n".join(output).rstrip() + "\n"


def register_codex_server(name: str, python: str, core_dir: str, config_path: Path | None = None) -> Path:
    config = config_path or CONFIG_PATH
    config.parent.mkdir(parents=True, exist_ok=True)
    old = config.read_text(encoding="utf-8") if config.exists() else ""
    safe_name = "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in name.strip())
    if not safe_name:
        raise ValueError("Server name cannot be empty.")
    package_root = python_package_root(core_dir)
    block = make_server_block(safe_name, python, str(package_root))
    updated = replace_toml_section(old, f"mcp_servers.{safe_name}", block)
    if config.exists():
        backup = config.with_suffix(config.suffix + ".bak")
        if not backup.exists():
            backup.write_text(old, encoding="utf-8")
    temporary = config.with_suffix(config.suffix + ".tmp")
    temporary.write_text(updated, encoding="utf-8")
    os.replace(temporary, config)
    return config


def test_server_import(python: str, core_dir: str) -> tuple[bool, str]:
    """Verify the combined ChatGPT MCP endpoint and all native Headless tools."""
    try:
        package_root = python_package_root(core_dir)
    except Exception as exc:
        return False, str(exc)
    env = os.environ.copy()
    env["PYTHONPATH"] = str(package_root) + os.pathsep + env.get("PYTHONPATH", "")
    script = (
        "import asyncio\n"
        "from hyperfame.modules.ai_video_studio.powershell_mcp.server import mcp, HEADLESS_MCP_TOOL_NAMES\n"
        "tools = asyncio.run(mcp.list_tools())\n"
        "names = {tool.name for tool in tools}\n"
        "assert len(HEADLESS_MCP_TOOL_NAMES) >= 109\n"
        "assert set(HEADLESS_MCP_TOOL_NAMES).issubset(names)\n"
        "assert 'run_powershell' in names and 'get_system_info' in names\n"
        "print('IMPORT_OK native=%s total=%s' % (len(HEADLESS_MCP_TOOL_NAMES), len(names)))\n"
    )
    try:
        result = subprocess.run(
            [python, "-c", script],
            cwd=str(package_root), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60, shell=False,
            **hidden_subprocess_options(),
        )
    except Exception as exc:
        return False, str(exc)
    output = (result.stdout or "") + (result.stderr or "")
    return result.returncode == 0 and "IMPORT_OK" in output, output[-5000:]
