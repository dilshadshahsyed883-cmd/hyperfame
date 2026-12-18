# HyperFame

A modular video-production platform organized into three products and a separate source archive.

## Repository layout

```text
hyperfame/
├── HyperFame/
│   ├── Desktop/       # Native PySide6 desktop application
│   ├── HyperFame-Web/ # Independent FastAPI website
│   └── GPU-Worker/    # HyperFame-owned CUDA/NVENC image and deployment
│
├── Source/
│   └── AI-Video-Studio/  # Original imported source snapshot
│
├── .github/workflows/ # CI and HyperFame GPU Worker image release
└── README.md
```

The optional official HyperFrames submodule is kept with Desktop at `HyperFame/Desktop/vendor/HyperFrames`. Integrated product code lives under its corresponding `HyperFame/` product folder. Original imported reference source is kept under `Source/`.

## 1. HyperFame Desktop

The PySide6 desktop app, shared project/timeline core, AI Video Studio integration, C Builder, PowerShell MCP, HyperFrames adapter and native GPU Worker client live in `HyperFame/Desktop/`.

### Install and launch on Windows

For one-click Desktop shortcut setup, prerequisites, and the repository-managed updater, follow the [Windows installation guide](HyperFame/Desktop/docs/development/WINDOWS_INSTALLATION.md). The installer and updater live in `HyperFame/Desktop/scripts/`.

For a manual development setup:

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

The HyperFame-owned CUDA/NVENC image definition, container smoke checks, build and publish documentation live in `HyperFame/GPU-Worker/`. Its GitHub Actions release workflow is `.github/workflows/hyperfame-gpu-worker-image.yml`.

The release workflow checks out the selected upstream worker source into a temporary build-only subdirectory under `HyperFame/GPU-Worker/upstream/`. It builds and validates the image, then publishes it under the HyperFame GHCR package name. The upstream checkout is not committed into HyperFame and is not needed by the Desktop application.

The Desktop-side project adapter, native ZIP packager, authenticated worker client and UI live in `HyperFame/Desktop/src/hyperfame/integrations/gpu_worker/`. Desktop dependencies remain independent of CUDA/NVENC runtime dependencies.

See [HyperFame GPU Worker guide](HyperFame/GPU-Worker/README.md).

## Source archive

- `Source/AI-Video-Studio/` retains the original AI Video Studio and PowerShell MCP source snapshot.
- `HyperFame/GPU-Worker/` owns the HyperFame GPU image build, release and deployment integration. Upstream renderer code is staged only during image builds; it is not treated as the HyperFame product directory.

## Documentation and status

- [Desktop documentation index](HyperFame/Desktop/docs/README.md)
- [Desktop implementation status](HyperFame/Desktop/docs/development/IMPLEMENTATION_STATUS.md)
- [Migration plan](HyperFame/Desktop/docs/migration/MIGRATION_PLAN.md)
- [GPU Worker build and deployment](HyperFame/GPU-Worker/README.md)

The documented implementation status distinguishes committed source from features not yet ported. Do not assume a feature is complete merely because its source directory exists.
