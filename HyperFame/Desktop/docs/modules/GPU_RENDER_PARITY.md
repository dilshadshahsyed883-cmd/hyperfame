# HyperFame ↔ Scene Builder CUDA/NVENC parity

HyperFame does not maintain a second video renderer. It converts the active
Python timeline into the native Concat manifest, packages the same versioned
GPU bundle, and targets the same Scene Builder CUDA hybrid worker.

## Rendering path

- NVDEC decodes supported SDR video sources onto NVIDIA GPU surfaces.
- CuPy/CUDA performs frame fitting, transforms, masks, compositing, native
  effects, transitions, captions and other supported picture operations.
- CUDA audio mixing is used for timeline audio; FFmpeg is retained for audio
  extraction/encoding and MP4 muxing, not as a CPU video-render fallback.
- NVENC encodes the final H.264/HEVC video stream on the GPU.

The worker's native render contract remains authoritative. HyperFame must not
silently replace unsupported effects with FFmpeg filters or a software renderer.

## HyperFame adapter guarantees

- Imported Concat clip payloads are retained across the Python timeline round
  trip, including native effects, transitions, masks, keyframes, speed curves,
  blend modes and other native clip fields.
- Timeline-level compound metadata and inactive timeline snapshots are retained
  by the native bridge.
- HyperFame-authored transition strings and transition objects are normalized
  to the worker's native transition schema. Native IDs are checked against the
  pinned `gpu_ui_capabilities.json`; duration, params and intensity are kept.
- GPU caption requests expose the same six CUDA ASR models as the worker:
  `tiny`, `base`, `small`, `medium`, `large-v3` and `turbo`.
- Connected-worker clients require the Scene Builder hybrid render contract and
  validate the exact bundled Concat manifest before uploading any ZIP.
- Prepared-ZIP fingerprints include Creative Assets metadata, so a changed GPU
  caption request or render-only creative projection invalidates an old ZIP.

## Contract limits

The current shared hybrid worker accepts 1920×1080, 30 fps SDR projects.
Its video decoder currently requires supported 8-bit 4:2:0 SDR input. Still
images are limited to JPEG and PNG. These are shared worker constraints, not
HyperFame-specific fallbacks.

A feature retained from an imported native Concat project can be rendered even
when HyperFame's renderer-neutral editor does not yet expose every corresponding
control. The editor should only advertise controls that it can serialize
losslessly. Unsupported or unknown features must fail validation rather than
being silently discarded.

## Regression coverage

The desktop test suite covers native feature preservation, full native
transition mapping, unsupported transition rejection, worker contract
handshake, upload preflight, GPU caption model selection and prepared-ZIP
revision invalidation. Passing these software tests does not replace physical
NVIDIA GPU acceptance on the published worker image.

## NVIDIA acceptance test

Automatic builds use the workflow's WORKER_PIN. Only that revision updates
the latest alias. To verify a particular published image, run the following
from the repository root on an NVIDIA Docker host with the image digest
from the release report in IMAGE.

```bash
docker run --rm --gpus all --entrypoint python3 \
  -v "$PWD/HyperFame/GPU-Worker/verify_nvidia_render.py:/tmp/check.py:ro" \
  "${IMAGE:?Set IMAGE to the published image digest}" /tmp/check.py
```

The check creates a one-second H.264 fixture, renders a CUDA blur with the
hybrid worker and verifies 30 decoded 1080p frames and NVENC output.
It requires real hardware and runs separately from hosted CPU builds.
