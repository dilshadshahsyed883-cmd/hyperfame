# HyperFame GPU Worker

This directory is the **owner and release home** for HyperFame's remote GPU
rendering worker. Its Dockerfile, build workflow integration, image validation,
deployment notes and release artifacts are maintained in this folder.

## What lives here

- `Dockerfile` — HyperFame GPU Worker CUDA/NVENC image definition.
- `verify_container_entrypoint.py` — live HTTP/auth/capability smoke test for
  the built container.
- `README.md` — build, publish, deployment and compatibility instructions.

The GitHub Actions workflow is stored at the required repository path
`.github/workflows/hyperfame-gpu-worker-image.yml`; it only orchestrates this
folder's image build and release.

## Build inputs and ownership

The image uses the CUDA/NVENC worker implementation maintained in the
Scene Builder upstream source repository. GitHub Actions checks out that source
into a temporary `upstream/` subdirectory under this folder at build time.
It is not committed as a submodule, does not modify the upstream repository,
and is not required to launch HyperFame Desktop.

HyperFame owns the image name, build/publish workflow, image validation,
deployment contract and desktop integration. The desktop adapter and native
ZIP packager live in
`HyperFame/Desktop/src/hyperfame/integrations/gpu_worker/` and remain
independent of CUDA/NVENC Python dependencies.

## Build and publish

In the HyperFame repository, open **Actions → HyperFame GPU Worker Image** and
choose **Run workflow**. The optional `source_ref` input defaults to
`main`; use a branch, tag or exact commit SHA to build another upstream
revision.

A push to `main` that changes this folder or its release workflow also starts
the build automatically.

The pipeline:

1. Checks out HyperFame and the selected upstream worker source.
2. Records the exact upstream source commit SHA.
3. Runs HyperFame's native GPU ZIP packager round-trip test.
4. Builds the CUDA/NVENC image from this folder's Dockerfile.
5. Tests worker imports, ASR decoding, API/authentication, renderer contract
   and the actual container entrypoint.
6. Publishes the image to GHCR with an immutable upstream-SHA tag; `latest`
   is updated only for builds from upstream `main`.
7. Saves the image reference, digest and smoke-test report as workflow output.

Image names:

```text
ghcr.io/dilshadshahsyed883-cmd/hyperfame-gpu-worker:<upstream-source-sha>
ghcr.io/dilshadshahsyed883-cmd/hyperfame-gpu-worker:latest
```

Use the immutable SHA tag or digest for production deployment.

## Deployment requirements

- Linux container runtime with an NVIDIA GPU.
- NVIDIA Container Toolkit / runtime access to the GPU.
- NVIDIA driver compatible with the CUDA 12 runtime and NVENC/NVDEC.
- Set a strong `RENDERER_API_TOKEN` (at least 32 characters).
- Expose worker port `8080` only through the intended authenticated service
  path; use HTTPS at the public edge.
- Optional delivery settings are configured through the worker's existing
  environment variables and should be supplied as deployment secrets.

Example:

```bash
docker run -d --name hyperfame-gpu-worker \
  --gpus all \
  --restart unless-stopped \
  -p 8080:8080 \
  -e RENDERER_API_TOKEN="$RENDERER_API_TOKEN" \
  -v hyperfame-gpu-worker-state:/worker \
  ghcr.io/dilshadshahsyed883-cmd/hyperfame-gpu-worker:<upstream-source-sha>
```

Persist `/worker` so queued job state, resumable uploads and outputs survive
container replacement. Do not place the bearer token in the desktop settings
file or in source control.

## Verification boundary

CI validates the software image, worker startup, authentication and API
contract. Standard GitHub-hosted runners do not prove physical NVIDIA GPU
rendering. Mark production GPU acceptance complete only after the published
image performs an actual CUDA/NVENC render on the target NVIDIA host and the
resulting MP4 is verified.

## HyperFame desktop contract

The existing HyperFame client uses the original worker routes:

- `GET /health/ready`
- `GET /api/capabilities`
- `GET /api/diagnostics/gpu`
- `GET /api/metrics/hardware`
- `GET /api/config/concurrency`
- `POST /api/validate`
- `POST /api/uploads/{job}`
- `PUT /api/uploads/{job}/chunks/{index}`
- `POST /api/uploads/{job}/complete`
- `GET /api/jobs/{job}`
- `POST /api/jobs/{job}/cancel`
- `GET /api/jobs/{job}/output`

The worker remains the final authority for manifest compatibility. The
HyperFame packager preserves the existing version-1 ZIP envelope and explicit
`concat-cuda-hybrid-v1` render contract. Desktop dependencies remain separate
from the CUDA/NVENC image dependencies.
