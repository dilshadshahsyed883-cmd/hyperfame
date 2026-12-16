# AI Video Studio + PowerShell MCP integration

## Product placement decision

HyperFame is one desktop application with one main window and one unified Studio workspace. The original AI Video Studio production workflow is the foundation of that Studio.

PowerShell MCP is **not** a separate application, creative workspace, editor or rendering engine. Its user-facing controls belong only under **Settings → Automation Control**. Do not expose a PowerShell MCP top-level navigation item, Home quick-launch card or Studio creative tab.

The MCP server remains a background Windows automation service. Preserve its existing manual Start/Stop behavior, connection diagnostics, tool permissions, secure credential handling and audit logging. When **Enable PowerShell MCP automation controls** is enabled and a valid tunnel path, tunnel ID and matching Runtime API key are saved, the ChatGPT tunnel automatically reconnects when HyperFame starts. The tunnel process is stopped cleanly when the app exits. Missing or mismatched credentials never trigger a key prompt during startup.

See the Unified Studio and Embedded Browser Preview architecture specification for the complete approved desktop architecture.

## Integration layout

The original source is retained under Source/AI-Video-Studio/Core/ as the reference snapshot and is integrated as native package code under:

src/hyperfame/modules/ai_video_studio/

The imported package keeps the original separation between:

- main.py: original PySide6 production workspace and Windows MCP controls.
- services/: production pipeline, diagnostics, secure settings and tunnel/Codex control helpers.
- engines/: Project Scanner, Ratio Studio, Edge TTS, Groq transcription, NFL clip extraction and FFmpeg renderer.
- powershell_mcp/: original MCP server, capability manifest and registered tool implementations.

Imports are package-relative so the module remains isolated under hyperfame.modules.ai_video_studio.

### Host integration requirement

The current AIStudioHost embeds the original AI Video Studio MainWindow as a child widget. Treat this as a transitional integration, not the desired final structure. Refactor reusable production widgets, services and workflows into the HyperFame Studio workspace so users see one application shell and one navigation system. Do not nest a second complete main window inside the HyperFame main window.

Preserve original production functionality during the refactor. Avoid rewriting working engines merely to make the UI look unified.

## Actual production functionality retained

- Project creation, saving, queueing, queue progress and cancellation.
- Project Scanner and Ratio Studio image preparation.
- Edge TTS narration generation and voice selection.
- Sectioned Edge TTS background generation: script markers split narration into independently synthesized MP3 sections, with bounded parallel generation and configurable speed/pitch/volume/gap settings.
- Clip-insertion markers use the format `[[CLIP_INSERT:S1C2;GAP_MS=1000]]`; the marker closes the preceding narration section and records the supporting clip ID and requested gap.
- FFmpeg joins original section MP3 streams with separately generated silence assets using audio stream copy; the combined output remains `Narration/narration.mp3` for existing renderer compatibility.
- Groq Whisper transcribes sections sequentially, preserves per-section word/segment timestamps, retries transient API/network failures, and builds a combined project-relative transcript with measured section offsets.
- Narration manifests and per-section transcript files are written atomically; the existing Production Queue receives section-level progress and cancellation through the original background pipeline.
- Media JSON generation and the original NFL clip extraction engine, including parallel workers, retry handling and media caching.
- Randomized image/video assembly and FFmpeg MP4 rendering.
- Preview-before-export and CapCut draft-folder generation.
- Original settings, engine diagnostics and background pipeline entry points.

The original renderer explicitly reports captions/subtitles as disabled. The supplied production source is a first-pass automated assembly workflow, not a full nonlinear editor; it does not provide animated typography, manual multi-track editing, transitions or music-bed editing. HyperFame's project and timing models may remain internal where required for interoperability, but the final user interface does not expose a multitrack timeline editor.

## PowerShell MCP functionality retained

The original powershell_mcp.server FastMCP server and its tool registrations are integrated as a package. Capability groups include PowerShell execution, system information and diagnostics, file operations, process/application control, screenshots, mouse/keyboard and clipboard control, window management, optional Windows UI Automation, managed Chromium browser automation, OCR, and bounded verified workflows.

