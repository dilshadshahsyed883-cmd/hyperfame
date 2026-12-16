# HyperFame Headless Engines MCP

**Branch:** agent/headless-engines  
**Registration entry point:** hyperfame.modules.headless_engines.register.register_tools(registry, services)  
**Scope:** 44 Headless-compatible tools. No Live or Window backend and no PySide6 requirement.

## Architecture

This module is an adapter layer, not another editing or rendering engine.

- HyperFrames operations use the existing HyperFramesAdapter, project_sync and render_config modules. The official HyperFrames CLI owns composition validation, browser preview and video rendering.
- Narration uses the shared core transcript parser, existing Groq transcription engine and DPAPI-backed Groq key storage.
- GPU ZIP preparation reuses the existing gpu_worker.bundle.prepare_project_bundle and gpu_worker.adapter.build_concat_manifest. The pinned original Scene Builder project_bundle pack/restore implementation remains the archive authority.
- PowerShell execution uses the existing PowerShell MCP executable discovery and audit log. Each command requires explicit `confirm:true`; an injected host authorization callback is also honored. Execution remains limited to the current Windows user's OS permissions.
- Native export and native preview tools proxy to the pinned original Scene Builder `concat-mcp headless` process. The provider uses the existing C Builder Concat bridge to stage the current HyperFame timeline as a native `concat.json`; the original Concat API, concat-host, concat-export and concat-render crates perform all pixel rendering. No Python renderer or second editing engine is introduced.
- Asynchronous jobs are owned by this MCP process. Job IDs are not adopted from or applied to unrelated processes.

The module does not edit the central MCP server or registry. Agent 1's composition root must invoke this module's register_tools(registry, services) hook. It registers through the exact shared contract: registry.register(name, description, handler, input_schema). It accepts Agent 1's HeadlessServices dataclass, attaches an optional providers map without replacing shared services, and appends registered names to its capabilities list. It consumes the shared ProjectService, WorkspaceService and RevisionService; direct project-file access is retained only as a standalone test fallback.

## Tool inventory — 44

### Official HyperFrames — 18

1. hyperframes_doctor
2. hyperframes_project
3. hyperframes_context
4. hyperframes_prepare_sources
5. hyperframes_catalog
6. hyperframes_add
7. hyperframes_compose
8. hyperframes_motion_assert
9. hyperframes_check
10. hyperframes_media
11. hyperframes_captions
12. hyperframes_media_audit
13. hyperframes_render_status
14. hyperframes_render_cancel
15. hyperframes_preview_start
16. hyperframes_preview_status
17. hyperframes_preview_stop
18. hyperframes_render

The CLI's installed version is authoritative. Commands are launched as argument vectors, never through a shell. The project workspace is .hyperfame/hyperframes. Composition HTML and assets remain editable source files. Motion assertions use the upstream index.motion.json schema (duration plus assertions whose discriminator is kind: appearsBy, before, staysInFrame or keepsMoving). Render status is completed only after the process exits successfully and a non-empty output artifact is verified; PNG-sequence and HLS outputs are verified as directories.

The following Live-only tools are intentionally not registered: hyperframes_add_source, hyperframes_media_probe and hyperframes_media_filmstrip.

### Narration and transcription — 9

1. narration_sections
2. narration_transcribe
3. narration_status
4. narration_read
5. narration_normalization_preview
6. narration_import
7. narration_export
8. narration_cancel
9. narration_sync_plan

Transcripts are stored in the project under Narration/transcripts. Exact local transcript JSON is reused before any provider request. A missing transcript is sent to Groq only when confirmUpload:true is supplied. Word-level timing returned by the provider or supplied in imported JSON is preserved. SRT/VTT imports preserve cue timing and are not represented as word-timed data. When sourceClipId is known, caption and sync plans map source timestamps through the clip's source-in and playback-rate into timeline time. Import/export are project-local; source files are not modified. Groq calls require the existing AI Video Studio optional dependencies (requirements/ai-video-studio.txt); transcript read/import/export can be used without making a provider request.

Cancellation is cooperative around transcription requests. An in-flight HTTP request cannot be forcefully interrupted by the current Groq helper; cancellation is observed before or after the provider call.

