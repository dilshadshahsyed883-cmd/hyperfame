# Scene Builder GPU Worker integration

## HyperFame GPU Worker

This folder documents the separately deployed GPU Worker product and its compatibility contract with HyperFame Desktop. The desktop-side client and ZIP preparation adapter remain inside `HyperFame/Desktop/src/hyperfame/integrations/gpu_worker/`.

## Preservation boundary

The original Scene Builder repository is pinned as the Git submodule
Source/Scene-Builder at commit 75dda862fbb490ea945f6264af8227dd78b88f62.
The worker, project bundle packager, hybrid renderer, Dockerfile, dependency
pins, CUDA/CuPy, FFmpeg and NVENC implementation are not copied, patched,
renamed or replaced by HyperFame. The worker remains independently deployable.

Initialize the source after cloning HyperFame:

    git submodule update --init Source/Scene-Builder

The original GPU deployment remains the Scene Builder deployment. Build and
run it using its own cloud_render/scenebuilder/gpu/Dockerfile and deployment
instructions. Do not install the worker inside the HyperFame desktop process.

## HyperFame adapter flow

    HyperFame project
      -> integrations/gpu_worker/adapter.py
      -> native Concat concat.json
      -> original cloud_render.scenebuilder.project_bundle.pack()
      -> original bundle.json + project/concat.json + media/<sha256-id>.<ext>
      -> original project_bundle.restore() round-trip verification
      -> authenticated worker /api/validate
      -> resumable upload -> CUDA/NVENC worker -> MP4 download

The adapter writes a temporary Concat project and calls the original packer.
It does not implement or rename the ZIP manifest. The original packer owns
bundle version, render contract selection, media reference indexing, SHA256
checksums, archive members and restore semantics. The generated archive is
round-trip checked with the original restore function before it is offered for
upload.

The remote worker validation endpoint is mandatory before upload. A local ZIP
round-trip validates archive structure and media integrity; /api/validate
validates the Concat render schema against the connected worker image.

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