The local STDIO server remains available through the Advanced PowerShell MCP controls. The authenticated ChatGPT tunnel client is automatically relaunched at startup only when automation is enabled and a matching saved credential is available; manual Connect/Disconnect remains available in Settings.

### Settings → Automation Control

Place these controls in the HyperFame Settings area only:

- Enable/disable automation integration.
- ChatGPT tunnel connection: tunnel-client.exe path, OpenAI tunnel ID, Runtime API key, Connect and Disconnect.
- Tunnel path and ID are persisted in HyperFame settings until changed.
- ChatGPT tunnel credentials are stored in Windows Credential Manager under the existing Concat ChatGPT tunnel credential, so a previously saved profile can be reused.
- A saved Runtime API key is reused only when its stored tunnel ID matches the current ID; entering a new key replaces the saved credential.
- Advanced MCP server controls, manual Start/Stop, current status and connection diagnostics.
- Tool capability and permission controls, Codex registration, audit logs and troubleshooting.

The MCP service must not be presented as a creative tool or rendering option.

## Preview and rendering boundaries

The approved Studio experience uses one embedded browser preview panel inside the HyperFame desktop window. It must preview the active project's real composition and assets; it must not open Chrome/Edge as the normal preview experience or substitute a static mockup.

The browser preview is distinct from PowerShell MCP's optional managed Chromium automation. MCP browser automation is an automation capability controlled from Settings; it is not the user's video-preview player.

Rendering remains in the unified Studio export flow. The existing AI Video Studio/FFmpeg workflow remains available as one engine path; optional HyperFrames and the remote GPU Worker are separate engine adapters. Do not conflate preview playback with final rendering.

## Security

- Groq and the legacy PowerShell MCP runtime API key continue to use Windows DPAPI-backed storage.
- The ChatGPT tunnel profile and Runtime API key use the existing persistent Windows Credential Manager credential shared with Concat.
- Tunnel path and ID are saved in HyperFame settings; the Runtime API key is never written to settings JSON or MCP audit logs.
- MCP audit records retain operational metadata; PowerShell command bodies and browser URL query strings are omitted.
- Existing file-modification confirmation and bounded-workflow safeguards are retained.
- The ChatGPT tunnel auto-reconnects only when automation is enabled and the saved tunnel profile has a matching secure Runtime API key; the separate Advanced PowerShell MCP controls retain their manual lifecycle.

## Dependencies

Base AI Video Studio and PowerShell MCP dependencies:

    python -m pip install -r requirements/ai-video-studio.txt -r requirements/powershell-mcp.txt

Optional UI Automation, browser and OCR packages:

    python -m pip install -r requirements/advanced.txt
    python -m playwright install chromium

OCR additionally requires the separate Tesseract OCR Windows application on PATH. FFmpeg/FFprobe are detected from PATH or provisioned by the original Windows clip-extractor runtime when needed.

## Source-only scope

This document describes integration boundaries and the approved target placement. It does not claim that the final unified Studio refactor or embedded browser preview has already been implemented.

## Sectioned narration MCP controls

The same MCP server exposes these additional HyperFame production controls:

| Tool | Purpose |
|---|---|
| `hyperfame_narration_sections_status` | Read section audio/transcript status and clip insertion metadata. |
| `hyperfame_narration_retry_failed_transcripts` | Start Groq transcription recovery in the background. |
| `hyperfame_narration_transcription_job_status` | Poll job status, progress events and transcript output paths. |
| `hyperfame_narration_cancel_transcription_job` | Request cancellation of a recovery job. |

Pass an absolute project folder path containing `project.json` and `Narration/narration_sections.json`. The Groq key is loaded from HyperFame's encrypted local settings; callers do not pass credentials. Jobs and their progress are retained in memory only for the lifetime of the MCP server process. Valid transcript files and generated narration audio are preserved during recovery.
