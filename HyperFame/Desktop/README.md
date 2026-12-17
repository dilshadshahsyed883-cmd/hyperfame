# HyperFame Desktop

Native PySide6 desktop application.

## Product direction

HyperFame is intended to be one application with one unified Studio workspace, using the original AI Video Studio production workflow as its foundation. Script, narration, media, C Builder scene tools, captions, embedded browser preview and render/export are integrated into that workspace.

There is no user-facing multitrack Timeline Editor. Internal timing/project models may remain for engine interoperability. The browser preview is embedded inside the HyperFame window. PowerShell MCP is available only under Settings → Automation Control.

See [Unified Studio and Embedded Browser Preview](docs/architecture/UNIFIED_STUDIO_BROWSER_PREVIEW.md) for the approved architecture and implementation acceptance criteria.

## Install

From this directory on Windows:

    python -m pip install -r requirements/ai-video-studio.txt -r requirements/powershell-mcp.txt

Optional advanced integrations:

    python -m pip install -r requirements/advanced.txt
    python -m playwright install chromium

OCR also requires Tesseract installed separately and available on PATH.

## Run

    .\run.bat

Or:

    $env:PYTHONPATH = "src"
    python -m hyperfame

## Internal layout

- src/hyperfame/core/ — project, media, transcript, settings and timing foundations.
- src/hyperfame/ui/ — PySide6 shell and pages.
- src/hyperfame/modules/ — AI Video Studio and C Builder.
- src/hyperfame/integrations/hyperframes/ — optional official HyperFrames bridge.
- src/hyperfame/integrations/gpu_worker/ — native Concat adapter, worker-compatible ZIP packager, authenticated client and GPU Worker UI.
- requirements/ — canonical dependency sets.
- scripts/ — import and maintenance utilities.
- docs/ — architecture, module, integration, migration and development references.
- vendor/HyperFrames/ — optional pinned upstream HyperFrames submodule.

The HyperFame-owned GPU Worker container definition, build/release workflow and deployment documentation are maintained in the repository's `HyperFame/GPU-Worker/` directory. The upstream CUDA/NVENC implementation is checked out only into a temporary build workspace during image creation; the Desktop app does not import it or require it at runtime.

See [Desktop documentation](docs/README.md) and [GPU Worker build/deployment guide](../GPU-Worker/README.md).

## Headless MCP

HyperFame exposes a separate, GUI-free stdio MCP server for project, workspace filesystem and media operations. It uses the existing `hyperfame.project.json` format and does not start the PySide6 desktop shell.

Install the optional MCP transport from this directory:

    python -m pip install -r requirements/headless-mcp.txt

Run the server:

    $env:PYTHONPATH = "src"
    python -m hyperfame.modules.headless_mcp

On PowerShell, restrict filesystem access by setting `HYPERFAME_MCP_ROOTS` to one or more explicitly approved directories separated by the platform path separator. Without this variable, the server uses the per-user HyperFame Projects folder and an existing Desktop/Documents HyperFame workspace folder when present. Only existing roots are granted. Project creation must occur inside one of those roots.

Agents 2 and 3 must import `HeadlessServices`, `ToolRegistry` and `register_tools` from `hyperfame.modules.headless_mcp`, then register their own implemented handlers through the shared registry. Do not add GUI imports or create a second MCP server.

Run Agent 1 acceptance tests:

    $env:PYTHONPATH = "src"
    python -m unittest discover -s tests/headless_mcp -v

See [Headless MCP Integration Contract](docs/modules/HEADLESS_MCP_INTEGRATION_CONTRACT.md) for the service interfaces, tool catalogue, security rules and module boundaries.

## Runtime reliability

- The desktop application enforces one running Studio instance per user with a stale-lock-aware Qt lock. A second launch reports that the existing instance is already running instead of opening a competing workspace.
- Desktop diagnostics are written to `%APPDATA%/HyperFame/logs/studio.log` on Windows (the platform configuration directory elsewhere). The log rotates at 2 MiB and retains five backups.
- Unhandled main-thread and background-thread exceptions are captured in the same log.
- When the Headless MCP stdio connection closes, HyperFame requests cancellation of its active jobs, stops only subprocess trees started by that server, and closes only preview sessions owned by it. Unrelated user processes are never adopted or terminated.
