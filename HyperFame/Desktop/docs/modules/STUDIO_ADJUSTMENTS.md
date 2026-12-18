# Studio Adjustments
Studio now has four steps: Timeline Planner, Adjustments, Preview, Export Queue.

Each adjustment row has independent Image/Video targets, a modal preset/control selector, and Apply All. Selected presets cycle through chronological eligible clips; effects stack. Manual controls change only checked parameters. Existing titles/captions are styled only when they overlap selected visual media. Audio is not targeted.

The UI compiles native batch-edit operations and uses the same revision-bound dry-run/commit transaction as Headless MCP. It refreshes the active project after commit. The bundled GPU catalogue is taken from the SceneBuilder worker pin `c1998ec8d4c0e2a54b310222464d4fc6703bb2ea` (`cloud_render/scenebuilder/hybrid/gpu_ui_capabilities.json`); update it when changing the worker pin.

The available subset includes native numeric effect parameters, the 11 existing basic motion presets, LUTs, transforms, and two simple Canvas layouts (Cinema Frame and Editorial Panel). More elaborate Canvas layouts, curves, unsupported motion presets, and GPU text/font catalogue expansion still need upstream backend work. The browser preview and legacy local FFmpeg renderer do not implement every CUDA effect; use the native GPU worker for those effects. The integration test verifies persisted native manifest fields, not rendered pixel equality or live GPU execution.

Run the standalone integration test from Desktop:
```
PYTHONPATH=src python tests/test_studio_adjustments.py
```
