from __future__ import annotations

import json
import os
import shutil
import subprocess
import fnmatch
import queue
import threading
import time
import zipfile
from concurrent.futures import Future
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4
from urllib.parse import urlsplit, urlunsplit
from io import BytesIO

from mcp.server.fastmcp import FastMCP, Image
from hyperfame.modules.headless_engines.jobs import JobManager

from ..services.subprocess_utils import hidden_subprocess_options

mcp = FastMCP("HyperFame MCP")


def _positive_env_int(name: str, default: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(1, min(value, maximum))


MAX_TIMEOUT = _positive_env_int("POWERSHELL_MCP_MAX_TIMEOUT", 600, 1800)
DEFAULT_TIMEOUT = min(_positive_env_int("POWERSHELL_MCP_TIMEOUT", 180, 600), MAX_TIMEOUT)
BROWSER_TIMEOUT_SECONDS = _positive_env_int("POWERSHELL_MCP_BROWSER_TIMEOUT", 150, 600)
BROWSER_ACTION_TIMEOUT_MS = _positive_env_int(
    "POWERSHELL_MCP_BROWSER_ACTION_TIMEOUT_MS", 60000, 120000
)
MAX_OUTPUT = int(os.getenv("POWERSHELL_MCP_MAX_OUTPUT", "30000"))
AUDIT_LOG = Path(os.getenv(
    "POWERSHELL_MCP_AUDIT_LOG",
    str(Path.home() / ".powershell-mcp" / "audit.jsonl")
))
POWERSHELL = (
    shutil.which("pwsh")
    or shutil.which("powershell")
    or "powershell.exe"
)


def _audit_url(url: str) -> str:
    """Keep credentials and query tokens out of the local audit trail."""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if parts.port:
            host = f"{host}:{parts.port}"
        return urlunsplit((parts.scheme, host, parts.path, "", ""))
    except Exception:
        return "[redacted URL]"


def _audit(tool: str, details: dict[str, Any]) -> None:
    try:
        AUDIT_LOG.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "time": datetime.now(timezone.utc).isoformat(),
            "tool": tool,
            "details": details,
        }
        with AUDIT_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _run_ps(command: str, timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    if not command.strip():
        return {"success": False, "error": "Command cannot be empty."}

    timeout = max(1, min(int(timeout), MAX_TIMEOUT))
    wrapped = (
        "$ErrorActionPreference = 'Stop'; "
        + command
        + "\nif ($?) { }"
    )
    try:
        result = subprocess.run(
            [POWERSHELL, "-NoLogo", "-NoProfile", "-NonInteractive",
             "-ExecutionPolicy", "Bypass", "-Command", wrapped],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            shell=False,
            **hidden_subprocess_options(),
        )
        stdout = result.stdout[-MAX_OUTPUT:]
        stderr = result.stderr[-MAX_OUTPUT:]
        return {
            "success": result.returncode == 0,
            "return_code": result.returncode,
            "stdout": stdout,
            "stderr": stderr,
        }
    except subprocess.TimeoutExpired:
        return {"success": False, "error": f"PowerShell timed out after {timeout} seconds."}
    except FileNotFoundError:
        return {
            "success": False,
            "error": "PowerShell was not found. Install Windows PowerShell or PowerShell 7."
        }
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@mcp.tool()
def run_powershell(command: str, timeout_seconds: int = DEFAULT_TIMEOUT) -> dict:
    """Run a PowerShell command and return its output. This grants the caller the same OS permissions as this user."""
    _audit("run_powershell", {"command_characters": len(command), "timeout": timeout_seconds})
    return _run_ps(command, timeout_seconds)


@mcp.tool()
def get_system_info() -> dict:
    """Get basic Windows, computer, user, and PowerShell information."""
    command = r"""
$os = Get-CimInstance Win32_OperatingSystem
$cs = Get-CimInstance Win32_ComputerSystem
[pscustomobject]@{
  ComputerName = $env:COMPUTERNAME
  UserName = $env:USERNAME
  Windows = $os.Caption
  Version = $os.Version
  Build = $os.BuildNumber
  Manufacturer = $cs.Manufacturer
  Model = $cs.Model
  TotalRAM_GB = [math]::Round($cs.TotalPhysicalMemory / 1GB, 2)
  PowerShell = $PSVersionTable.PSVersion.ToString()
} | ConvertTo-Json -Depth 3
"""
    _audit("get_system_info", {})
    return _run_ps(command)


@mcp.tool()
def list_directory(path: str = ".") -> dict:
    """List files and folders at a Windows path."""
    _audit("list_directory", {"path": path})
    p = Path(path).expanduser()
    if not p.exists():
        return {"success": False, "error": f"Path does not exist: {path}"}
    if not p.is_dir():
        return {"success": False, "error": f"Not a directory: {path}"}
    try:
        items = []
        for item in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
            try:
                items.append({
                    "name": item.name,
                    "path": str(item),
                    "type": "directory" if item.is_dir() else "file",
                    "size_bytes": item.stat().st_size if item.is_file() else None,
                })
            except OSError:
                continue
        return {"success": True, "path": str(p.resolve()), "items": items}
    except OSError as exc:
        return {"success": False, "error": str(exc)}


@mcp.tool()
def read_text_file(path: str, max_chars: int = 30000) -> dict:
    """Read a UTF-8 text file. Output is capped to max_chars."""
    _audit("read_text_file", {"path": path})
    p = Path(path).expanduser()
    try:
        content = p.read_text(encoding="utf-8")
        cap = max(1, min(int(max_chars), MAX_OUTPUT))
        return {
            "success": True,
            "path": str(p.resolve()),
            "content": content[:cap],
            "truncated": len(content) > cap,
        }
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@mcp.tool()
def write_text_file(path: str, content: str, create_parent_dirs: bool = True) -> dict:
    """Create or overwrite a UTF-8 text file. Existing content is replaced."""
    _audit("write_text_file", {"path": path, "characters": len(content)})
    p = Path(path).expanduser()
    try:
        if create_parent_dirs:
            p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return {"success": True, "path": str(p.resolve()), "characters_written": len(content)}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@mcp.tool()
def create_directory(path: str) -> dict:
    """Create a directory, including any missing parent directories."""
    _audit("create_directory", {"path": path})
    try:
        p = Path(path).expanduser()
        p.mkdir(parents=True, exist_ok=True)
        return {"success": True, "path": str(p.resolve())}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@mcp.tool()
def launch_application(application: str, arguments: str = "") -> dict:
    """Launch an application by executable path or command name."""
    _audit("launch_application", {"application": application, "argument_count": len(arguments)})
    try:
        # Start-Process avoids passing a command through a shell.
        command = (
            "Start-Process -FilePath "
            + "'" + application.replace("'", "''") + "'"
        )
        if arguments:
            command += " -ArgumentList '" + arguments.replace("'", "''") + "'"
        return _run_ps(command)
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@mcp.tool()
def get_processes(name_filter: str = "", top: int = 25) -> dict:
    """List running processes, optionally filtered by process name."""
    top = max(1, min(int(top), 200))
    safe_filter = name_filter.replace("'", "''")
    filter_clause = f"Where-Object {{ $_.ProcessName -like '*{safe_filter}*' }} | " if safe_filter else ""
    command = (
        "Get-Process | " + filter_clause
        + f"Sort-Object CPU -Descending | Select-Object -First {top} "
        + "ProcessName, Id, CPU, WorkingSet64 | "
        + "ConvertTo-Json -Depth 3"
    )
    _audit("get_processes", {"name_filter": name_filter, "top": top})
    return _run_ps(command)


@mcp.tool()
def stop_process(process_id: int) -> dict:
    """Stop a process by PID. This is destructive; verify the PID before calling."""
    _audit("stop_process", {"process_id": process_id})
    if process_id <= 0:
        return {"success": False, "error": "PID must be a positive integer."}
    return _run_ps(f"Stop-Process -Id {int(process_id)} -ErrorAction Stop")



# Desktop automation tools. These act on the currently logged-in desktop session.
def _desktop_modules():
    try:
        import pyautogui
        return pyautogui, None
    except Exception as exc:
        return None, str(exc)


@mcp.tool()
def take_screenshot() -> Any:
    """Capture the current primary desktop screen and return it as an image."""
    pyautogui, error = _desktop_modules()
    if error:
        return {"success": False, "error": f"Desktop automation unavailable: {error}"}
    try:
        shot = pyautogui.screenshot()
        buffer = BytesIO()
        shot.save(buffer, format="PNG")
        _audit("take_screenshot", {"size": list(shot.size)})
        return Image(data=buffer.getvalue(), format="png")
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@mcp.tool()
def get_screen_size() -> dict:
    """Return primary display width and height in pixels."""
    pyautogui, error = _desktop_modules()
    if error:
        return {"success": False, "error": f"Desktop automation unavailable: {error}"}
    size = pyautogui.size()
    return {"success": True, "width": size.width, "height": size.height}


@mcp.tool()
def move_mouse(x: int, y: int, duration_seconds: float = 0.2) -> dict:
    """Move the mouse pointer to screen coordinates."""
    pyautogui, error = _desktop_modules()
    if error:
        return {"success": False, "error": f"Desktop automation unavailable: {error}"}
    width, height = pyautogui.size()
    if not (0 <= x < width and 0 <= y < height):
        return {"success": False, "error": f"Coordinates must be within 0..{width-1}, 0..{height-1}."}
    try:
        pyautogui.moveTo(x, y, duration=max(0, min(float(duration_seconds), 5)))
        _audit("move_mouse", {"x": x, "y": y})
        return {"success": True, "x": x, "y": y}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@mcp.tool()
def click_mouse(x: int | None = None, y: int | None = None, clicks: int = 1, button: str = "left") -> dict:
    """Click at optional screen coordinates. Button must be left, right, or middle."""
    pyautogui, error = _desktop_modules()
    if error:
        return {"success": False, "error": f"Desktop automation unavailable: {error}"}
    if button not in ("left", "right", "middle"):
        return {"success": False, "error": "button must be left, right, or middle"}
    if not 1 <= int(clicks) <= 3:
        return {"success": False, "error": "clicks must be between 1 and 3"}
    try:
        if x is not None or y is not None:
            if x is None or y is None:
                return {"success": False, "error": "Provide both x and y, or neither."}
            width, height = pyautogui.size()
            if not (0 <= x < width and 0 <= y < height):
                return {"success": False, "error": "Click coordinates are outside the screen."}
            pyautogui.click(x=x, y=y, clicks=int(clicks), button=button)
        else:
            pyautogui.click(clicks=int(clicks), button=button)
        _audit("click_mouse", {"x": x, "y": y, "clicks": clicks, "button": button})
        return {"success": True}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@mcp.tool()
def type_text(text: str, interval_seconds: float = 0.01) -> dict:
    """Type text into the currently focused control. Review the target field before use."""
    pyautogui, error = _desktop_modules()
    if error:
        return {"success": False, "error": f"Desktop automation unavailable: {error}"}
    if len(text) > 10000:
        return {"success": False, "error": "Text is limited to 10,000 characters per call."}
    try:
        pyautogui.write(text, interval=max(0, min(float(interval_seconds), 0.2)))
        _audit("type_text", {"characters": len(text)})
        return {"success": True, "characters_typed": len(text)}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@mcp.tool()
def press_keys(keys: list[str]) -> dict:
    """Press a key or key combination, for example ['ctrl', 's'] or ['enter']."""
    pyautogui, error = _desktop_modules()
    if error:
        return {"success": False, "error": f"Desktop automation unavailable: {error}"}
    allowed = {
        "ctrl", "alt", "shift", "win", "enter", "tab", "esc", "escape",
        "space", "backspace", "delete", "home", "end", "pageup", "pagedown",
        "up", "down", "left", "right", "insert", "printscreen",
        *[f"f{i}" for i in range(1, 13)],
        *list("abcdefghijklmnopqrstuvwxyz0123456789"),
    }
    normalized = [k.lower() for k in keys]
    if not normalized or len(normalized) > 4 or any(k not in allowed for k in normalized):
        return {"success": False, "error": "Unsupported key list. Use up to 4 documented keys."}
    try:
        pyautogui.hotkey(*normalized)
        _audit("press_keys", {"keys": normalized})
        return {"success": True, "keys": normalized}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@mcp.tool()
def scroll_mouse(amount: int, x: int | None = None, y: int | None = None) -> dict:
    """Scroll vertically at the current pointer or supplied screen coordinates."""
    pyautogui, error = _desktop_modules()
    if error:
        return {"success": False, "error": f"Desktop automation unavailable: {error}"}
    if not -20 <= int(amount) <= 20:
        return {"success": False, "error": "amount must be between -20 and 20"}
    try:
        if x is not None and y is not None:
            pyautogui.moveTo(x, y)
        pyautogui.scroll(int(amount))
        _audit("scroll_mouse", {"amount": amount, "x": x, "y": y})
        return {"success": True}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@mcp.tool()
def get_clipboard_text() -> dict:
    """Read plain text from the Windows clipboard."""
    try:
        import pyperclip
        value = pyperclip.paste()
        _audit("get_clipboard_text", {"characters": len(value)})
        return {"success": True, "text": value}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@mcp.tool()
def set_clipboard_text(text: str) -> dict:
    """Replace the Windows clipboard contents with plain text."""
    try:
        import pyperclip
        pyperclip.copy(text)
        _audit("set_clipboard_text", {"characters": len(text)})
        return {"success": True, "characters": len(text)}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@mcp.tool()
def list_windows() -> dict:
    """List visible windows and their titles."""
    try:
        import pygetwindow as gw
        windows = []
        for win in gw.getAllWindows():
            title = (win.title or "").strip()
            if title:
                windows.append({
                    "title": title,
                    "left": win.left,
                    "top": win.top,
                    "width": win.width,
                    "height": win.height,
                    "is_active": win.isActive,
                    "is_minimized": win.isMinimized,
                })
        return {"success": True, "windows": windows}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@mcp.tool()
def focus_window(title_contains: str) -> dict:
    """Activate a visible window whose title contains the supplied text."""
    try:
        import pygetwindow as gw
        matches = [w for w in gw.getAllWindows() if title_contains.lower() in (w.title or "").lower()]
        if not matches:
            return {"success": False, "error": "No matching window found."}
        matches[0].activate()
        _audit("focus_window", {"title": matches[0].title})
        return {"success": True, "title": matches[0].title}
    except Exception as exc:
        return {"success": False, "error": str(exc)}



# ---------------------------------------------------------------------------
# Advanced Windows Operator capabilities
# Optional integrations fail closed with clear setup guidance if unavailable.
# ---------------------------------------------------------------------------

def _is_windows() -> bool:
    return os.name == "nt"


def _resolve_existing_path(raw_path: str) -> Path:
    p = Path(raw_path).expanduser()
    return p.resolve(strict=True)


def _resolve_regular_file(raw_path: str) -> Path:
    p = Path(raw_path).expanduser()
    if p.is_symlink():
        raise ValueError("Symbolic-link files are not accepted for this operation.")
    resolved = p.resolve(strict=True)
    if not resolved.is_file():
        raise ValueError("Path must refer to a regular file.")
    return resolved


def _path_is_within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def _unique_ui_window(title_contains: str):
    if not _is_windows():
        raise RuntimeError("Windows UI Automation is available only on Windows.")
    try:
        from pywinauto import Desktop
    except Exception as exc:
        raise RuntimeError(
            "UI Automation dependency is missing. Run install-advanced.bat. "
            f"Import detail: {exc}"
        ) from exc

    desktop = Desktop(backend="uia")
    matches = []
    needle = title_contains.casefold()
    for window in desktop.windows():
        try:
            title = (window.window_text() or "").strip()
            if title and needle in title.casefold():
                matches.append(window)
        except Exception:
            continue
    if len(matches) != 1:
        return None, [
            {"title": w.window_text(), "handle": getattr(w, "handle", None)}
            for w in matches[:20]
        ]
    return matches[0], []


@mcp.tool()
def list_ui_elements(window_title: str, max_depth: int = 4, max_nodes: int = 150) -> dict:
    """Inspect a Windows application's UI Automation tree without clicking or changing anything."""
    try:
        window, matches = _unique_ui_window(window_title)
        if window is None:
            return {
                "success": False,
                "error": "Window title must match exactly one visible window.",
                "matches": matches,
            }
        max_depth = max(1, min(int(max_depth), 6))
        max_nodes = max(1, min(int(max_nodes), 300))
        output = []
        stack = [(window, 0)]
        while stack and len(output) < max_nodes:
            wrapper, depth = stack.pop()
            try:
                info = wrapper.element_info
                rect = wrapper.rectangle()
                output.append({
                    "depth": depth,
                    "name": (getattr(info, "name", "") or "")[:200],
                    "control_type": getattr(info, "control_type", "") or "",
                    "automation_id": getattr(info, "automation_id", "") or "",
                    "class_name": getattr(info, "class_name", "") or "",
                    "enabled": bool(wrapper.is_enabled()),
                    "visible": bool(wrapper.is_visible()),
                    "rectangle": {
                        "left": rect.left, "top": rect.top,
                        "right": rect.right, "bottom": rect.bottom
                    },
                })
                if depth < max_depth:
                    children = wrapper.children()
                    for child in reversed(children):
                        stack.append((child, depth + 1))
            except Exception:
                continue
        return {
            "success": True,
            "window_title": window.window_text(),
            "elements": output,
            "truncated": bool(stack),
        }
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@mcp.tool()
def click_ui_element(
    window_title: str,
    name: str = "",
    automation_id: str = "",
    control_type: str = "",
) -> dict:
    """Click one uniquely identified UI Automation element. Use name or automation_id, not screen coordinates."""
    if not name and not automation_id:
        return {"success": False, "error": "Provide an exact name or automation_id."}
    try:
        window, matches = _unique_ui_window(window_title)
        if window is None:
            return {"success": False, "error": "Window title must match exactly one visible window.", "matches": matches}
        candidates = []
        for wrapper in [window] + window.descendants():
            try:
                info = wrapper.element_info
                if automation_id and (getattr(info, "automation_id", "") or "") != automation_id:
                    continue
                if name and (getattr(info, "name", "") or "") != name:
                    continue
                if control_type and (getattr(info, "control_type", "") or "") != control_type:
                    continue
                if not wrapper.is_enabled() or not wrapper.is_visible():
                    continue
                candidates.append(wrapper)
            except Exception:
                continue
        if len(candidates) != 1:
            return {
                "success": False,
                "error": "Element identifier must resolve to exactly one enabled, visible control.",
                "candidate_count": len(candidates),
                "candidates": [
                    {
                        "name": getattr(w.element_info, "name", ""),
                        "control_type": getattr(w.element_info, "control_type", ""),
                        "automation_id": getattr(w.element_info, "automation_id", ""),
                    }
                    for w in candidates[:15]
                ],
            }
        candidates[0].click_input()
        _audit("click_ui_element", {
            "window_title": window_title, "name": name,
            "automation_id": automation_id, "control_type": control_type
        })
        return {"success": True, "clicked": name or automation_id, "window_title": window.window_text()}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@mcp.tool()
def set_ui_text(
    window_title: str,
    text: str,
    name: str = "",
    automation_id: str = "",
) -> dict:
    """Set text in one uniquely identified Windows Edit control. This changes the target application's contents."""
    if not name and not automation_id:
        return {"success": False, "error": "Provide an exact name or automation_id."}
    if len(text) > 10000:
        return {"success": False, "error": "Text is limited to 10,000 characters."}
    try:
        window, matches = _unique_ui_window(window_title)
        if window is None:
            return {"success": False, "error": "Window title must match exactly one visible window.", "matches": matches}
        candidates = []
        for wrapper in [window] + window.descendants():
            try:
                info = wrapper.element_info
                if (getattr(info, "control_type", "") or "") != "Edit":
                    continue
                if automation_id and (getattr(info, "automation_id", "") or "") != automation_id:
                    continue
                if name and (getattr(info, "name", "") or "") != name:
                    continue
                if wrapper.is_enabled() and wrapper.is_visible():
                    candidates.append(wrapper)
            except Exception:
                continue
        if len(candidates) != 1:
            return {
                "success": False,
                "error": "Edit control must resolve to exactly one enabled, visible element.",
                "candidate_count": len(candidates),
            }
        candidates[0].set_edit_text(text)
        _audit("set_ui_text", {
            "window_title": window_title, "name": name,
            "automation_id": automation_id, "characters": len(text)
        })
        return {"success": True, "characters_set": len(text), "window_title": window.window_text()}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


# A dedicated worker thread keeps Playwright's synchronous objects on one thread.
_BROWSER_QUEUE: queue.Queue = queue.Queue()
_BROWSER_THREAD: threading.Thread | None = None
_BROWSER_THREAD_LOCK = threading.Lock()
_BROWSER_STATE: dict[str, Any] = {"playwright": None, "browser": None, "context": None, "page": None}


def _browser_worker() -> None:
    while True:
        operation, args, future = _BROWSER_QUEUE.get()
        if operation == "__shutdown__":
            try:
                if _BROWSER_STATE["context"]:
                    _BROWSER_STATE["context"].close()
                if _BROWSER_STATE["browser"]:
                    _BROWSER_STATE["browser"].close()
                if _BROWSER_STATE["playwright"]:
                    _BROWSER_STATE["playwright"].stop()
            except Exception:
                pass
            _BROWSER_STATE.update(playwright=None, browser=None, context=None, page=None)
            future.set_result({"success": True})
            return
        try:
            if operation == "launch":
                if _BROWSER_STATE["browser"] is None:
                    from playwright.sync_api import sync_playwright
                    playwright = sync_playwright().start()
                    try:
                        browser = playwright.chromium.launch(headless=False)
                    except Exception:
                        playwright.stop()
                        raise
                    context = browser.new_context()
                    page = context.new_page()
                    _BROWSER_STATE.update(
                        playwright=playwright, browser=browser, context=context, page=page
                    )
                result = {"success": True, "message": "Managed Chromium browser is running."}
            elif _BROWSER_STATE["browser"] is None:
                result = {"success": False, "error": "Browser is not running. Call browser_launch first."}
            elif operation == "navigate":
                page = _BROWSER_STATE["page"]
                response = page.goto(args["url"], wait_until="domcontentloaded", timeout=BROWSER_ACTION_TIMEOUT_MS)
                result = {
                    "success": True, "url": page.url, "title": page.title(),
                    "http_status": response.status if response else None,
                }
            elif operation == "snapshot":
                page = _BROWSER_STATE["page"]
                body = page.locator("body").inner_text(timeout=BROWSER_ACTION_TIMEOUT_MS)
                result = {"success": True, "url": page.url, "title": page.title(), "text": body[:30000],
                          "truncated": len(body) > 30000}
            elif operation == "click":
                page = _BROWSER_STATE["page"]
                locator = page.locator(args["selector"])
                count = locator.count()
                if count != 1:
                    result = {"success": False, "error": "Selector must match exactly one element.", "matches": count}
                else:
                    locator.click(timeout=BROWSER_ACTION_TIMEOUT_MS)
                    result = {"success": True, "url": page.url, "title": page.title()}
            elif operation == "fill":
                page = _BROWSER_STATE["page"]
                locator = page.locator(args["selector"])
                count = locator.count()
                if count != 1:
                    result = {"success": False, "error": "Selector must match exactly one element.", "matches": count}
                else:
                    locator.fill(args["value"], timeout=BROWSER_ACTION_TIMEOUT_MS)
                    result = {"success": True, "characters_filled": len(args["value"])}
            elif operation == "screenshot":
                page = _BROWSER_STATE["page"]
                result = {"success": True, "image": page.screenshot(full_page=False)}
            elif operation == "tabs":
                pages = _BROWSER_STATE["context"].pages
                result = {
                    "success": True,
                    "tabs": [{"index": i, "url": p.url, "title": p.title()} for i, p in enumerate(pages)]
                }
            elif operation == "switch":
                pages = _BROWSER_STATE["context"].pages
                index = int(args["index"])
                if index < 0 or index >= len(pages):
                    result = {"success": False, "error": "Tab index is out of range."}
                else:
                    _BROWSER_STATE["page"] = pages[index]
                    pages[index].bring_to_front()
                    result = {"success": True, "index": index, "url": pages[index].url, "title": pages[index].title()}
            elif operation == "close":
                if _BROWSER_STATE["context"]:
                    _BROWSER_STATE["context"].close()
                if _BROWSER_STATE["browser"]:
                    _BROWSER_STATE["browser"].close()
                if _BROWSER_STATE["playwright"]:
                    _BROWSER_STATE["playwright"].stop()
                _BROWSER_STATE.update(playwright=None, browser=None, context=None, page=None)
                result = {"success": True, "message": "Managed browser closed."}
            else:
                result = {"success": False, "error": f"Unknown browser operation: {operation}"}
            future.set_result(result)
        except Exception as exc:
            future.set_result({"success": False, "error": str(exc)})


def _browser_call(
    operation: str,
    args: dict[str, Any] | None = None,
    timeout: int = BROWSER_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    global _BROWSER_THREAD
    with _BROWSER_THREAD_LOCK:
        if _BROWSER_THREAD is None or not _BROWSER_THREAD.is_alive():
            _BROWSER_THREAD = threading.Thread(target=_browser_worker, name="powershell-mcp-browser", daemon=True)
            _BROWSER_THREAD.start()
    future: Future = Future()
    _BROWSER_QUEUE.put((operation, args or {}, future))
    return future.result(timeout=max(1, min(int(timeout), 600)))


@mcp.tool()
def browser_launch() -> dict:
    """Launch an isolated, visible Chromium browser managed by this MCP server."""
    result = _browser_call("launch")
    if not result.get("success"):
        result["setup"] = (
            "Install dependencies with install-advanced.bat. If Chromium is missing, run "
            "`python -m playwright install chromium` in the app virtual environment."
        )
    _audit("browser_launch", {})
    return result


@mcp.tool()
def browser_navigate(url: str) -> dict:
    """Navigate the managed browser to an HTTP or HTTPS URL. JavaScript and file URLs are not allowed."""
    from urllib.parse import urlparse
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return {"success": False, "error": "Only absolute http:// and https:// URLs are allowed."}
    result = _browser_call("navigate", {"url": url})
    _audit("browser_navigate", {"url": _audit_url(url)})
    return result


@mcp.tool()
def browser_snapshot() -> dict:
    """Read the current managed browser page title, URL, and visible body text."""
    result = _browser_call("snapshot")
    _audit("browser_snapshot", {})
    return result


@mcp.tool()
def browser_click(selector: str) -> dict:
    """Click one unique CSS selector in the managed browser. Selector must match exactly one element."""
    if not selector.strip() or len(selector) > 500:
        return {"success": False, "error": "Provide a CSS selector of 1 to 500 characters."}
    result = _browser_call("click", {"selector": selector})
    _audit("browser_click", {"selector": selector[:500]})
    return result


@mcp.tool()
def browser_fill(selector: str, value: str) -> dict:
    """Fill one unique form field selected by CSS. This changes the webpage form contents."""
    if not selector.strip() or len(selector) > 500 or len(value) > 10000:
        return {"success": False, "error": "Selector limit is 500 characters and value limit is 10,000 characters."}
    result = _browser_call("fill", {"selector": selector, "value": value})
    _audit("browser_fill", {"selector": selector[:500], "characters": len(value)})
    return result


@mcp.tool()
def browser_screenshot() -> Any:
    """Capture the current page in the managed Chromium browser."""
    result = _browser_call("screenshot")
    if not result.get("success"):
        return result
    _audit("browser_screenshot", {})
    return Image(data=result["image"], format="png")


@mcp.tool()
def browser_list_tabs() -> dict:
    """List tabs in the managed Chromium browser."""
    return _browser_call("tabs")


@mcp.tool()
def browser_switch_tab(index: int) -> dict:
    """Switch to a tab by its zero-based index in the managed Chromium browser."""
    return _browser_call("switch", {"index": int(index)})


@mcp.tool()
def browser_close() -> dict:
    """Close the managed Chromium browser and its isolated session."""
    result = _browser_call("close")
    _audit("browser_close", {})
    return result


@mcp.tool()
def ocr_screenshot(min_confidence: int = 35, max_words: int = 500) -> dict:
    """Run OCR on the current primary desktop screenshot and return recognized words with screen coordinates."""
    try:
        import pyautogui
        import pytesseract
        from pytesseract import Output
        shot = pyautogui.screenshot()
        data = pytesseract.image_to_data(shot, output_type=Output.DICT)
        words = []
        for i, raw in enumerate(data.get("text", [])):
            word = (raw or "").strip()
            try:
                confidence = float(data["conf"][i])
            except Exception:
                confidence = -1
            if word and confidence >= int(min_confidence):
                words.append({
                    "text": word,
                    "confidence": confidence,
                    "left": int(data["left"][i]),
                    "top": int(data["top"][i]),
                    "width": int(data["width"][i]),
                    "height": int(data["height"][i]),
                })
            if len(words) >= max(1, min(int(max_words), 1000)):
                break
        text_value = pytesseract.image_to_string(shot)
        _audit("ocr_screenshot", {"words": len(words), "min_confidence": min_confidence})
        return {
            "success": True, "screen_width": shot.width, "screen_height": shot.height,
            "text": text_value[:MAX_OUTPUT], "words": words, "word_count": len(words),
            "setup": "If OCR engine is missing, install Tesseract OCR and ensure tesseract.exe is on PATH."
        }
    except Exception as exc:
        return {
            "success": False,
            "error": str(exc),
            "setup": "Run install-advanced.bat for pytesseract, then install the Tesseract OCR Windows engine and add it to PATH."
        }


@mcp.tool()
def get_system_diagnostics() -> dict:
    """Collect read-only CPU, memory, disk, GPU, network adapter, OS, and PowerShell diagnostics."""
    command = r"""
$ErrorActionPreference = 'Stop'
$os = Get-CimInstance Win32_OperatingSystem
$cpu = Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average
$cs = Get-CimInstance Win32_ComputerSystem
$disks = @(Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" | ForEach-Object {
  [pscustomobject]@{
    Drive = $_.DeviceID
    SizeGB = if ($_.Size) { [math]::Round($_.Size / 1GB, 2) } else { $null }
    FreeGB = if ($_.FreeSpace) { [math]::Round($_.FreeSpace / 1GB, 2) } else { $null }
  }
})
$gpus = @(Get-CimInstance Win32_VideoController | ForEach-Object {
  [pscustomobject]@{
    Name = $_.Name
    DriverVersion = $_.DriverVersion
    AdapterRAM_GB = if ($_.AdapterRAM) { [math]::Round($_.AdapterRAM / 1GB, 2) } else { $null }
  }
})
$adapters = @()
if (Get-Command Get-NetAdapter -ErrorAction SilentlyContinue) {
  $adapters = @(Get-NetAdapter -ErrorAction SilentlyContinue | Select-Object Name, Status, LinkSpeed, InterfaceDescription)
}
[pscustomobject]@{
  ComputerName = $env:COMPUTERNAME
  Windows = $os.Caption
  Version = $os.Version
  Build = $os.BuildNumber
  LastBoot = $os.LastBootUpTime
  CPUAverageLoadPercent = $cpu.Average
  LogicalProcessors = (Get-CimInstance Win32_ComputerSystem).NumberOfLogicalProcessors
  TotalRAM_GB = [math]::Round($cs.TotalPhysicalMemory / 1GB, 2)
  FreePhysicalMemory_GB = [math]::Round($os.FreePhysicalMemory * 1KB / 1GB, 2)
  Disks = $disks
  GPUs = $gpus
  NetworkAdapters = $adapters
  PowerShell = $PSVersionTable.PSVersion.ToString()
} | ConvertTo-Json -Depth 6
"""
    _audit("get_system_diagnostics", {})
    return _run_ps(command, timeout=60)


@mcp.tool()
def get_file_metadata(path: str) -> dict:
    """Return file or folder size, timestamps, attributes, and type without changing it."""
    try:
        original = Path(path).expanduser()
        was_symlink = original.is_symlink()
        p = original.resolve(strict=True)
        stat = p.stat()
        return {
            "success": True, "path": str(p), "name": original.name,
            "type": "directory" if p.is_dir() else "file",
            "size_bytes": stat.st_size if p.is_file() else None,
            "created_time": datetime.fromtimestamp(stat.st_ctime).astimezone().isoformat(),
            "modified_time": datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(),
            "is_symlink": was_symlink,
        }
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@mcp.tool()
def search_files(root_path: str, pattern: str = "*", max_results: int = 100, max_depth: int = 5) -> dict:
    """Search filenames recursively under a selected folder with result and depth limits."""
    try:
        root = _resolve_existing_path(root_path)
        if not root.is_dir():
            return {"success": False, "error": "root_path must be a directory."}
        max_results = max(1, min(int(max_results), 500))
        max_depth = max(0, min(int(max_depth), 12))
        matches = []
        errors = []
        for current, dirs, names in os.walk(root, topdown=True, followlinks=False):
            current_path = Path(current)
            depth = len(current_path.relative_to(root).parts)
            dirs[:] = [d for d in dirs if not (current_path / d).is_symlink()]
            if depth >= max_depth:
                dirs[:] = []
            for name in names + dirs:
                if fnmatch.fnmatch(name.casefold(), pattern.casefold()):
                    p = current_path / name
                    try:
                        st = p.stat()
                        matches.append({
                            "name": name, "path": str(p),
                            "type": "directory" if p.is_dir() else "file",
                            "size_bytes": st.st_size if p.is_file() else None,
                            "modified_time": datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(),
                        })
                    except OSError as exc:
                        errors.append({"path": str(p), "error": str(exc)})
                    if len(matches) >= max_results:
                        return {"success": True, "root": str(root), "matches": matches,
                                "truncated": True, "errors": errors[:20]}
        _audit("search_files", {"root": str(root), "pattern": pattern, "results": len(matches)})
        return {"success": True, "root": str(root), "matches": matches, "truncated": False, "errors": errors[:20]}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@mcp.tool()
def copy_file(source: str, destination: str, overwrite: bool = False, confirm: bool = False) -> dict:
    """Copy one file. Requires confirm=true; overwrite also requires overwrite=true."""
    if not confirm:
        return {"success": False, "error": "Copy not performed. Set confirm=true to approve this file operation."}
    try:
        src = _resolve_regular_file(source)
        if not src.is_file():
            return {"success": False, "error": "Source must be a regular file, not a directory or symlink."}
        raw_dst = Path(destination).expanduser()
        if raw_dst.is_symlink():
            return {"success": False, "error": "Symbolic-link destinations are not accepted."}
        dst = raw_dst.resolve()
        if dst == src:
            return {"success": False, "error": "Source and destination refer to the same file."}
        if dst.exists() and not overwrite:
            return {"success": False, "error": "Destination already exists. Set overwrite=true only if replacement is intended."}
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        _audit("copy_file", {"source": str(src), "destination": str(dst), "overwrite": overwrite})
        return {"success": True, "source": str(src), "destination": str(dst), "size_bytes": dst.stat().st_size}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@mcp.tool()
def move_file(source: str, destination: str, overwrite: bool = False, confirm: bool = False) -> dict:
    """Move one file. Requires confirm=true; overwrite also requires overwrite=true."""
    if not confirm:
        return {"success": False, "error": "Move not performed. Set confirm=true to approve this file operation."}
    try:
        src = _resolve_regular_file(source)
        if not src.is_file():
            return {"success": False, "error": "Source must be a regular file, not a directory or symlink."}
        raw_dst = Path(destination).expanduser()
        if raw_dst.is_symlink():
            return {"success": False, "error": "Symbolic-link destinations are not accepted."}
        dst = raw_dst.resolve()
        if dst == src:
            return {"success": False, "error": "Source and destination refer to the same file."}
        if dst.exists() and not overwrite:
            return {"success": False, "error": "Destination already exists. Set overwrite=true only if replacement is intended."}
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            if not dst.is_file():
                return {"success": False, "error": "Existing destination is not a regular file."}
            dst.unlink()
        shutil.move(str(src), str(dst))
        _audit("move_file", {"source": str(src), "destination": str(dst), "overwrite": overwrite})
        return {"success": True, "source": str(src), "destination": str(dst)}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@mcp.tool()
def rename_file(path: str, new_name: str, confirm: bool = False) -> dict:
    """Rename a file within the same folder. Requires confirm=true; new_name must be a plain filename."""
    if not confirm:
        return {"success": False, "error": "Rename not performed. Set confirm=true to approve this file operation."}
    if not new_name or new_name in (".", "..") or Path(new_name).name != new_name or any(c in new_name for c in ("/", "\\")):
        return {"success": False, "error": "new_name must be a plain filename without a path."}
    try:
        src = _resolve_regular_file(path)
        if not src.is_file():
            return {"success": False, "error": "Only regular files can be renamed."}
        dst = src.with_name(new_name)
        if dst.exists():
            return {"success": False, "error": "A file with the new name already exists."}
        src.rename(dst)
        _audit("rename_file", {"source": str(src), "destination": str(dst)})
        return {"success": True, "old_path": str(src), "new_path": str(dst)}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@mcp.tool()
def create_zip_archive(source_paths: list[str], destination_zip: str, overwrite: bool = False, confirm: bool = False) -> dict:
    """Create a ZIP from selected regular files. Requires confirm=true and refuses symlinks."""
    if not confirm:
        return {"success": False, "error": "Archive not created. Set confirm=true to approve."}
    if not source_paths or len(source_paths) > 500:
        return {"success": False, "error": "Provide between 1 and 500 source files."}
    try:
        sources = [_resolve_regular_file(p) for p in source_paths]
        dst_raw = Path(destination_zip).expanduser()
        if dst_raw.is_symlink():
            return {"success": False, "error": "Symbolic-link archive destinations are not accepted."}
        dst = dst_raw.resolve()
        if dst in sources:
            return {"success": False, "error": "The destination ZIP cannot also be one of its source files."}
        if dst.exists() and not overwrite:
            return {"success": False, "error": "Destination exists. Set overwrite=true only if replacement is intended."}
        dst.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for source in sources:
                archive.write(source, arcname=source.name)
        _audit("create_zip_archive", {"files": len(sources), "destination": str(dst)})
        return {"success": True, "destination": str(dst), "files_added": len(sources), "size_bytes": dst.stat().st_size}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@mcp.tool()
def extract_zip_archive(
    archive_path: str,
    destination_dir: str,
    overwrite: bool = False,
    confirm: bool = False,
    max_uncompressed_mb: int = 1024,
) -> dict:
    """Safely extract a ZIP. Requires confirm=true; blocks path traversal, symlinks, excessive entries and oversized archives."""
    if not confirm:
        return {"success": False, "error": "Extraction not performed. Set confirm=true to approve."}
    try:
        archive_file = _resolve_regular_file(archive_path)
        if not zipfile.is_zipfile(archive_file):
            return {"success": False, "error": "archive_path is not a valid ZIP archive."}
        destination = Path(destination_dir).expanduser().resolve()
        max_uncompressed_mb = max(1, min(int(max_uncompressed_mb), 2048))
        destination.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive_file, "r") as archive:
            infos = archive.infolist()
            if len(infos) > 10000:
                return {"success": False, "error": "Archive contains too many entries (limit 10,000)."}
            total_size = sum(i.file_size for i in infos)
            if total_size > max_uncompressed_mb * 1024 * 1024:
                return {"success": False, "error": "Archive exceeds the configured uncompressed size limit."}
            planned = []
            planned_targets = set()
            for info in infos:
                raw_target = destination / info.filename
                if raw_target.is_symlink():
                    return {"success": False, "error": f"Symbolic-link extraction target rejected: {info.filename}"}
                target = raw_target.resolve()
                if not _path_is_within(target, destination):
                    return {"success": False, "error": f"Unsafe archive path rejected: {info.filename}"}
                target_key = str(target).casefold()
                if target_key in planned_targets:
                    return {"success": False, "error": f"Duplicate archive destination rejected: {info.filename}"}
                planned_targets.add(target_key)
                unix_mode = (info.external_attr >> 16) & 0xFFFF
                if (unix_mode & 0o170000) == 0o120000:
                    return {"success": False, "error": f"Symbolic link entry rejected: {info.filename}"}
                if target.exists() and not overwrite:
                    return {"success": False, "error": f"Destination already exists: {target}"}
                planned.append((info, target))
            for info, target in planned:
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(info, "r") as src, target.open("wb") as dst:
                        shutil.copyfileobj(src, dst)
        _audit("extract_zip_archive", {
            "archive": str(archive_file), "destination": str(destination),
            "entries": len(planned), "overwrite": overwrite
        })
        return {"success": True, "archive": str(archive_file), "destination": str(destination), "entries_extracted": len(planned)}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def _run_verified_workflow_impl(
    steps: list[dict[str, Any]],
    confirm_modifications: bool = False,
    stop_on_error: bool = True,
    *,
    cancel_event=None,
    progress=None,
) -> dict:
    """Run an allowlisted workflow, checking cancellation between individual steps."""
    if not steps or len(steps) > 12:
        return {"success": False, "error": "Provide between 1 and 12 workflow steps."}
    results = []
    allowed = {
        "system_info", "system_diagnostics", "list_directory", "search_files",
        "launch_application", "browser_navigate", "browser_snapshot", "browser_click",
        "browser_fill", "ui_inspect", "ui_click", "ui_set_text", "ocr",
        "create_directory", "copy_file", "move_file", "rename_file",
        "create_zip_archive", "extract_zip_archive", "wait"
    }
    modifying = {
        "browser_click", "browser_fill", "ui_click", "ui_set_text",
        "create_directory", "copy_file", "move_file", "rename_file",
        "create_zip_archive", "extract_zip_archive"
    }
    for index, step in enumerate(steps, start=1):
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("Workflow cancellation requested between steps.")
        if not isinstance(step, dict):
            result = {"success": False, "error": "Each step must be an object."}
            action = "invalid"
        else:
            action = str(step.get("action", ""))
            if action not in allowed:
                result = {"success": False, "error": f"Action is not allowlisted: {action}"}
            elif action in modifying and not confirm_modifications:
                result = {"success": False, "error": "This workflow includes an action that can modify data or submit a form. Set confirm_modifications=true to approve."}
            else:
                try:
                    args = step.get("args", {}) or {}
                    if action == "system_info":
                        result = get_system_info()
                    elif action == "system_diagnostics":
                        result = get_system_diagnostics()
                    elif action == "list_directory":
                        result = list_directory(str(args.get("path", ".")))
                    elif action == "search_files":
                        result = search_files(
                            str(args["root_path"]), str(args.get("pattern", "*")),
                            int(args.get("max_results", 100)), int(args.get("max_depth", 5))
                        )
                    elif action == "launch_application":
                        result = launch_application(str(args["application"]), str(args.get("arguments", "")))
                    elif action == "browser_navigate":
                        result = browser_navigate(str(args["url"]))
                    elif action == "browser_snapshot":
                        result = browser_snapshot()
                    elif action == "browser_click":
                        result = browser_click(str(args["selector"]))
                    elif action == "browser_fill":
                        result = browser_fill(str(args["selector"]), str(args["value"]))
                    elif action == "ui_inspect":
                        result = list_ui_elements(
                            str(args["window_title"]), int(args.get("max_depth", 4)), int(args.get("max_nodes", 150))
                        )
                    elif action == "ui_click":
                        result = click_ui_element(
                            str(args["window_title"]), str(args.get("name", "")),
                            str(args.get("automation_id", "")), str(args.get("control_type", ""))
                        )
                    elif action == "ui_set_text":
                        result = set_ui_text(
                            str(args["window_title"]), str(args["text"]),
                            str(args.get("name", "")), str(args.get("automation_id", ""))
                        )
                    elif action == "ocr":
                        result = ocr_screenshot(int(args.get("min_confidence", 35)), int(args.get("max_words", 500)))
                    elif action == "create_directory":
                        result = create_directory(str(args["path"]))
                    elif action == "copy_file":
                        result = copy_file(
                            str(args["source"]), str(args["destination"]),
                            bool(args.get("overwrite", False)), confirm=True
                        )
                    elif action == "move_file":
                        result = move_file(
                            str(args["source"]), str(args["destination"]),
                            bool(args.get("overwrite", False)), confirm=True
                        )
                    elif action == "rename_file":
                        result = rename_file(str(args["path"]), str(args["new_name"]), confirm=True)
                    elif action == "create_zip_archive":
                        result = create_zip_archive(
                            list(args["source_paths"]), str(args["destination_zip"]),
                            bool(args.get("overwrite", False)), confirm=True
                        )
                    elif action == "extract_zip_archive":
                        result = extract_zip_archive(
                            str(args["archive_path"]), str(args["destination_dir"]),
                            bool(args.get("overwrite", False)), confirm=True,
                            max_uncompressed_mb=int(args.get("max_uncompressed_mb", 1024))
                        )
                    elif action == "wait":
                        seconds = max(0.0, min(float(args.get("seconds", 1)), 5.0))
                        time.sleep(seconds)
                        result = {"success": True, "waited_seconds": seconds}
                except Exception as exc:
                    result = {"success": False, "error": str(exc)}
        ok = bool(result.get("success", False)) if isinstance(result, dict) else True
        results.append({"step": index, "action": action, "success": ok, "result": result})
        _audit("workflow_step", {"step": index, "action": action, "success": ok})
        if progress is not None:
            progress(completed=len(results), total=len(steps), currentStep=index, currentAction=action)
        if not ok and stop_on_error:
            break
    completed = sum(1 for item in results if item["success"])
    _audit("run_verified_workflow", {"steps_requested": len(steps), "steps_run": len(results), "steps_succeeded": completed})
    return {
        "success": len(results) == len(steps) and all(item["success"] for item in results),
        "steps_requested": len(steps),
        "steps_run": len(results),
        "steps_succeeded": completed,
        "results": results,
    }


_WORKFLOW_JOBS = JobManager()


@mcp.tool()
def run_verified_workflow(steps: list[dict[str, Any]], confirm_modifications: bool = False, stop_on_error: bool = True) -> dict:
    """Run up to 12 allowlisted actions synchronously. For long workflows, use run_verified_workflow_start and poll its job status."""
    return _run_verified_workflow_impl(steps, confirm_modifications, stop_on_error)


@mcp.tool()
def run_verified_workflow_start(
    steps: list[dict[str, Any]],
    confirm_modifications: bool = False,
    stop_on_error: bool = True,
) -> dict:
    """Start up to 12 allowlisted actions in the background and return immediately with a job_id."""
    if not steps or len(steps) > 12:
        return {"success": False, "error": "Provide between 1 and 12 workflow steps."}
    return _WORKFLOW_JOBS.start_callable(
        "verified_workflow",
        lambda cancel_event, progress: _run_verified_workflow_impl(
            steps,
            confirm_modifications,
            stop_on_error,
            cancel_event=cancel_event,
            progress=progress,
        ),
    )


@mcp.tool()
def run_verified_workflow_status(job_id: str) -> dict:
    """Read progress and result for a background verified workflow."""
    return _WORKFLOW_JOBS.status(job_id)


@mcp.tool()
def run_verified_workflow_cancel(job_id: str) -> dict:
    """Request cancellation of a background verified workflow; cancellation is checked between steps."""
    return _WORKFLOW_JOBS.cancel(job_id, wait_seconds=1.0)



# HyperFame sectioned narration controls. These are separate from OS PowerShell tools.
_NARRATION_JOBS: dict[str, dict[str, Any]] = {}
_NARRATION_JOBS_LOCK = threading.RLock()


def _resolve_narration_project(project_folder: str) -> tuple[Path, Path]:
    raw = Path(str(project_folder or "")).expanduser()
    if not raw.is_absolute():
        raise ValueError("Provide an absolute path to the HyperFame project folder.")
    if raw.is_symlink():
        raise ValueError("Symbolic-link project folders are not accepted.")
    root = raw.resolve(strict=True)
    if not root.is_dir() or not (root / "project.json").is_file():
        raise ValueError("Folder must be an existing HyperFame project containing project.json.")
    manifest = root / "Narration" / "narration_sections.json"
    if manifest.is_symlink() or not manifest.is_file():
        raise FileNotFoundError("Sectioned narration manifest not found in this project.")
    resolved_manifest = manifest.resolve(strict=True)
    if not resolved_manifest.is_relative_to(root):
        raise ValueError("Narration manifest resolves outside the selected project.")
    return root, resolved_manifest


def _record_narration_progress(job_id: str, event: dict) -> None:
    if not isinstance(event, dict):
        return
    with _NARRATION_JOBS_LOCK:
        job = _NARRATION_JOBS.get(job_id)
        if job is None:
            return
        job["events"].append(dict(event))
        job["events"] = job["events"][-40:]
        event_status = str(event.get("status", "")).casefold()
        if event_status in {"started", "processing", "transcribing", "cached"}:
            job["status"] = "running"
        elif event_status in {"completed", "partial"}:
            job["status"] = event_status


def _finish_narration_job(job_id: str, future) -> None:
    try:
        if future.cancelled():
            raise InterruptedError("Cancelled before the transcription worker started.")
        result = future.result()
        summary = result.get("transcription_summary", {}) if isinstance(result, dict) else {}
        failed = int(summary.get("failed", 0))
        state = "partial" if failed else "completed"
        payload = {
            "transcript_file": result.get("transcript_file", "") if isinstance(result, dict) else "",
            "transcript_text_file": result.get("transcript_text_file", "") if isinstance(result, dict) else "",
            "transcription_summary": summary,
        }
        error = ""
    except BaseException as exc:
        state = "cancelled" if isinstance(exc, (InterruptedError,)) or "cancel" in str(exc).casefold() else "failed"
        payload, error = {}, str(exc)
    with _NARRATION_JOBS_LOCK:
        job = _NARRATION_JOBS.get(job_id)
        if job is not None:
            job.update(status=state, result=payload, error=error, finished_utc=datetime.now(timezone.utc).isoformat())


@mcp.tool()
def hyperfame_narration_sections_status(project_folder: str) -> dict:
    """Read sectioned narration/transcription status without changing project files."""
    try:
        root, manifest_path = _resolve_narration_project(project_folder)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        sections = manifest.get("sections", [])
        if not isinstance(sections, list):
            raise ValueError("Narration manifest has an invalid sections list.")
        rows = []
        counts = {"total": len(sections), "completed": 0, "failed": 0, "missing": 0, "cancelled": 0}
        for row in sections:
            transcription = row.get("transcription", {}) if isinstance(row, dict) else {}
            status = str(transcription.get("status", "missing"))
            if status not in counts:
                status = "missing"
            counts[status] += 1
            rows.append({
                "section_id": row.get("section_id", ""),
                "audio_file": row.get("audio_file", ""),
                "transcript_file": row.get("transcript_file", ""),
                "transcription_status": status,
                "clip_after": row.get("clip_after"),
                "gap_after_ms": row.get("gap_after_ms", 0),
                "error": transcription.get("error", ""),
            })
        return {
            "success": True,
            "project": root.name,
            "manifest": str(manifest_path.relative_to(root)).replace("\\", "/"),
            "audio_status": manifest.get("status", "unknown"),
            "transcription_summary": manifest.get("transcription_summary", counts),
            "counts": counts,
            "sections": rows,
            "combined_transcript": manifest.get("combined_transcript", ""),
        }
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@mcp.tool()
def hyperfame_narration_retry_failed_transcripts(
    project_folder: str,
    model: str = "",
    language: str = "en",
) -> dict:
    """Start background Groq transcription for missing/failed sections only; valid transcripts and audio are reused."""
    try:
        root, manifest_path = _resolve_narration_project(project_folder)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        sections = manifest.get("sections", [])
        if not isinstance(sections, list) or not sections:
            raise ValueError("Narration manifest contains no sections.")
        from ..services.secure_settings import load_groq_key
        from ..engines.groq_transcriber import DEFAULT_GROQ_MODEL
        from ..services.pipeline import start_section_transcript_recovery_background

        api_key = load_groq_key()
        if not api_key:
            raise ValueError("Groq API key is not configured in HyperFame Settings.")
        selected_model = str(model or DEFAULT_GROQ_MODEL).strip()
        selected_language = str(language or "en").strip()
        if not selected_model or len(selected_model) > 120:
            raise ValueError("Provide a valid Groq transcription model.")
        if not selected_language or len(selected_language) > 20:
            raise ValueError("Provide a valid language code.")

        job_id = uuid4().hex
        with _NARRATION_JOBS_LOCK:
            _NARRATION_JOBS[job_id] = {
                "job_id": job_id,
                "project": root.name,
                "project_folder": str(root),
                "status": "queued",
                "events": [],
                "result": {},
                "error": "",
                "created_utc": datetime.now(timezone.utc).isoformat(),
                "finished_utc": "",
                "handle": None,
            }
        handle = start_section_transcript_recovery_background(
            root,
            api_key=api_key,
            transcription_model=selected_model,
            language=selected_language,
            progress=lambda event, ident=job_id: _record_narration_progress(ident, event),
        )
        with _NARRATION_JOBS_LOCK:
            _NARRATION_JOBS[job_id]["handle"] = handle
        handle.future.add_done_callback(lambda future, ident=job_id: _finish_narration_job(ident, future))
        _audit("hyperfame_narration_retry_failed_transcripts", {"project": root.name, "job_id": job_id})
        return {
            "success": True,
            "job_id": job_id,
            "status": "queued",
            "message": "Transcript recovery started in the background. Poll hyperfame_narration_transcription_job_status for progress.",
        }
    except Exception as exc:
        return {"success": False, "error": str(exc)}


@mcp.tool()
def hyperfame_narration_transcription_job_status(job_id: str) -> dict:
    """Read status and recent progress events for a background narration transcription job."""
    with _NARRATION_JOBS_LOCK:
        job = _NARRATION_JOBS.get(str(job_id))
        if job is None:
            return {"success": False, "error": "Unknown narration transcription job ID."}
        return {
            "success": True,
            "job_id": job["job_id"],
            "project": job["project"],
            "status": job["status"],
            "events": list(job["events"]),
            "result": dict(job["result"]),
            "error": job["error"],
            "created_utc": job["created_utc"],
            "finished_utc": job["finished_utc"],
        }


@mcp.tool()
def hyperfame_narration_cancel_transcription_job(job_id: str) -> dict:
    """Request cancellation of a running narration transcript recovery job."""
    with _NARRATION_JOBS_LOCK:
        job = _NARRATION_JOBS.get(str(job_id))
        if job is None:
            return {"success": False, "error": "Unknown narration transcription job ID."}
        handle = job.get("handle")
        if handle is None:
            return {"success": False, "error": "Narration job has not started yet."}
        if job["status"] in {"completed", "partial", "failed", "cancelled"}:
            return {"success": False, "error": f"Job is already {job['status']}."}
        job["status"] = "cancelling"
        handle.cancel()
    _audit("hyperfame_narration_cancel_transcription_job", {"job_id": str(job_id)})
    return {"success": True, "job_id": str(job_id), "status": "cancelling"}




# Register the native HyperFame Headless registry on this same FastMCP endpoint.
# The authenticated ChatGPT tunnel already launches this module, so no second
# tunnel or separate connection is needed.
from hyperfame.modules.headless_mcp.fastmcp_bridge import register_native_tools as _register_native_tools

HEADLESS_MCP_TOOL_NAMES = _register_native_tools(mcp)
_audit("native_headless_mcp_registered", {"tool_count": len(HEADLESS_MCP_TOOL_NAMES)})


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
