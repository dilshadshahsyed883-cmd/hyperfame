# HyperFame Studio — Python Desktop Edition

A Windows-first PySide6 desktop application combining the supplied AI Video Studio production pipeline with the supplied PowerShell MCP Windows automation server. The original production engines and MCP tool implementations are retained as separate Python packages inside one desktop application.

## Start on Windows

1. Extract the ZIP to a permanent folder.
2. Run `run.bat`.
3. The launcher creates/reuses `%LOCALAPPDATA%\AI Video Studio\.venv` and installs the combined core requirements.
4. The application opens with **Windows MCP** controls available in the sidebar. MCP and tunnel services are manual-start only; nothing is auto-started.

For optional UI Automation, managed Chromium browser automation, and OCR dependencies, run `install-advanced.bat`. OCR also requires the separate Tesseract OCR Windows application on PATH.

## Combined application

### AI Video Studio production features

- Project creation, saving, queueing, and queue progress.
- Project Scanner and Ratio Studio image preparation.
- Edge TTS narration generation.
- Groq Whisper transcription (transcription only; no AI scene plan).
- Integrated NFL clip extraction with parallel workers and retries.
- Randomized image/video assembly and FFmpeg MP4 export.
- Preview-before-export and CapCut draft-folder generation.

The existing workflow remains a first-pass automated video assembly tool, not yet a complete nonlinear editor. The current timeline page previews and exports the generated timeline; it does not yet provide full manual multi-track editing, animated typography, transitions, or music-bed editing.

### PowerShell MCP / Windows automation features

The `powershell_mcp` package retains the supplied MCP server and its registered tools:

- PowerShell execution and system information.
- File/folder listing, text file operations, and application/process controls.
- Desktop screenshots, mouse/keyboard, clipboard, and window controls.
- Windows UI Automation (optional `pywinauto`).
- Managed Chromium browser automation (optional `playwright` + Chromium).
- OCR / visual intelligence (optional `pytesseract` + Tesseract application).
- System diagnostics and advanced file operations.
- Bounded verified workflows (maximum 12 allowlisted steps).

File modifications through MCP tools require explicit confirmation. ZIP extraction rejects unsafe paths and duplicate destinations. There is no permanent-delete tool.

## Windows MCP page

- **Test MCP server** checks that the MCP package imports and registers.
- **Register in Codex** adds a local STDIO server entry to `%USERPROFILE%\.codex\config.toml`; an existing config is backed up to `.bak` before the first change.
- The local STDIO server is started by Codex (or another MCP host) when that client loads it. HyperFame Studio does not start it itself.
- **Start Tunnel / Stop Tunnel** controls the authenticated outbound `tunnel-client.exe` process manually.
- **Run Doctor** validates the configured tunnel profile.
- **Open Dashboard** opens `http://127.0.0.1:8080/ui` while the tunnel is running.
- Tunnel profile defaults to `powershell-win`; the profile file must already exist under `%APPDATA%\tunnel-client`.
- Runtime API key storage reuses the original PowerShell MCP DPAPI location: `%APPDATA%\powershell-mcp\secrets\control-plane-api-key.dpapi`. Plaintext keys are not written to `settings.json`, Codex TOML, or logs.

## Startup and security

- No MCP server or tunnel auto-starts when the desktop app opens.
- PowerShell MCP can execute commands with the current Windows account's permissions. Treat it as highly privileged and connect only trusted clients.
- Keep MCP approval prompts enabled. Do not expose the local MCP server directly to the public internet; use the authenticated outbound tunnel.
- Optional UI/browser tools interact with the active desktop or a separate managed browser. Review targets before consequential actions.

## Validation

Run the lightweight MCP self-test from `Core`:

```powershell
python tests\powershell_mcp_self_test.py
```

The test uses a stub MCP transport for registration checks and temporary folders for safe file-operation tests. It does not start a real MCP transport, access the user's files, launch a browser, or perform desktop actions.

## Current integration boundary

These two uploaded archives provide the AI Video Studio pipeline and PowerShell MCP automation package. They do not include the full Scene Builder source tree or the HyperFrames upstream repository contents. This combined desktop foundation is therefore the first migration layer; a native HyperFrames timeline/preview adapter and the remaining Scene Builder editor modules must be integrated in a subsequent stage rather than being represented as already complete.
