"""Launch the real Google Chrome browser for a local preview server."""
import os
import shutil
from pathlib import Path

from PySide6.QtCore import QProcess, QUrl


def find_chrome_executable() -> str | None:
    candidates = []
    if os.name == "nt":
        for variable in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            base = os.environ.get(variable)
            if base:
                candidates.append(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe")
        names = ("chrome.exe", "chrome")
    else:
        candidates.extend((
            Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            Path("/usr/bin/google-chrome"), Path("/usr/bin/google-chrome-stable"),
        ))
        names = ("google-chrome", "google-chrome-stable")
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    for name in names:
        located = shutil.which(name)
        if located:
            return located
    return None


def launch_local_chrome(value: str, executable: str) -> bool:
    url = QUrl(value)
    if url.scheme() != "http" or url.host() != "127.0.0.1" or url.port() <= 0 or url.userInfo():
        raise ValueError("HyperFrames returned an invalid local preview URL.")
    try:
        result = QProcess.startDetached(executable, [url.toString()])
        return result[0] if isinstance(result, tuple) else bool(result)
    except (OSError, RuntimeError, TypeError):
        return False
