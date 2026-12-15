# HyperFame Unified Studio and Embedded Browser Preview

**Status:** Approved product direction / implementation specification  
**Target:** HyperFame Windows desktop application  
**Foundation:** Original AI Video Studio production workflow  
**Scope:** Desktop UX and integration architecture; this document does not claim the design is already implemented.

## 1. Product decision

HyperFame must behave as **one native video-production application**, with one main window and one unified creative workspace.

Use the original AI Video Studio as the functional and workflow foundation. Preserve its existing production capabilities instead of replacing them with a new sample-only interface or embedding a second complete application window inside the HyperFame shell.

The user should open one project, work through the production tools, preview the result in an embedded browser, and choose a rendering engine without manually moving between separate applications.

## 2. User-facing application structure

Keep the top-level application navigation intentionally small:

- **Projects** — create, open, search and manage real HyperFame projects.
- **Studio** — the single creative workspace and default destination.
- **Settings** — application configuration, integrations and Automation Control.
- **Logs / Diagnostics** — operational logs and troubleshooting, reachable from Settings or a restrained utility area.

Do not expose separate top-level applications or creative destinations for AI Video Studio, C Builder, HyperFrames, GPU Worker or PowerShell MCP.

Within the single Studio workspace, expose integrated tools as tabs, panels, contextual actions or dockable sections. Suggested functional areas:

- Script and story planning.
- Narration and voice generation.
- Media collection and asset management.
- Scene building and composition (C Builder functionality).
- Captions, typography and overlays.
- Embedded browser preview.
- Unified render and export controls.

The exact arrangement should follow the original AI Video Studio workflow where practical. Avoid a visual redesign for its own sake.

## 3. No visible editing timeline

The end-user interface must not show a multitrack timeline editor.

Remove or hide the top-level Timeline Editor destination, multi-track lanes, clip blocks, drag-between-track editing UI and timeline-specific sample dashboards. Do not add a replacement multitrack timeline elsewhere.

This is a UI/product decision, not a requirement to delete useful internal data structures. The existing renderer-neutral timeline/project representation may remain behind the scenes when required for project persistence, scene ordering, C Builder operations, HyperFrames conversion or GPU Worker compatibility. Keep it an implementation detail and do not make the user operate it directly.

A simple playback seek bar inside the browser video preview is allowed. It is a player control, not an editing timeline.

## 4. Embedded browser preview

The main Studio workspace must contain a browser-based preview panel **inside the HyperFame desktop window**. Do not launch the user's default Chrome or Edge as the normal preview experience.

### Preview experience

Provide:

- Embedded Chromium-based browser surface using a supported Qt/PySide integration (prefer Qt WebEngine if its Windows packaging and runtime are validated).
- Play and pause.
- Playback seek / current-time display.
- Full-screen preview.
- Reload / refresh.
- Preview resolution or aspect-ratio selection where supported.
- Clear loading, ready, missing-assets and error states.
- A way to reopen the preview panel without losing the active project.

The browser view is the preview surface for the current project's composition. It is not a static screenshot, sample image or unrelated website.

### Preview architecture

Create a small preview controller/provider interface owned by HyperFame. Engine-specific adapters prepare and update the preview:

- AI Video Studio / existing FFmpeg workflow: expose the best supported project preview without changing its existing rendering behavior.
- C Builder: publish scene/composition changes to the active project's preview representation.
- HyperFrames: use the official HyperFrames composition/runtime and its supported preview behavior, displayed inside the embedded browser surface.
- GPU Worker: remains a remote rendering service; do not imply that remote GPU rendering itself is the browser preview.

Do not reimplement HyperFrames' browser runtime or frame-capture pipeline. Check the installed upstream CLI/runtime version and use its supported project/preview interface. If a feature cannot yet provide a live preview, show a truthful unavailable/unsupported state rather than fake playback.

### Local preview serving and security

Where local project assets need HTTP serving, use a controlled loopback-only preview server:

- Bind only to localhost/loopback, not public network interfaces.
- Serve only files contained within the selected project or explicitly approved asset roots.
- Resolve and validate paths to prevent traversal outside allowed roots.
- Use a per-session or otherwise protected preview route/token if needed.
- Do not expose API keys, settings files, logs or arbitrary local filesystem paths.
- Restrict navigation to the current preview origin; handle external links through an explicit user action.
- Stop the preview server cleanly when the project or application closes.
- Keep preview cache and generated preview files outside the Git-managed source tree.

Validate that relative media paths, fonts, audio and browser assets resolve identically in preview and render. Report missing assets clearly.

## 5. Rendering engines are choices, not separate workspaces

Expose one Render / Export area inside Studio. The user chooses an available engine there:

1. Existing AI Video Studio / FFmpeg production workflow.
2. Official HyperFrames engine (optional).
3. Original Scene Builder remote GPU Worker (separately deployed service).

