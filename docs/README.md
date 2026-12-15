# HyperFame Documentation

Use this index to find the canonical documentation. The independent website keeps its own documentation under `hyperfame-web/docs/`.

## Architecture
- [HyperFrames integration specification](architecture/HYPERFRAMES_INTEGRATION_SPEC.md)

## Modules
- [AI Video Studio and PowerShell MCP](modules/AI_VIDEO_STUDIO_POWERSHELL_MCP_INTEGRATION.md)
- [C Builder port and known gaps](modules/C_BUILDER_PORT.md)
- [Desktop UI shell](modules/FRONTEND_UI_SHELL.md)
- [Scene Builder MCP tools reference](modules/SCENE_BUILDER_MCP_TOOLS.md)

## Integrations
- [GPU Worker integration](integrations/GPU_WORKER_INTEGRATION.md)
- [HyperFrames engine integration](integrations/HYPERFRAMES_ENGINE.md)

## Migration
- [HyperFame migration plan](migration/MIGRATION_PLAN.md)

## Development
- [Implementation status](development/IMPLEMENTATION_STATUS.md)
- [Windows per-user installation and desktop shortcut plan](development/WINDOWS_INSTALLATION.md)

## Repository boundaries

- Desktop code: `src/hyperfame/`
- Website: `hyperfame-web/`
- Canonical desktop dependencies: `requirements/`
- Imported source snapshots: `source_import/`
- Optional upstream submodules: `vendor/`

The website's deployment, security, and operational documents remain in `hyperfame-web/docs/` and are not duplicated here.
