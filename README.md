# HyperFame Studio

HyperFame is a modular Windows desktop application with a separately maintained FastAPI website. The desktop app, website, imported source snapshots, and optional upstream integrations have distinct boundaries.

## Repository layout

- `src/hyperfame/` — desktop application, shared core, UI, feature modules and integrations.
- `hyperfame-web/` — independent FastAPI website, deployment assets, reused website modules and website tests.
- `requirements/` — canonical desktop Python dependency sets.
- `docs/` — architecture, module, integration, migration and development documentation.
- `scripts/` — repository maintenance and source-import utilities.
- `source_import/` — retained source snapshots used for reference and integration.
- `vendor/` — pinned upstream Git submodules; do not edit their contents as part of routine HyperFame cleanup.
- Root `requirements*.txt` files — compatibility entry points for existing setup commands.
- Root `MIGRATION_PLAN.md` — compatibility pointer to the canonical migration plan in `docs/migration/`.

## Desktop application

The current PySide6 application includes:

- Shared project, settings, media, transcript and timeline foundations.
- AI Video Studio with its original production workflow and engines.
- PowerShell MCP with the original tools and manual server/tunnel controls.
- C Builder as an isolated native workspace.
- Optional official HyperFrames integration.
- Optional Scene Builder GPU Worker ZIP preparation and remote-worker integration.

### Install

From the repository root on Windows:

```powershell
python -m pip install -r requirements/base.txt -r requirements/ai-video-studio.txt -r requirements/powershell-mcp.txt
```

For optional UI Automation, browser automation and OCR dependencies:

```powershell
python -m pip install -r requirements/advanced.txt
python -m playwright install chromium
```

OCR also requires the separate Tesseract application on PATH.

### Launch

```powershell
.\run.bat
```

Or run directly:

```powershell
$env:PYTHONPATH = "src"
python -m hyperfame
```

### Planned Windows installation experience

The intended end-user setup is a per-user installation under `%LOCALAPPDATA%\HyperFame\`, with the Git checkout and Python runtime kept off the Desktop and a **HyperFame Studio** shortcut created for one-click launch. Settings, logs and projects will remain separate from Git-managed application code so routine updates do not overwrite user work.

This installer/shortcut/updater experience is documented as a plan and is **not yet implemented**. See [Windows Installation Plan](docs/development/WINDOWS_INSTALLATION.md).

## Website

The independent website lives under `hyperfame-web/`. Its own dependencies, configuration, tests, deployment instructions and package metadata remain inside that directory. See [HyperFame Web README](hyperfame-web/README.md).

## Optional upstream components

- Official HyperFrames is pinned as the optional submodule at `vendor/hyperframes`.
- Original Scene Builder source is pinned at `vendor/scenebuilder` for the unchanged Concat project ZIP packager.

Initialize submodules only when needed:

```powershell
git submodule update --init --recursive
```

Neither submodule is required to launch the base desktop application. Preserve the pinned revisions and original GPU Worker/ZIP compatibility.

## Documentation

Start at [Documentation Index](docs/README.md). It links to architecture, module, integration, migration and development references.

## Compatibility and scope

- The desktop app and website are separate applications with separate dependency sets.
- The website migration remains isolated under `hyperfame-web/`.
- The original AI Video Studio source snapshot remains under `source_import/AI_Video_Studio/`.
- The GPU Worker implementation and its accepted ZIP format are not changed by repository organization.
- HyperFrames remains optional and independently managed.
- Root dependency filenames remain available as compatibility wrappers.

See [Implementation Status](docs/development/IMPLEMENTATION_STATUS.md) for implemented features and known gaps.
