# PowerShell MCP — Advanced Windows AI Operator

A Windows MCP server for PowerShell, desktop control, UI Automation, a managed Chromium browser, OCR, system diagnostics, advanced file operations, and bounded verified workflows. It retains the original tools and the Start/Stop tunnel control panel with Windows DPAPI-protected Runtime API key storage.

## Install

1. Extract this folder to a permanent location.
2. Run `start.bat` to create/use the AppData virtual environment, install the core MCP server, and open the control panel.
3. Run `install-advanced.bat` to install optional UI Automation, browser automation, and OCR Python packages, and provision Playwright Chromium.
4. Run `python tests\\self_test.py` from the `core` folder to run the lightweight registration and safe-file-operation tests.
4. For OCR, install the separate Tesseract OCR Windows engine and add `tesseract.exe` to PATH.

Core MCP tools continue to work if optional dependencies are not installed. Optional tools return setup instructions if their dependency is missing.

## ChatGPT Web tunnel control panel

Open the **Web Tunnel** tab:

1. Confirm the `tunnel-client.exe` path.
2. Enter your existing tunnel profile name (default `powershell-win`).
3. Enter your Runtime API key.
4. Keep **Remember API key securely** enabled and click **Save Key**, or use Start/Doctor to save it automatically.
5. Select **Run Doctor** or **Start Tunnel**.
6. Keep the control panel open while ChatGPT Web uses the connector.
7. Select **Open Dashboard** to open `http://127.0.0.1:8080/ui`.
8. Select **Stop Tunnel** to stop the process.
9. Select **Forget Saved Key** to delete the encrypted key.

### API key storage

The Runtime API key is encrypted using Windows DPAPI for the current Windows user and stored at:

`%APPDATA%\\powershell-mcp\\secrets\\control-plane-api-key.dpapi`

The file contains encrypted data, not a readable API key. The key is decrypted in memory only when Doctor or Start Tunnel needs it. The control panel does not write the plaintext key to logs or TOML configuration.

## Capability groups

### Original functionality retained
- `run_powershell`, `get_system_info`
- `list_directory`, `read_text_file`, `write_text_file`, `create_directory`
- `launch_application`, `get_processes`, `stop_process`
- `take_screenshot`, `get_screen_size`, `move_mouse`, `click_mouse`, `type_text`, `press_keys`, `scroll_mouse`
- `get_clipboard_text`, `set_clipboard_text`, `list_windows`, `focus_window`

### Windows UI Automation
- `list_ui_elements(window_title, max_depth, max_nodes)` — inspect a bounded UIA tree.
- `click_ui_element(window_title, name, automation_id, control_type)` — click only a uniquely matched enabled/visible control.
- `set_ui_text(window_title, text, name, automation_id)` — set text in a uniquely matched Edit control.

Requires `pywinauto` on Windows. Use `install-advanced.bat`.

### Managed browser automation
- `browser_launch`, `browser_close`
- `browser_navigate`, `browser_snapshot`, `browser_screenshot`
- `browser_click`, `browser_fill`
- `browser_list_tabs`, `browser_switch_tab`

The browser is a separate visible Chromium instance with an isolated profile, not your everyday Chrome profile. Only HTTP/HTTPS navigation is accepted. Install dependencies and Chromium with `install-advanced.bat`.

### Visual intelligence / OCR
- `ocr_screenshot(min_confidence, max_words)` — recognize visible screen text and return confidence scores and bounding boxes.

Requires `pytesseract` plus the separate Tesseract OCR Windows engine. OCR is best-effort and should be verified against the screenshot; it may misread text.

### System diagnostics
- `get_system_diagnostics()` — read-only CPU load, memory, disks, GPU, network adapters, OS build, and PowerShell version.
- `get_system_info()` and `get_processes()` remain available.

### Advanced file management
- `get_file_metadata`, `search_files`
- `copy_file`, `move_file`, `rename_file`
- `create_zip_archive`, `extract_zip_archive`

Copy/move/rename/archive/extract require explicit `confirm=true`. Overwriting requires an additional `overwrite=true`. ZIP extraction checks path traversal, symbolic links, entry count, and uncompressed size. There is no permanent-delete tool in this package.

### Bounded autonomous workflows
- `run_verified_workflow(steps, confirm_modifications, stop_on_error)`

Accepts 1–12 allowlisted steps, executes sequentially, returns per-step results, and stops on failure by default. It does not execute arbitrary Python or PowerShell strings. UI clicks/text entry, browser clicks/form fills, and file modifications require `confirm_modifications=true`. Supported actions: system info/diagnostics, directory listing/search, app launch, browser navigation/snapshot/click/fill, UI inspection/click/text entry, OCR, create/copy/move/rename files, ZIP create/extract, and bounded waits.

## Security notes

- `run_powershell` is intentionally powerful and executes with the Windows account's permissions. Treat it as administrator-equivalent if the account is elevated.
- UI Automation and mouse/keyboard tools interact with the active desktop session.
- Browser automation uses a separate managed browser context; do not use it for untrusted sites or sensitive sign-in flows unless you understand the risk.
- File modification tools require explicit confirmation arguments; no permanent-delete tool is included.
- Workflows are bounded to 12 allowlisted steps and do not accept arbitrary shell commands.
- Audit events are written to `%USERPROFILE%\\.powershell-mcp\\audit.jsonl`. Do not include secrets in tool arguments.
- Connect only to trusted ChatGPT workspaces/users and keep approval controls enabled where available. Do not expose the local MCP server directly to the public internet; use the authenticated outbound tunnel.

## Optional environment variables

- `POWERSHELL_MCP_TIMEOUT` — default command timeout (45 seconds).
- `POWERSHELL_MCP_MAX_OUTPUT` — maximum returned output characters (30000).
- `POWERSHELL_MCP_AUDIT_LOG` — custom audit log path.
- `CONTROL_PLANE_API_KEY` — optional environment fallback; the control panel supports DPAPI-encrypted storage.
