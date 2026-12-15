# HyperFame Studio UI Shell

## Status

The current committed UI shell is a modular PySide6 frontend. It includes a twelve-destination navigation shell and several sample-driven pages. The original AI Video Studio workspace is embedded through a host, while PowerShell MCP controls are accessible through that original workspace.

**The current shell is an implementation baseline, not the approved final product structure.** The approved target is documented in the Unified Studio and Embedded Browser Preview specification. That specification supersedes the standalone creative destinations and visible multitrack timeline described in the initial UI-shell phase.

## Approved target experience

- One native HyperFame desktop application and one main window.
- The original AI Video Studio production workflow is the foundation of the single Studio workspace.
- Script, narration, media, C Builder scene/composition tools, captions, typography, preview and export are integrated within Studio as panels, tabs or contextual tools.
- No separate top-level AI Video Studio, C Builder, HyperFrames or GPU Worker application/workspace.
- No visible multitrack Timeline Editor. Internal project/timing models may remain as implementation details for scene ordering and render-engine conversion.
- An embedded browser-based preview inside the HyperFame window, with playback, seek, refresh and full-screen controls.
- One Render / Export area with engine choices for the existing AI Video Studio/FFmpeg workflow, optional official HyperFrames and the remote GPU Worker.
- PowerShell MCP only under Settings → Automation Control. It is a background automation service, not a creative workspace or renderer.
- The website remains a separate FastAPI product.

## Existing UI elements and migration direction

| Existing element | Target treatment |
| --- | --- |
| Home / Projects | Keep as lightweight app-level destinations; use real project data |
| AI Video Studio | Make its original production workflow the canonical Studio foundation |
| C Builder | Integrate its scene/composition tools into Studio |
| HyperFrames | Move engine controls into Studio Render / Export and preview flow |
| GPU Worker | Move remote-worker controls into Studio Render / Export flow |
| PowerShell MCP | Remove from main navigation; place controls in Settings → Automation Control |
| Media Library | Integrate as a shared Studio media panel; a dedicated library view may remain as a utility if useful |
| Narration & Script | Integrate into the Studio workspace |
| Timeline Editor | Remove the visible multitrack editor and its navigation destination |
| Render & Export | Consolidate into one Studio export panel and queue |
| Settings / Logs | Keep as app-level utilities; MCP controls are nested under Settings |

## Initial shell implementation

The initial frontend phase delivered:

- Premium dark navy interface with violet/blue accents and reusable visual components.
- Top navigation with HyperFame branding, project selector, API Keys, Extensions, Settings and window controls.
- Home, Projects, AI Video Studio, C Builder, HyperFrames, PowerShell MCP, Media Library, Narration & Script, Timeline Editor, Render & Export, Settings and Logs destinations.
- Sample-driven script, voice, language, style, media collection, caption and typography controls.
- C Builder and Timeline Editor shared workspace.
- Media browser with sample assets and local search/filter.
- Program preview with local transport and scrubber controls.
- Properties panel for position, scale, rotation, opacity and effects.
- Multi-track timeline for video, narration, music and titles.
- HyperFrames composition preview, scene list, animation/effect controls and export configuration.
- PowerShell MCP connection dashboard, manual Start/Stop affordances and tool categories.
- Settings, logs and project management presentation pages.

These initial UI elements are not proof that their underlying production workflows are connected or complete. See Implementation Status.

## Explicit implementation gaps

- Replace sample-only project selectors, assets and dashboard metrics with real shared project data.
- Refactor the AI Video Studio host so HyperFame does not nest a second complete main window/navigation shell.
- Implement the embedded browser preview against the active project's real composition and assets.
- Integrate C Builder scene/composition workflows without exposing a multitrack timeline editor.
- Consolidate engine preflight, rendering, progress, cancellation and outputs in one export experience.
- Move all PowerShell MCP UI controls to Settings → Automation Control.
- Keep optional engines isolated so the base Studio launches without them.

The approved target specification defines security, lifecycle and acceptance requirements for the browser preview and local project serving.