Narration clip discovery is deliberately explicit: an audio clip must be on a track whose name contains Narration or have properties.role set to narration. This avoids treating music and sound effects as spoken narration.

### GPU package preparation — 3

1. gpu_zip_prepare
2. gpu_zip_status
3. gpu_zip_cancel

The preparation path saves the current in-memory HyperFame project, converts it with the existing native Concat manifest adapter, then launches a cancellable child process that calls the original pack/restore implementation and verifies a round trip. It refuses to overwrite an existing archive.

This path does not call GPUWorkerClient, upload a ZIP, create a remote job or start a GPU render. The original worker source and its expected archive format are not modified. If the original Scene Builder source submodule is not initialized, the existing bundle adapter reports that dependency instead of substituting a new ZIP implementation.

The original packer remains synchronous and unchanged, but it runs in a separate process. Cancellation terminates only that package process tree and removes any partial destination archive after the process has stopped.

### PowerShell automation — 3

1. powershell_execute
2. powershell_status
3. powershell_stop

The command is launched asynchronously using the executable discovered by the existing PowerShell MCP module. Every execution requires `confirm:true` and invokes the optional shared `authorize`/`authorize_tool` callback when the host supplies one. The existing audit logger records the tool, command length and timeout; command text is not copied into the audit entry. Status returns output and exit state. Stop terminates the process tree created for that job.

These tools execute with the current user's OS permissions and do not create another PowerShell MCP server. They require the existing PowerShell MCP optional dependencies (requirements/powershell-mcp.txt) and an installed PowerShell executable.

### Native export and preview — 11

1. export_start
2. export_status
3. export_wait
4. export_cancel
5. preview_frame
6. preview_frames
7. media_visual_previews
8. preview_frames_start
9. preview_frames_status
10. preview_frames_cancel
11. preview_frames_resume

These tools use the automatically attached `providers["export_preview"]` adapter when the pinned native Concat binary is bundled or the upstream Rust workspace and Cargo are available. A host-supplied provider may still be injected using `services.headless_backend`, `providers["export_preview"]`, or the compatible backend aliases. All 11 capabilities must be advertised before registration; no placeholder handlers are exposed.

The built-in adapter launches the original `concat-mcp headless` server over stdio, opens a revision-specific staging project, and forwards the exact original Concat MCP tool calls. It resolves each media path through Agent 1's WorkspaceService and restricts the upstream process's `CONCAT_MCP_ROOTS` to the authorized project root (or exact media-parent roots for source previews). Export and preview jobs remain attached to their owning upstream process so status, wait, cancel and resume continue to address the same job.

`preview_frames` and `preview_frames_start` translate HyperFame's width/height options to the upstream maxSide option. `preview_frames_resume` maps sourceJob to the original Concat job field; `media_visual_previews` maps maxFrames to framesPerVideo. Export status is verified against the actual output file. Inline PNG preview content is preserved and counted before preview completion is marked verified. Cancellation is reported as confirmed only after the upstream job status says cancelled.

## Services contract

Project operations require the project to be open through Agent 1's ProjectService. The module uses projects.get/save for the active in-memory project, workspace.resolve for authorized paths, and revisions.read for canonical revision tokens. Direct core.project.load_project/save_project access is retained only as a standalone test fallback. The module does not create parallel project, workspace or revision services.

Optional service entries:

| Service key | Purpose |
| --- | --- |
| hyperframes_adapter | Existing official HyperFramesAdapter instance |
| hyperframes_feature | Existing optional HyperFramesFeature; its adapter is reused |
| settings | Existing SettingsStore, used to read the configured CLI path |
| authorize / authorize_tool | Existing host authorization callback for sensitive tool calls |
| providers["export_preview"] | Automatically attached original Concat MCP adapter, or a host-supplied compatible provider |
| concat_mcp_command | Optional full executable command argument list, mainly for tests and custom packaging |
| concat_mcp_executable | Optional path to a prebuilt concat-mcp binary |
| headless_backend | Optional host-supplied native export/preview backend |
| concat_backend, native_backend, export_preview_backend | Compatible aliases for the same shared native backend |