Keep engine adapters isolated behind a common render-job interface where practical. Display engine availability, preflight checks, progress, cancellation, logs, output location and final result in one queue.

Preserve the original GPU Worker implementation and accepted Concat ZIP format. HyperFame's adapter must prepare compatible archives; do not rewrite or simplify the remote CUDA/NVENC worker. Do not install the remote worker's CUDA/NVENC runtime into the desktop application.

Do not imply that all engines support identical project features. Each adapter must validate and report unsupported features before submission.

## 6. PowerShell MCP is Settings-only automation

PowerShell MCP is a background Windows automation service, not a creative workspace, editor, renderer or main navigation destination.

Expose it only under **Settings → Automation Control**. That settings panel may contain:

- Enable/disable integration.
- Manual server Start/Stop and current status.
- Tool permissions/capability controls.
- Connection and Codex registration diagnostics.
- Secure API-key/credential configuration.
- Tunnel controls where already supported.
- MCP logs and diagnostics.

Do not place PowerShell MCP in the main sidebar, Studio tabs, Home quick-launch cards or render-engine selector. Do not auto-start the MCP server or tunnel unless the user explicitly enables a separately documented startup option. Preserve existing security controls and DPAPI-backed secret storage.

## 7. Shared project context

All Studio tools must operate on one active HyperFame project context:

- One project identity and project root.
- Shared media/asset catalog.
- Shared script, narration and transcript data.
- Shared scene/composition order and metadata.
- Shared preview state.
- Shared render/export history and output paths.

Remove hardcoded sample project selectors and sample assets from production workflows. Sample/demo data may exist only in clearly labelled UI previews or tests.

Opening a project once should make it available to the Studio tools and render adapters. Do not require separate project-open dialogs in HyperFrames or GPU Worker pages during the normal workflow; engine-specific settings may remain in the export panel.

## 8. Architecture boundaries

- **Main application:** one PySide6 main window and one Studio workspace.
- **AI Video Studio:** source of the primary production workflow; preserve existing working functionality.
- **C Builder:** integrated scene/composition tooling, not a separate app window.
- **Preview controller:** shared browser-preview API and embedded browser panel.
- **HyperFrames adapter:** optional official upstream integration.
- **GPU Worker adapter:** remote job client and original-format ZIP preparation.
- **PowerShell MCP:** settings-only automation service.
- **Website:** remains a separate FastAPI product; do not merge website UI/backend into the desktop process.

Heavy rendering, browser tooling and automation may run in separate managed processes where needed. “One application” describes the user experience and main window; it does not require every engine or service to run in the GUI process.

## 9. Implementation sequence

1. Audit the original AI Video Studio workspace and current HyperFame shell; identify reusable widgets, services and duplicate main-window/navigation code.
2. Make the AI Video Studio workflow the canonical Studio foundation without nesting a second main window.
3. Consolidate project selection and active project state.
4. Move C Builder functionality into Studio as scene/composition tools; retain useful internal project models without exposing a multitrack timeline.
5. Remove the Timeline Editor, standalone HyperFrames, standalone GPU Worker and standalone PowerShell MCP destinations from user-facing navigation.
6. Move all PowerShell MCP controls to Settings → Automation Control.
7. Add the embedded browser preview controller/panel and project-safe local serving where required.
8. Connect C Builder and HyperFrames preview updates to the active project's browser preview.
9. Consolidate render/export controls and job status while preserving engine-specific adapters and the original GPU Worker ZIP format.
10. Test the base application without optional HyperFrames or GPU Worker services, then test each optional integration independently.

## 10. Acceptance criteria

- [ ] One HyperFame process/window is the normal user-facing desktop application.
- [ ] The original AI Video Studio production workflow remains available and functional.
- [ ] No separate AI Video Studio application window is opened from inside HyperFame.
- [ ] No visible multitrack timeline editor or Timeline Editor navigation exists.
- [ ] A simple playback seek control may exist inside the preview player.
- [ ] Browser preview is embedded inside the HyperFame window; it does not normally open Chrome/Edge externally.
- [ ] Preview displays the active project's actual composition/assets and reports errors honestly.
- [ ] Script, narration, media, C Builder scene tools, captions and export use the same active project.
- [ ] HyperFrames and GPU Worker are render/preview adapters, not separate creative applications.
- [ ] PowerShell MCP appears only under Settings → Automation Control.
- [ ] MCP server/tunnel remain manual-start and existing credential/security protections are preserved.
- [ ] Original GPU Worker code and accepted ZIP format are unchanged.
- [ ] Website remains independent.
- [ ] Optional integrations can be unavailable without preventing the base Studio from launching.
- [ ] Tests cover project switching, preview lifecycle/path security, navigation policy, settings-only MCP controls and render adapter preflight.

## 11. Current implementation status

This document records the approved target architecture. It does not claim the embedded browser preview, unified Studio, navigation consolidation or settings-only MCP placement are already implemented. See the implementation-status document for the current committed-code baseline and the remaining work.
