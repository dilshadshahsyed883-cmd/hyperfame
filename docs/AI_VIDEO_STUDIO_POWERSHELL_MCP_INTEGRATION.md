# AI Video Studio + PowerShell MCP integration

## Integration layout

The original source is retained under `source_import/AI_Video_Studio/Core/` as the reference snapshot and is integrated as native package code under:

`src/hyperfame/modules/ai_video_studio/`

The imported package keeps the original separation between:

- `main.py`: original PySide6 production workspace and Windows MCP controls.
- `services/`: production pipeline, diagnostics, secure settings and tunnel/Codex control helpers.
- `engines/`: Project Scanner, Ratio Studio, Edge TTS, Groq transcription, NFL clip extraction and FFmpeg renderer.
- `powershell_mcp/`: original MCP server, capability manifest and registered tool implementations.

Imports are package-relative so the module remains isolated under `hyperfame.modules.ai_video_studio`. The HyperFame host embeds the original workspace instead of recreating its controls.

## Actual production functionality retained

- Project creation, saving, queueing, queue progress and cancellation.
- Project Scanner and Ratio Studio image preparation.
- Edge TTS narration generation and voice selection.
- Groq Whisper transcription with timestamped transcript output.
- Media JSON generation and the original NFL clip extraction engine, including parallel workers, retry handling and media caching.
- Randomized image/video assembly and FFmpeg MP4 rendering.
- Preview-before-export and CapCut draft-folder generation.
- Original settings, engine diagnostics and background pipeline entry points.

The original renderer explicitly reports captions/subtitles as disabled. The supplied production source is a first-pass automated assembly workflow, not a full nonlinear editor; it does not provide animated typography, manual multi-track editing, transitions or music-bed editing. HyperFame's separate transcript/timeline foundations remain independent.

## PowerShell MCP functionality retained

The original `powershell_mcp.server` FastMCP server and its tool registrations are integrated as a package. Capability groups include PowerShell execution, system information and diagnostics, file operations, process/application control, screenshots, mouse/keyboard and clipboard control, window management, optional Windows UI Automation, managed Chromium browser automation, OCR, and bounded verified workflows.

The local STDIO server is launched by a connected MCP host after Codex registration. HyperFame does not auto-start it. The original Web Tunnel panel retains explicit Start/Stop, Doctor, dashboard, and saved-key controls.

## Security

- Groq and Runtime API keys continue to use the original Windows DPAPI-backed storage locations.
- Plaintext API keys are not written to settings JSON or MCP audit logs.
- MCP audit records retain operational metadata; PowerShell command bodies and browser URL query strings are omitted.
- Existing file-modification confirmation and bounded-workflow safeguards are retained.
- MCP server and tunnel are manual-start only.

## Dependencies

Base AI Video Studio and PowerShell MCP dependencies:

```powershell
python -m pip install -r requirements-ai-video-studio.txt -r requirements-powershell-mcp.txt
```

Optional UI Automation, browser and OCR packages:

```powershell
python -m pip install -r requirements-advanced.txt
python -m playwright install chromium
```

OCR additionally requires the separate Tesseract OCR Windows application on PATH. FFmpeg/FFprobe are detected from PATH or provisioned by the original Windows clip-extractor runtime when needed.

## Source-only scope

This integration commit changes source and dependency documentation only. No tests, builds or executable packaging are run.
