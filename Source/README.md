# HyperFame Source Archive

This folder contains original imported source and upstream source retained for compatibility and reference. It is separate from the integrated HyperFame product code.

## Contents

- `AI-Video-Studio/` — original AI Video Studio and PowerShell MCP source snapshot. The integrated application package is maintained separately in `HyperFame/Desktop/src/hyperfame/modules/ai_video_studio/`.
- `Scene-Builder/` — pinned original Scene Builder Git submodule. It contains the original Concat source, project ZIP packager and CUDA/NVENC GPU Worker implementation. HyperFame Desktop uses the original project packager without changing its ZIP contract.

Initialize the Scene Builder source when required:

```powershell
git submodule update --init Source/Scene-Builder
```

Do not edit the original source as part of ordinary HyperFame product development. Make changes in the relevant HyperFame product module unless an explicit upstream-source change is requested.
