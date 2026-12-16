# HyperFame GPU Worker integration

## HyperFame GPU Worker

This folder documents the separately deployed CUDA/NVENC GPU Worker service and
its compatibility contract with HyperFame Desktop. The desktop-side client,
Concat manifest adapter, and ZIP packager live inside
`HyperFame/Desktop/src/hyperfame/integrations/gpu_worker/`.

## Independence boundary

HyperFame Desktop owns its GPU ZIP packaging implementation. It does not import
Scene Builder Python modules, initialize a Scene Builder submodule, run Git to
download packaging code, or require Scene Builder source files at export time.

The separately deployed GPU Worker remains an independent service. Its HTTP
API, CUDA/NVENC renderer, container image, and existing version-1 Concat bundle
contract are preserved. HyperFame's native packager must remain compatible with
that worker contract; it must not silently invent a new ZIP schema.

## Native ZIP contract

HyperFame prepares a version-1 ZIP with these entries:

- `bundle.json` — version, project filename, media references and render contract.
- `project/concat.json` — native Concat project JSON.
- `media/<sha256-id>.<ext>` — each unique referenced media file.

The control manifest uses the worker's existing fields:

- `version: 1`
- `project_file: concat.json` (legacy `wolfcut.json` remains readable)
- `references[]` with media index, archive member, SHA-256 and byte size.
- `render_contract.id: concat-cuda-hybrid-v1`
- `render_contract.version` selected for the project features.

The packager verifies source media while writing, then restores the generated
ZIP into a temporary directory and checks the project/media references and
checksums before making the ZIP available for upload. Existing project files
and source media are never modified.

## HyperFame adapter flow

    HyperFame project
      -> integrations/gpu_worker/adapter.py
      -> native Concat concat.json
      -> integrations/gpu_worker/packager.py
      -> worker-compatible bundle.json + project/concat.json + media/*
      -> native restore/checksum round-trip verification
      -> authenticated worker /api/validate
      -> resumable upload -> CUDA/NVENC worker -> MP4 download

The adapter fails closed when a HyperFame feature cannot be represented by the
worker's native Concat schema. The remote worker's `/api/validate` endpoint
remains mandatory before upload. Local ZIP verification checks archive
structure, media references and SHA-256 integrity; remote validation checks the
manifest against the connected worker image.


## Worker API used

All routes below are the original worker routes. Authenticated requests use
Authorization: Bearer <RENDERER_API_TOKEN>.

- GET /health/ready — readiness, no authentication.
- GET /api/capabilities — API, render modes, source SHA and render contract.
- GET /api/diagnostics/gpu — FFmpeg/GPU engine diagnostics.
- GET /api/metrics/hardware — available NVIDIA hardware metrics.
- GET /api/config/concurrency — worker queue/concurrency information.
- POST /api/validate — validate native Concat project JSON before upload.
- POST /api/uploads/{job} — begin or resume a ZIP upload.
- GET /api/uploads/{job} — retrieve resumable upload status.
- PUT /api/uploads/{job}/chunks/{index} — upload a SHA256-checked chunk.
- POST /api/uploads/{job}/complete — verify and enqueue the completed ZIP.
- GET /api/jobs/{job} — job status.
- POST /api/jobs/{job}/cancel — request cancellation.
- GET /api/jobs/{job}/output — download the rendered MP4.

The upload adapter uses the worker-reported chunk size (8 MiB in the pinned
worker) and resumes already acknowledged chunks using the same job ID and ZIP
checksum. It does not create a replacement upload protocol.

## Dependencies and deployment

HyperFame's desktop requirements remain independent of CUDA and NVENC. The
original worker dependency pins remain in the submodule, including:

- cloud_render/scenebuilder/hybrid/requirements-codec.txt
- cloud_render/scenebuilder/hybrid/requirements-captions.txt
- cloud_render/scenebuilder/hybrid/requirements-asr.txt
- cloud_render/scenebuilder/gpu/Dockerfile

Do not merge these GPU runtime dependencies into the desktop requirements.
Deploy the pinned worker image on its existing NVIDIA-capable runtime. The
desktop stores the worker URL in HyperFame settings; the Bearer token is kept
in memory for the current app session and is not written to settings.

## Current adapter support boundary

Supported by the HyperFame core model:

- 1920x1080, 30 fps, SDR project settings.
- Referenced video, audio and JPEG/PNG image assets.
- Video/image/audio clips with timeline start, duration, source in-point,
  playback rate, volume and opacity.
- Track identity, order, visibility and mute state.
- Explicit native Concat render properties placed in a clip properties
  object, such as supported transitionIn, videoEffects, filters, speedCurve,
  keys, crop, mask, blend and viewport data. The original worker remains the
  final authority and rejects unsupported values.

Explicitly unsupported by this adapter:

- Other output resolutions, frame rates or non-SDR color spaces.
- Still-image formats other than JPEG and PNG.
- Text, overlay and shape clips; HyperFame's current core model does not yet
  contain the native Concat text/shape authoring contract.
- Unknown clip properties and custom transitions/effects that have not been
  expressed in the native Concat schema.
- Trailing blank timeline duration that is not covered by a clip.
- Any feature rejected by the original worker's /api/validate endpoint.

Unsupported data causes a visible compatibility error. The adapter does not
silently omit render-affecting properties. The UI's tracked queue lists jobs
submitted from this HyperFame installation because the original worker does
not expose a job-list route; it does not invent one.


## Progress visibility note

The pinned worker exposes resumable upload chunk progress and job-state
transitions, plus final render metrics such as rendered frames, render time
and average FPS. It does not expose a live render-percentage field or a
server-side job-list/log-stream route. HyperFame therefore shows upload
percentage, current job state, available final metrics and returned errors;
it does not fabricate render percentages or server log endpoints.
