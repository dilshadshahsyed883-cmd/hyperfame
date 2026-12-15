# HyperFame Studio — Optional HyperFrames Feature Module Specification

**Document type:** Architecture and functional requirements  
**Target repository:** [dilshadshahsyed883-cmd/hyperfame](https://github.com/dilshadshahsyed883-cmd/hyperfame)  
**Upstream engine:** [heygen-com/hyperframes](https://github.com/heygen-com/hyperframes)  
**Upstream revision audited:** 3a8ff7f672d9ccc7424709f274f2520235af7ee9 (main, 16 December 2026)  
**Target:** Windows desktop application, Python-first user experience

---

## 1. Purpose

HyperFame Studio is a standalone Python desktop application. **HyperFrames is an optional feature/module inside the application, not the foundation or mandatory rendering engine for the entire product.**

The base application and its existing AI Video Studio/FFmpeg workflow must remain usable when HyperFrames is not installed, is disabled, or fails its dependency checks. Users can enable the HyperFrames module when they need its HTML compositions, animation runtime, browser preview, validation or rendering capabilities.

Python owns the desktop workflow and application services. The optional HyperFrames module connects to the official upstream packages for the features it provides; it must not replace unrelated application modules or silently take over the default video pipeline.

The application should combine:
- A native desktop project and media-management experience.
- Narration-led documentary planning and AI-assisted editorial decisions.
- HyperFame-owned native editing and keyframe animation for ordinary projects.
- An optional HyperFrames adapter for advanced HTML-based composition, animation, preview and rendering.
- Optional MCP automation and cloud-render integrations.

The native editing and animation system is the default authoring path. HyperFrames must never become a mandatory dependency or silently replace the native project model. The approved Studio UI does not expose a multitrack editing timeline; native keyframes are edited through selected-object/property controls.

## 2. Repository audit and implementation status

At the time of this audit, the HyperFame repository contains:
- README.md
- MIGRATION_PLAN.md

The repository documentation describes a merged Python starter bundle delivered separately. That bundle is not present in the repository tree inspected for this specification. The repository contains an initial Python application foundation, but not the original AI Video Studio/PowerShell MCP source implementations or the complete Scene Builder source tree. The official HyperFrames source is declared as a Git submodule, not copied into the main source tree.

Therefore, this document is a verified integration blueprint, not a claim that all listed functionality is already implemented in HyperFame Studio.

The upstream HyperFrames repository is an active, separate Apache-2.0 project. It is included at `vendor/HyperFrames` as an optional Git submodule pinned to `3a8ff7f672d9ccc7424709f274f2520235af7ee9`. The submodule is not initialized or required for the base app. Initialize it only when developing the HyperFrames module (`git submodule update --init --recursive`). A separately installed CLI may also be used. Update the pin deliberately rather than silently tracking breaking changes.

## 3. Core architecture decision

### Python application layer

Python/PySide6 should own:
- Desktop window, navigation, panels, dialogs and user preferences.
- Project creation, opening, saving and recent-project history.
- Media-folder scanning, asset inventory, thumbnails and metadata.
- Narration import, transcript parsing and section management.
- AI provider configuration and editorial-planning requests.
- Selection budgets, user overrides and workflow orchestration.
- Job queue, progress display, cancellation and logs.
- Safe media copying/archiving and project recovery.
- MCP server lifecycle and Windows-specific integrations.

### Optional HyperFrames feature module

When the user enables this module, use upstream HyperFrames for:
- HTML/CSS/JavaScript composition source.
- Composition timing and runtime contract.
- Seekable animation playback.
- GSAP and supported animation adapters.
- Composition linting and validation.
- Browser preview and editor integration.
- Exact-time browser frame capture.
- Video encoding and audio mixing.
- Local and supported distributed/cloud rendering.

### Integration boundary

Keep HyperFrames behind a dedicated adapter and feature boundary. The base app must start and operate without the upstream repository, Node packages, browser runtime or HyperFrames CLI installed.

When the feature is enabled, the first integration should invoke the installed HyperFrames CLI from Python subprocesses. This is the smallest supported surface and avoids reimplementing the render pipeline. If HyperFrames is unavailable, disable only its feature page/actions and show a clear optional-dependency message; do not crash or block other workflows.

Add a small local Node.js bridge only when the HyperFrames feature needs programmatic access to the SDK or Producer APIs. The Python app must communicate with that bridge through a versioned JSON request/response contract. Do not attempt to import TypeScript packages directly into Python. Do not duplicate the Chrome capture, frame scheduling, FFmpeg encoding or audio-mix implementation in Python.

## 4. Upstream HyperFrames capabilities to expose

### 4.1 CLI and project lifecycle

Expose the relevant CLI operations through clear desktop actions:

| HyperFrames command family | Desktop action |
| --- | --- |
| init | Create a new HyperFrames project from a template |
| preview | Open the project in the browser-based Studio preview |
| check / lint | Validate the project and report errors or warnings |
| compositions | List compositions in the project |
| snapshot | Capture selected review frames |
| keyframes / timeline | Inspect or edit supported timing and animation data |
| render | Render a project to an output file |
| benchmark | Measure render performance |
| audio / normalize-audio | Inspect audio and perform supported audio normalization |
| doctor / browser / info | Diagnose Node, FFmpeg and browser setup |
| add / catalog | Add reusable catalog blocks and inspect available assets |
| transcribe / tts / beats | Expose supported speech, voice and beat workflows where configured |
| cloud / lambda / cloudrun | Optional remote or distributed rendering workflows |
| auth / share | Optional account-backed authentication and review sharing |

The installed CLI version is the authority for command names and flags. The app must check the installed version and use its help/schema output rather than assuming flags remain unchanged.

### 4.2 Composition document model

A HyperFrames composition is an editable HTML document, not a proprietary timeline JSON file.

The HyperFrames module must preserve the source HTML and its project assets. The composition root declares:
- A unique composition ID.
- Start time.
- Authored width and height.
- A finite duration, where required or appropriate.

Timed elements use ordinary HTML and HyperFrames data attributes, including:
- Element ID.
- Start time.
- Duration.
- Optional browser-editor track index.
- Source media and source in-point information where applicable.

Important implementation rules:
- HTML and CSS determine appearance.
- HyperFrames data attributes determine timing and media behavior.
- CSS z-index determines visual stacking order.
- data-track-index is a browser-editor lane/display hint; it is not a render-layer order or a no-overlap constraint.
- Keep media and required fonts inside the project where possible so preview and render use the same inputs.
- Preserve stable element IDs for editing and automation.

The Python app keeps its own project metadata and native timeline independent of HyperFrames. Only projects created/opened inside the optional HyperFrames module need to preserve valid HyperFrames HTML composition documents. Do not force every HyperFame project into the HyperFrames format.

### 4.3 Media support

The desktop media library should inventory and prepare:
- Video files.
- Still images.
- Audio files.
- Fonts and project assets.
- Nested composition references.
- Generated thumbnails and preview frames.

Provide:
- Folder import and rescanning.
- Search, filtering and sorting.
- File type, duration, dimensions, size and audio-stream metadata.
- Thumbnail/contact-sheet generation.
- Missing-file and invalid-reference detection.
- Duplicate warnings.
- Project-relative asset paths.
- Safe copy/import without modifying original source files.
- Used/unused tracking as HyperFame application metadata.

HyperFrames itself handles timed media playback and rendering inside its optional module. The Python layer provides the shared documentary-oriented asset library and editorial workflow; the existing FFmpeg workflow remains available independently.

### 4.4 Animation and motion graphics

GSAP is the primary documented animation runtime.

The HyperFrames module must support authoring or preserving:
- Paused GSAP timelines registered against the matching composition ID.
- Explicit tween positions and seek-safe animation patterns.
- Opacity and transform animation.
- Kinetic typography.
- Titles, lower thirds and captions.
- Camera-like movement and zooms.
- Animated charts, statistics and maps.
- Scene transitions and overlays.
- Nested compositions.
- Reusable composition/catalog blocks.

The upstream framework also documents adapter-based use of CSS animation, Lottie, Three.js, Anime.js, WAAPI and custom frame adapters. Availability and deterministic-seeking behavior must be tested per runtime and composition; do not assume every third-party animation is automatically frame-accurate.

For reliable output, animations must be seekable to arbitrary timestamps. Avoid relying on wall-clock-only animation or uncontrolled autoplay. Validate important frames using snapshots and actual renders.

### 4.5 Shader transitions and effects

Integrate the upstream shader-transition package where suitable.

Documented capabilities include:
- Scene-to-scene WebGL shader transitions.
- GSAP-driven transition timing.
- Named shader presets, including glitch, light-leak and domain-warp families.
- Crossfade fallback when a shader is omitted.
- A no-WebGL fallback in which the shader effect is not applied.

The app must report unsupported graphics capability clearly. It must not claim that a shader transition rendered successfully merely because the composition preview loaded.

### 4.6 Preview and playback

Inside the optional module, preview integration should:
- Launch and manage the upstream preview command.
- Open the local Studio URL from the desktop app.
- Track preview process state.
- Provide Start, Stop, Restart and Open Preview controls.
- Capture logs and surface startup errors.
- Avoid automatically starting preview or tunnels unless the user explicitly enables that behavior.

Optional embedded playback:
- Use the HyperFrames Player web component for composition playback.
- Support play, pause, seek, current time, duration and playback rate.
- Expose supported playback events.
- Preserve aspect ratio and fullscreen behavior where the host allows it.

The Player is a playback surface, not a replacement for the editor or render engine.

The upstream Studio package contains React editor components and contexts. Its individual components are not a drop-in standalone editor. If a custom embedded editor is required, first study the public component contracts and project-state requirements. Prefer the CLI preview workflow for the initial milestone.

### 4.7 Programmatic editing

When the optional module is enabled, use the upstream SDK through the Node bridge for structured source edits.

Expose supported operations such as:
- Open a composition.
- Find and inspect elements.
- Assign stable element IDs.
- Change text and styles.
- Change element attributes and timing.
- Add, edit or remove supported GSAP tweens.
- Set composition variables.
- Add or remove elements where supported.
- Group edits into batches.
- Undo and redo.
- Receive JSON patch/change events.
- Serialize and persist the updated HTML.

All AI-generated edits must target explicit element IDs and be validated before saving. Keep a backup/version history so an edit can be rolled back.

### 4.8 Audio and captions

The optional module may expose HyperFrames audio and CLI workflows for:
- Narration, music and sound-effect media.
- Timed audio placement.
- Source audio control.
- Repeated audio slots where supported.
- Volume and supported automation.
- Audio preparation, mixing and output muxing.
- Audio inspection and loudness normalization.
- Local transcription workflows and imported SRT/VTT captions.
- Caption generation and correction in the authoring workflow.

The Python app may add a narration-first editor:
- Import narration and transcript.
- Display timestamped sections and words.
- Associate visual scenes with narration intervals.
- Request AI caption/visual suggestions.
- Keep voice intelligible over music.
- Provide separate controls for music and effects.

Narration segmentation, keyword extraction, editorial media selection and AI scene planning are HyperFame application services unless a specific upstream HyperFrames command/API is verified to provide them. Do not mislabel these as built-in HyperFrames engine features.

### 4.9 Rendering and export

When the HyperFrames module is selected for a project, use the upstream CLI or Producer for complete HyperFrames rendering. This does not replace the application's existing FFmpeg-based export workflow.

Supported Producer output formats documented by upstream include:
- MP4.
- WebM.
- MOV.
- GIF.
- PNG sequence.
- HLS.

Expose relevant settings:
- Output location and filename.
- Frame rate.
- Resolution.
- Quality.
- Entry composition.
- Supported HDR options.
- Output format.
- Render progress and status.
- Logs and failure details.

The Engine is the lower-level option for applications that genuinely need to control exact frame capture, browser lifecycle or encoding. Prefer CLI or Producer for normal exports.

The render pipeline is based on a seekable browser page, Chrome/headless-shell and FFmpeg. Required runtime dependencies must be checked before rendering. Exact pixel identity can still vary with browser version, fonts, codecs, GPU behavior and host environment; pin dependencies for reproducibility.

### 4.10 Distributed and cloud rendering

Keep these as optional later integrations:
- HyperFrames Cloud.
- AWS Lambda distributed rendering.
- Google Cloud Run rendering.

Do not make cloud credentials mandatory for local desktop use. Show provider configuration, validation, progress and output retrieval only when a user enables a cloud backend.

## 5. Documentary workflow features owned by HyperFame

These are application-level features inspired by the existing HyperFame migration goals. They must use HyperFrames for the final composition and render.

### Project setup
- New documentary project.
- Project title, aspect ratio, resolution and frame rate.
- Narration and media-folder selection.
- Automatic project folder structure.
- Save, reopen, duplicate and recover projects.

### Narration workspace
- Import audio and transcript.
- Transcribe when a supported local or configured provider is available.
- Parse timestamped sections and words.
- Review and correct transcript text.
- Extract names, places, subjects and visual keywords.
- Set target documentary duration.

### Media intelligence
- Scan and index the chosen media libraries.
- Generate contact sheets and thumbnails.
- Let the user or configured AI inspect candidate visuals.
- Match assets to narration sections.
- Choose image/video distribution targets.
- Apply manual selections and exclusions.
- Flag missing coverage instead of silently inventing media.

### Editorial timeline
- Generate a scene plan from narration and selected assets.
- Let the user reorder scenes and adjust durations.
- Create valid HyperFrames HTML compositions from the plan.
- Use nested compositions for reusable intros, outros or complex scenes where appropriate.
- Keep original narration timing and source references.
- Preview the complete timeline before export.

### Project packaging and archive
- Keep project-relative assets portable.
- Record asset identity and source provenance.
- Track which assets are used by a generated project.
- Archive only after successful project validation and explicit user confirmation.
- Never delete original media as part of normal generation.
- Use a journal and rollback strategy for interrupted archive operations.

### Automation and MCP
Provide optional, explicit MCP tools for:
- Project status and inspection.
- Media inventory and contact sheets.
- Narration/transcript inspection.
- Editorial plan creation.
- Composition generation and validation.
- Preview start/stop/status.
- Render start/status/cancel.
- Export path and diagnostics.

Every mutating action must validate the project path, input IDs and current project revision. Return structured success or error results. Do not expose unrestricted shell execution through the MCP surface.

## 6. Proposed Python project structure

~~~text
HyperFameStudio/
  app/
    main.py
    ui/
      main_window.py
      project_page.py
      media_page.py
      narration_page.py
      timeline_page.py
      preview_page.py
      render_page.py
      settings_page.py
    core/
      project_manager.py
      project_state.py
      asset_index.py
      media_probe.py
      thumbnails.py
      transcript.py
      narration_analysis.py
      editorial_planner.py
      timeline_model.py
      composition_generator.py
      archive_manager.py
      job_manager.py
    integrations/
      hyperframes/
        feature_gate.py
        dependency_check.py
        cli_adapter.py
        node_bridge/
        player_adapter.py
      ai_providers/
      mcp_server/
    storage/
      database.py
      settings.py
      migrations/
    tests/
  examples/
  docs/
  scripts/
  requirements.txt
  README.md
~~~

This is a proposed target structure, not a claim that these files already exist.

## 7. Project data and compatibility rules

1. Keep the HyperFrames HTML composition as the renderable source of truth only for projects managed by the optional HyperFrames module.
2. Keep the main application's native project state and timeline independent in a versioned project metadata file and/or SQLite.
3. Store media references as project-relative paths wherever possible.
4. Preserve original source media and transcript files.
5. Record upstream HyperFrames version and render settings in project metadata.
6. Validate composition HTML before rendering.
7. Keep a backup before any automated source mutation.
8. Never silently rewrite unsupported attributes or animation runtimes.
9. When an upstream schema/API changes, fail with a clear compatibility error rather than producing a misleading project.
10. Provide a migration step for older HyperFame project metadata.

## 8. Security and reliability

- Keep local preview services bound to loopback by default.
- Do not expose the upstream Studio API publicly without a reviewed authentication and origin-protection design. The documented Studio API is unauthenticated and uses origin checks for state-changing requests.
- Treat imported HTML, JavaScript, external URLs and project files as untrusted input.
- Do not execute arbitrary shell commands supplied by an AI model.
- Use an allowlist of HyperFrames CLI commands and validated arguments.
- Keep API keys out of project files and logs.
- Store secrets using Windows-protected storage where available.
- Use subprocess timeouts, process-tree cleanup and explicit Stop controls.
- Make media archival reversible and non-destructive.
- Record render errors without exposing credentials or sensitive paths unnecessarily.

## 9. Development phases

### Phase 0 — repository and dependency baseline
- Confirm the merged Python starter ZIP is available.
- Inventory its actual files and tests.
- Verify the base Python/FFmpeg application independently.
- Treat Node.js, HyperFrames CLI and its browser runtime as optional dependencies.
- Pin the upstream HyperFrames revision for the optional module and capture compatibility test outputs.

### Phase 1 — desktop foundation
- Verify the PySide6 app starts and operates without HyperFrames installed.
- Preserve the AI Video Studio and PowerShell MCP functions already delivered in the starter bundle.
- Keep manual Start/Stop behavior for MCP and tunnels.
- Add an optional HyperFrames feature toggle and isolated dependency diagnostics.

### Phase 2 — optional HyperFrames module integration
- Enable the module only when selected by the user.
- Create a minimal HyperFrames project with the upstream CLI.
- Open preview.
- Run check/lint.
- Render a short test composition.
- Verify output, duration, dimensions, frame rate and audio.
- Implement the Python CLI adapter and process lifecycle.

### Phase 3 — media and narration workspace
- Implement media inventory and metadata.
- Add transcript import and timestamp parsing.
- Build narration sections and asset association.
- Add AI-assisted planning behind an explicit provider interface.

### Phase 4 — timeline and composition editing
- Build the PySide6 timeline model.
- Generate valid HTML compositions.
- Add preview synchronization.
- Integrate SDK edits through the Node bridge.
- Add captions, nested compositions, animation and transitions.

### Phase 5 — production rendering
- Add render presets, progress, cancellation and logs.
- Support output formats verified by the installed upstream version.
- Add audio checks and project packaging.
- Test long projects and interrupted jobs.

### Phase 6 — automation and distribution
- Add constrained MCP tools.
- Add optional cloud-render providers.
- Run regression tests.
- Package a Windows executable only after dependency and smoke tests pass.

## 10. Acceptance criteria

The first usable release is complete only when:

- The Python desktop application launches reliably on Windows without HyperFrames installed.
- The existing AI Video Studio/FFmpeg workflow remains usable with the HyperFrames feature disabled.
- The optional HyperFrames module detects and reports missing Node.js, HyperFrames CLI or browser dependencies without affecting the base application.
- When enabled, the HyperFrames module creates and opens a real HyperFrames project.
- The shared media library imports local media without damaging originals.
- The HyperFrames module generates a valid HTML composition with correct timing.
- The composition previews through HyperFrames.
- The upstream validator reports no blocking errors.
- A short HyperFrames test composition renders to a playable output file.
- Disabling or uninstalling the HyperFrames module does not break ordinary app projects or the existing FFmpeg workflow.
- Render progress, failure and cancellation are reported accurately.
- Project assets remain available after the project is moved to another folder.
- Automated edits can be backed up and reverted.
- Existing AI Video Studio and PowerShell MCP workflows remain functional.

## 11. Explicit non-goals

- Rewriting HyperFrames' renderer in Python.
- Making HyperFrames mandatory for application startup, project management or ordinary FFmpeg exports.
- Replacing the application's existing timeline and project model with HyperFrames HTML.
- Replacing its HTML composition contract with an invented timeline format.
- Claiming AI narration analysis or automatic editorial selection is an upstream engine feature.
- Assuming every React Studio component can be embedded without its state/context.
- Assuming every browser animation or external dependency is deterministic.
- Claiming GPU acceleration is available without a runtime capability check and a verified render test.

## 12. Upstream references

- HyperFrames repository: https://github.com/heygen-com/hyperframes
- Pinned upstream revision: `3a8ff7f672d9ccc7424709f274f2520235af7ee9`
- Local optional submodule path: `vendor/HyperFrames`
- Upstream README and package map: https://github.com/heygen-com/hyperframes/blob/main/README.md
- Developer overview: https://github.com/heygen-com/hyperframes/blob/main/docs/developers/overview.mdx
- HTML composition schema: https://github.com/heygen-com/hyperframes/blob/main/docs/reference/html-schema.mdx
- CLI package: https://github.com/heygen-com/hyperframes/tree/main/packages/cli
- Core package: https://github.com/heygen-com/hyperframes/tree/main/packages/core
- SDK package: https://github.com/heygen-com/hyperframes/tree/main/packages/sdk
- Studio package: https://github.com/heygen-com/hyperframes/tree/main/packages/studio
- Player package: https://github.com/heygen-com/hyperframes/tree/main/packages/player
- Engine package: https://github.com/heygen-com/hyperframes/tree/main/packages/engine
- Producer package: https://github.com/heygen-com/hyperframes/tree/main/packages/producer
- Shader transitions: https://github.com/heygen-com/hyperframes/tree/main/packages/shader-transitions
- Rendering infrastructure: https://github.com/heygen-com/hyperframes/blob/main/docs/deploy/overview.mdx

**License note:** The upstream HyperFrames repository identifies itself as Apache-2.0. Preserve its LICENSE and third-party notices when integrating or redistributing upstream code. HyperFame's own code and the separately supplied starter components must retain their applicable licenses.
