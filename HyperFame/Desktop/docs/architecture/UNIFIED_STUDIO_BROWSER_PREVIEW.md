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

## Timeline Planner UI contract — JSON/MCP-first

The approved Timeline Planner surface is intentionally minimal:

- Show the active project summary and automatically discovered media-inventory status.
- Expose **Import Timeline JSON** as the only planner editing control.
- Do not expose separate Active Project, Media Library, Narration & Script, Scene Planning, Timeline Planner, Typography & Composition, or Motion & Keyframes editor tabs.
- Do not duplicate JSON-controlled project settings or MCP editing operations as manual GUI controls.
- Treat the active project's `hyperfame.project.json` as the source of truth. Timeline JSON is a portable import format.
- ChatGPT and other authorized MCP clients perform scene, media-reference, narration, caption, effect, requirement and keyframe changes through the registered HyperFame MCP tools.
- Media inventory scanning runs automatically when a project opens; stable asset IDs are used by imported timeline JSON and MCP operations.
- Keep underlying project models, validators, media scanning services and headless/MCP handlers intact. Hiding the redundant editor UI must not remove backend capabilities.

Do not reintroduce planner editor tabs or manual editing panels unless the user explicitly changes this product decision.

## 3. Native editing, keyframes and no multitrack timeline

HyperFame must provide its own **native editing and animation system** for ordinary projects. This is the default editing path and must not require HyperFrames, Node.js, a browser animation package or the HyperFrames submodule.

The native system owns the ordinary project-editing model, including scene/clip ordering, trimming and duration, media placement, text and image overlays, basic transitions, transform properties and simple property animation. Keep the project representation renderer-neutral and owned by HyperFame.

### Native keyframe animation

Provide an application-owned keyframe model and editor for common animated properties:

- Position X/Y.
- Scale X/Y.
- Rotation.
- Opacity.
- Where supported by the native object type: volume and other simple effect/text properties.
- Interpolation between keyframes, including linear and hold/step behavior.
- Common easing presets, with room for editable curves in a later iteration.

Keyframes must be stored in the native HyperFame project format with stable object/property references and deterministic time values. The native preview and default export path must interpret this data without calling HyperFrames.

### Editing UI boundary

The user-facing editor remains scene/object/property-oriented. **Do not add a visible multitrack video timeline.** Users edit ordinary content through the Studio composition/scene controls and the selected object's properties.

A compact, selected-object keyframe panel is allowed. It may show a local time ruler, property rows, keyframe markers, value controls and easing selection for the selected object. It must not become a general multitrack clip editor or reintroduce the removed Timeline Editor destination.

A simple playback seek bar inside the browser video preview is also allowed. It is a player control, not an editing timeline.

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

Expose one Render / Export area inside Studio. Native HyperFame editing and keyframe animation remain the default authoring system; they are not conditional on selecting a rendering engine. The user chooses an available export backend there:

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
- **Native Editing & Animation Core:** HyperFame-owned default editing/project model and keyframe system for ordinary work.
- **AI Video Studio:** source of the primary production workflow; preserve existing working functionality.
- **C Builder:** integrated scene/composition tooling, not a separate app window.
- **Preview controller:** shared browser-preview API and embedded browser panel.
- **HyperFrames adapter:** optional official upstream integration for advanced HTML-based compositions and animation workflows; never a requirement for ordinary editing.
- **GPU Worker adapter:** remote job client and original-format ZIP preparation.
- **PowerShell MCP:** settings-only automation service.
- **Website:** remains a separate FastAPI product; do not merge website UI/backend into the desktop process.

Heavy rendering, browser tooling and automation may run in separate managed processes where needed. “One application” describes the user experience and main window; it does not require every engine or service to run in the GUI process.

## 9. Implementation sequence

1. Audit the original AI Video Studio workspace and current HyperFame shell; identify reusable widgets, services and duplicate main-window/navigation code.
2. Make the AI Video Studio workflow the canonical Studio foundation without nesting a second main window.
3. Consolidate project selection and active project state.
4. Define and implement the HyperFame-owned native editing/animation model, including selected-object keyframe controls, without adding a multitrack timeline.
5. Move C Builder functionality into Studio as scene/composition tools; retain useful internal project models without exposing a multitrack timeline.
6. Remove the Timeline Editor, standalone HyperFrames, standalone GPU Worker and standalone PowerShell MCP destinations from user-facing navigation.
7. Move all PowerShell MCP controls to Settings → Automation Control.
8. Add the embedded browser preview controller/panel and project-safe local serving where required.
9. Connect C Builder and HyperFrames preview updates to the active project's browser preview.
10. Consolidate render/export controls and job status while preserving engine-specific adapters and the original GPU Worker ZIP format.
11. Test the base application without optional HyperFrames or GPU Worker services, then test each optional integration independently.

## 10. Acceptance criteria

- [ ] One HyperFame process/window is the normal user-facing desktop application.
- [ ] The original AI Video Studio production workflow remains available and functional.
- [ ] Ordinary editing uses HyperFame's own native editing/project model and does not require HyperFrames.
- [ ] Native keyframes support position, scale, rotation and opacity with deterministic interpolation.
- [ ] Keyframe controls are available for the selected object without introducing a visible multitrack timeline.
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


## 12. Simplified three-stage workflow and JSON-driven Planner

**Approved product workflow:** the Studio presents exactly three primary stages:

1. **Timeline Planner** — import or create Timeline JSON, manage the visual storyboard, inspect media assignments, configure requirements and record manual approvals.
2. **Preview** — review the active project's actual composition in the embedded browser preview.
3. **Export & Queue** — select an available renderer, run compatibility preflight, export or prepare the original GPU Worker ZIP, and monitor production jobs.

Production Tools and Creative Assets remain available as supporting tools inside the Planner stage. They are not separate primary workflow stages. The optional HyperFrames and GPU Worker controls remain inside Export & Queue. The top-level Studio navigation must not expose separate Production, Scenes & Media, Creative Assets, Browser Preview and Render & Export stages.

### Timeline JSON is authoritative

- The canonical project timeline is the JSON object stored at `hyperfame.project.json.timeline`.
- A standalone `hyperfame.timeline` version 1 JSON file provides import/export portability; it is a serialization of the same native model, not a second source of truth.
- The native timeline's `tracks` and `clips` arrays control scene order, start time, duration, track, media IDs, source trims, playback, audio gain, opacity, properties, captions and keyframes.
- The visual storyboard is derived from native timeline clips. Editing a card writes to the shared project timeline JSON.
- Import validates schema version, native timeline structure and all media IDs against the active project's media inventory before replacing the active timeline. It does not copy or move source media.
- Create New Timeline creates an empty native JSON timeline while preserving the project's media inventory and identity.
- The compact `timeline.scenes` form is accepted for hand-authored imports and is converted into the native track/clip model. Canonical exports use native tracks and clips.

### Requirements and approvals

Automatic requirements include visual-media presence, optional narration presence, duration bounds/tolerance, timeline structure, media references and known source-duration bounds. Manual approvals separately cover story flow, visual relevance, narration/captions and final review. The Planner reports Ready only when automatic checks pass and all manual approvals are current. A content fingerprint invalidates approvals after relevant timeline, media, narration, settings or requirement changes.

The detailed schema is documented in `docs/modules/TIMELINE_JSON_SCHEMA.md`.
