"""Desktop shortcut entry point; no console, with explicit startup diagnostics."""
import ctypes
import os
import sys
import traceback
import winreg
from pathlib import Path


def main():
    root = Path(os.environ["LOCALAPPDATA"]) / "HyperFame"
    desktop = root / "app" / "HyperFame" / "Desktop"
    log_path = root / "data" / "logs" / "startup.log"
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_ulong)
    kernel.WaitForSingleObject.restype = ctypes.c_ulong
    kernel.ReleaseMutex.argtypes = (ctypes.c_void_p,)
    kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
    handle = kernel.CreateMutexW(None, False, r"Local\HyperFameDesktopMaintenance")
    locked = False
    try:
        if not handle:
            raise OSError("Unable to create HyperFame maintenance lock")
        locked = kernel.WaitForSingleObject(handle, 0) in (0, 0x80)
        if not locked:
            ctypes.windll.user32.MessageBoxW(
                0, "HyperFame is already running or being updated.", "HyperFame Studio", 0x40
            )
            return 1
        log_path.parent.mkdir(parents=True, exist_ok=True)
        # Keep bounded startup-log history; the application has separate runtime logs.
        if log_path.exists() and log_path.stat().st_size > 2 * 1024 * 1024:
            log_path.replace(log_path.with_suffix(".previous.log"))
        with log_path.open("a", encoding="utf-8", buffering=1) as log:
            sys.stdout = sys.stderr = log
            try:
                # Explorer may still hold the old PATH after a WinGet installation.
                paths = [os.environ.get("PATH", "")]
                for hive, key in ((winreg.HKEY_CURRENT_USER, "Environment"),
                                  (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
                    try:
                        with winreg.OpenKey(hive, key) as handle_key:
                            paths.append(os.path.expandvars(winreg.QueryValueEx(handle_key, "Path")[0]))
                    except OSError:
                        pass
                paths.append(str(Path(os.environ["LOCALAPPDATA"]) / "Microsoft" / "WinGet" / "Links"))
                managed_node = root / "runtime" / "node"
                if (managed_node / "node.exe").is_file():
                    paths.insert(0, str(managed_node))
                # OCR may be installed by WinGet without updating Explorer's PATH.
                ocr_folders = [Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Tesseract-OCR"]
                for key in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
                    if os.environ.get(key):
                        ocr_folders.append(Path(os.environ[key]) / "Tesseract-OCR")
                for folder in ocr_folders:
                    if (folder / "tesseract.exe").is_file():
                        paths.append(str(folder))
                os.environ["PATH"] = os.pathsep.join(paths)
                try:
                    chrome = Path((root / "data" / "chrome-path.txt").read_text(encoding="utf-8-sig").strip())
                    driver = Path((root / "data" / "chromedriver-path.txt").read_text(encoding="utf-8-sig").strip())
                    if chrome.is_file() and driver.is_file():
                        os.environ["HYPERFAME_CHROME_PATH"] = str(chrome)
                        os.environ["HYPERFAME_CHROMEDRIVER_PATH"] = str(driver)
                except (OSError, UnicodeError):
                    pass
                os.environ["HYPERFRAMES_NO_TELEMETRY"] = "1"
                os.environ["DO_NOT_TRACK"] = "1"
                sys.path.insert(0, str(desktop / "src"))
                os.chdir(desktop)
                from hyperfame.app import main as launch
                return launch()
            except Exception:
                traceback.print_exc(file=log)
                raise
            finally:
                sys.stdout = sys.__stdout__
                sys.stderr = sys.__stderr__
    except Exception as exc:
        ctypes.windll.user32.MessageBoxW(
            0, f"HyperFame Studio could not start: {exc}\nLog: {log_path}", "HyperFame Studio", 0x10
        )
        return 1
    finally:
        if locked:
            kernel.ReleaseMutex(handle)
        if handle:
            kernel.CloseHandle(handle)


if __name__ == "__main__":
    sys.exit(main())
