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
- src/hyperfame/integrations/gpu_worker/ — original-format bundle adapter and remote worker client.
- requirements/ — canonical dependency sets.
- scripts/ — import and maintenance utilities.
- docs/ — architecture, module, integration, migration and development references.
- vendor/HyperFrames/ — optional pinned upstream HyperFrames submodule.

The original AI Video Studio and PowerShell MCP reference source is stored separately at ../../Source/AI-Video-Studio/. The original Scene Builder source and GPU Worker packager are at ../../Source/Scene-Builder/.

See [Desktop documentation](docs/README.md) for module details and known migration gaps.