The 11 native export/preview operations are conditionally registered only when the original Concat MCP executable is available (or the pinned Rust workspace can be built with Cargo), or when a compatible host provider is injected. Without either, 33 tools are registered and the 11 remain documented but are not advertised.

## Job and completion rules

- HyperFrames render jobs, narration jobs, GPU ZIP jobs and PowerShell jobs have process-local job IDs.
- Process cancellation targets only the process tree started by this module.
- GPU ZIP status explicitly reports remoteRenderStarted:false.
- Export/render jobs are not marked completed merely because a start call returned a job ID.
- Export output and HyperFrames render output must be verified before completed status is returned.
- Preview batches remain in verifying if their expected frame artifacts cannot be found.

## Tests

The test module is HyperFame/Desktop/tests/test_headless_engines.py. It covers all 44 catalogue entries, conditional registration, Agent 1's registry contract, shared project-service integration, the original Concat MCP stdio proxy and export/preview job lifecycle, process-local cancellation, cancellable GPU package process delegation without remote rendering, transcript import/read/export and timeline mapping, HyperFrames environment checks, source preparation, local preview start/status/stop, render job lifecycle, composition mounting and motion assertions, output verification, and a real original pack/restore bundle-contract round trip. The branch workflow checks out submodules recursively and runs this test module.

Run from HyperFame/Desktop:

    python -m pytest tests/test_headless_engines.py

## Native Concat build and packaging

The application should bundle the upstream executable at `HyperFame/Desktop/bin/concat-mcp` (or `.exe`). Build it from the pinned Scene Builder submodule using the upstream locked Cargo workspace:

    cd HyperFame/Desktop
    python scripts/build_concat_mcp.py

The build requires the Rust toolchain and the same native prerequisites used by the pinned upstream Concat workspace. When FFMPEG_DIR and ORT_DIR/ORT_LIB_LOCATION are supplied, the build script copies matching FFmpeg and ONNX runtime libraries beside the executable. The adapter also searches `HYPERFAME_CONCAT_MCP_EXECUTABLE`, `Desktop/bin`, the upstream Cargo target directories and PATH. Runtime compilation is opt-in only: set `HYPERFAME_BUILD_CONCAT_MCP=1` to allow a first-use Cargo build. Otherwise, the 11 tools stay unregistered until the binary is built. Packaged deployments should build it ahead of time and ship the binary; they should not require end users to install Cargo. The `headless-concat-native.yml` workflow builds and smoke-tests the Windows x64 executable, then publishes a `concat-mcp-win-x64` Actions artifact for packaging.

## Known integration gaps

1. Agent 1's current central `server.create_registry()` registers its own tools; Agent 1 must call this module's `register_tools(registry, services)` hook to expose Agent 3's 44 tools through the shared stdio server. This branch intentionally does not modify the central server or registry.
2. Agent 1's current stdio transport serializes every handler result as a single `TextContent` JSON string. This provider preserves upstream PNG image blocks in its structured result, but Agent 1 must promote those blocks to MCP image content for native previews to display as images in compatible clients. This branch intentionally does not change the central transport.
3. Packaged builds must include the platform-matched original `concat-mcp` executable. If neither a binary nor an explicitly enabled Cargo build environment exists, the 11 native export/preview tools remain hidden rather than advertising placeholders.
4. The proxy lifecycle is covered by a fake stdio MCP server in CI; the Windows native build workflow separately compiles the pinned Rust executable and smoke-tests its real headless tool catalogue. A full sample-media render remains a separate end-to-end validation.
5. The three Live-only HyperFrames tools remain excluded by design.
6. GPU ZIP cancellation terminates the package subprocess; the original synchronous packer remains unchanged and is not modified to add internal cancellation hooks.
7. Narration cancellation cannot abort an already-running Groq HTTP request; it is observed before or after the provider call.
8. `narration_sections` currently discovers explicitly tagged narration audio and reuses local transcript sidecars. A persistent failed-source retry ledger is not yet implemented; `retry_failed` currently re-runs the selected source list and benefits from local transcript reuse.
9. HyperFrames progress exposes process state and streamed CLI log lines. Exact percentage/frame progress depends on the installed upstream CLI emitting parseable progress lines.

No merge to main is performed by this agent branch.
