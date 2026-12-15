# HyperFame Documentation

This index covers the Desktop product. HyperFame-Web documentation is maintained separately under ../../HyperFame-Web/docs/.

## Architecture
- [Unified Studio and Embedded Browser Preview](architecture/UNIFIED_STUDIO_BROWSER_PREVIEW.md)
- [Native Editing and Animation Engine](architecture/NATIVE_EDITING_ANIMATION_ENGINE.md)
- [HyperFrames integration specification](architecture/HYPERFRAMES_INTEGRATION_SPEC.md)

## Modules
- [AI Video Studio and PowerShell MCP integration](modules/AI_VIDEO_STUDIO_POWERSHELL_MCP_INTEGRATION.md)
- [C Builder port and known gaps](modules/C_BUILDER_PORT.md)
- [Desktop UI shell](modules/FRONTEND_UI_SHELL.md)
- [Scene Builder MCP tools reference](modules/SCENE_BUILDER_MCP_TOOLS.md)

## Integrations
- [GPU Worker integration and deployment guide](../../GPU-Worker/README.md)
- [HyperFrames engine integration](integrations/HYPERFRAMES_ENGINE.md)

## Migration
- [HyperFame migration plan](migration/MIGRATION_PLAN.md)

## Development
- [Implementation status](development/IMPLEMENTATION_STATUS.md)
- [Windows per-user installation and desktop shortcut plan](development/WINDOWS_INSTALLATION.md)

## Repository boundaries

- Desktop application code: src/hyperfame/ (relative to HyperFame/Desktop/).
- Website: HyperFame-Web/ (relative to HyperFame/).
- Canonical desktop dependencies: requirements/.
- Imported original source: ../../Source/.
- Optional HyperFrames submodule: vendor/HyperFrames.
- Original Scene Builder source submodule: ../../Source/Scene-Builder.

The HyperFame-Web deployment, security and operational documents remain in ../../HyperFame-Web/docs/ and are not duplicated here.
