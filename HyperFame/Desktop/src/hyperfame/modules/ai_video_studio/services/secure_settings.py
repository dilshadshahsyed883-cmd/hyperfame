from __future__ import annotations

import json
import os
import sys
from pathlib import Path

APP_DATA_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "AI Video Studio"
SETTINGS_FILE = APP_DATA_DIR / "settings.json"
GROQ_SECRET_FILE = APP_DATA_DIR / "groq_api_key.dpapi"


def _ensure_dir() -> None:
    APP_DATA_DIR.mkdir(parents=True, exist_ok=True)


def _dpapi(data: bytes, protect: bool) -> bytes:
    if sys.platform != "win32":
        raise RuntimeError("Secure API-key storage requires Windows DPAPI.")
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    kernel32.LocalFree.restype = wintypes.HLOCAL
    source_buffer = ctypes.create_string_buffer(data)
    source = DATA_BLOB(len(data), ctypes.cast(source_buffer, ctypes.POINTER(ctypes.c_byte)))
    destination = DATA_BLOB()
    if protect:
        ok = crypt32.CryptProtectData(ctypes.byref(source), "AI Video Studio Groq API key", None, None, None, 0x01, ctypes.byref(destination))
    else:
        ok = crypt32.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 0x01, ctypes.byref(destination))
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(destination.pbData, destination.cbData)
    finally:
        kernel32.LocalFree(destination.pbData)


def save_groq_key(api_key: str) -> None:
    _ensure_dir()
    key = api_key.strip()
    if not key:
        GROQ_SECRET_FILE.unlink(missing_ok=True)
        return
    encrypted = _dpapi(key.encode("utf-8"), True)
    temporary = GROQ_SECRET_FILE.with_suffix(".tmp")
    temporary.write_bytes(encrypted)
    os.replace(temporary, GROQ_SECRET_FILE)


def load_groq_key() -> str:
    _ensure_dir()
    try:
        encrypted = GROQ_SECRET_FILE.read_bytes()
    except FileNotFoundError:
        return ""
    try:
        return _dpapi(encrypted, False).decode("utf-8")
    except Exception:
        # Leave unreadable ciphertext intact so it is never silently destroyed.
        return ""


def load_settings() -> dict:
    _ensure_dir()
    try:
        value = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_settings(value: dict) -> None:
    _ensure_dir()
    temp = SETTINGS_FILE.with_suffix(".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, SETTINGS_FILE)
