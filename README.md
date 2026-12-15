# HyperFame

A modular video-production platform organized into three products and a separate source archive.

## Repository layout

```text
hyperfame/
├── HyperFame/
│   ├── Desktop/       # Native PySide6 desktop application
│   ├── HyperFame-Web/       # Independent FastAPI website
│   └── GPU-Worker/    # Remote GPU Worker integration and deployment guide
│
├── Source/
│   ├── AI-Video-Studio/  # Original imported source snapshot
│   └── Scene-Builder/    # Pinned original source, including its GPU Worker
│
├── .gitmodules
├── .gitignore
└── README.md
```

The optional official HyperFrames submodule is kept with Desktop at `HyperFame/Desktop/vendor/HyperFrames`. Original source code is kept under `Source/`; integrated product code lives under its corresponding HyperFame product folder.

## 1. HyperFame Desktop

The PySide6 desktop app, shared project/timeline core, AI Video Studio integration, C Builder, PowerShell MCP, HyperFrames adapter and GPU Worker client live in `HyperFame/Desktop/`.

### Install and launch on Windows

```powershell
cd HyperFame\Desktop
python -m pip install -r requirements\ai-video-studio.txt -r requirements\powershell-mcp.txt
.\run.bat
```

Optional UI Automation, browser automation and OCR dependencies:

```powershell
python -m pip install -r requirements\advanced.txt
python -m playwright install chromium
```

OCR also requires the separate Tesseract application on PATH.

See [Desktop README](HyperFame/Desktop/README.md) and [Desktop documentation](HyperFame/Desktop/docs/README.md).

## 2. HyperFame Web

The independent FastAPI website is in `HyperFame/HyperFame-Web/`. Its dependencies, configuration, tests, authentication, deployment files and website documentation remain inside that product.

See [HyperFame-Web README](HyperFame/HyperFame-Web/README.md).

## 3. HyperFame GPU Worker

The GPU Worker is a separately deployed remote service. Desktop contains the compatibility adapter, original-format ZIP packager bridge, authenticated client and UI. The original worker runtime and its CUDA/NVENC implementation remain in the pinned Scene Builder source under `Source/Scene-Builder/cloud_render/scenebuilder/`.

See [GPU Worker guide](HyperFame/GPU-Worker/README.md).

## Source archive

- `Source/AI-Video-Studio/` retains the original AI Video Studio and PowerShell MCP source snapshot.
- `Source/Scene-Builder/` is the original Scene Builder repository pinned as a Git submodule. It includes the original Concat packager and GPU Worker implementation.

Initialize only the optional source required by the feature you intend to use:

```powershell
# Original Scene Builder packager for GPU ZIP preparation
git submodule update --init Source/Scene-Builder

# Official HyperFrames engine
git submodule update --init HyperFame/Desktop/vendor/HyperFrames
```

Neither submodule is needed for the base desktop application to launch.

## Documentation and status

- [Desktop documentation index](HyperFame/Desktop/docs/README.md)
- [Desktop implementation status](HyperFame/Desktop/docs/development/IMPLEMENTATION_STATUS.md)
- [Migration plan](HyperFame/Desktop/docs/migration/MIGRATION_PLAN.md)

The documented implementation status distinguishes committed source from features not yet ported. Do not assume a feature is complete merely because its source directory exists.
