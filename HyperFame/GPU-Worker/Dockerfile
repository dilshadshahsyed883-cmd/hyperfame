# HyperFame-owned CUDA/NVENC worker image.
# The build workflow stages the pinned upstream worker source at ./upstream.
# Desktop packaging and runtime remain fully native to HyperFame.
FROM rust:1.93-bookworm AS motion-generator
WORKDIR /src
COPY upstream/upstream/src/ ./
RUN cargo build --locked --release -p concat-project --bin concat-motion-expand
RUN cargo build --locked --release -p concat-text --bin concat-title-raster

FROM ubuntu:24.04
ARG DEBIAN_FRONTEND=noninteractive
ARG SOURCE_SHA=unknown
ENV CONCAT_SOURCE_SHA=${SOURCE_SHA}
LABEL org.opencontainers.image.source="https://github.com/dilshadshahsyed883-cmd/hyperfame"
LABEL org.opencontainers.image.revision=${SOURCE_SHA}
LABEL org.opencontainers.image.title="HyperFame GPU Worker"
LABEL org.opencontainers.image.description="HyperFame CUDA/NVENC remote rendering worker"
LABEL org.opencontainers.image.upstream.source="https://github.com/dilshadshahsyed883-cmd/scenebuilder"

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates python3 python3-venv ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /worker/jobs /worker/outputs /worker/state /worker/.config /worker/.local/share \
    && chown -R 10001:10001 /worker

COPY --from=motion-generator /src/target/release/concat-motion-expand /usr/local/bin/concat-motion-expand
COPY --from=motion-generator /src/target/release/concat-title-raster /usr/local/bin/concat-title-raster
COPY upstream/cloud_render/scenebuilder/hybrid/ /opt/app/cloud_render/scenebuilder/hybrid/
COPY upstream/upstream/src/crates/concat-effects/cinematic-luts/ /opt/app/cloud_render/scenebuilder/hybrid/cinematic_luts/
COPY upstream/upstream/src/crates/concat-text/fonts/HankenGrotesk-SemiBold.ttf /opt/app/cloud_render/scenebuilder/hybrid/HankenGrotesk-SemiBold.ttf
COPY upstream/upstream/src/crates/concat-text/fonts/ /opt/app/cloud_render/scenebuilder/hybrid/fonts/

# Retry truncated package-index responses without changing pinned dependencies.
RUN set -eu; \
    python3 -m venv /opt/venv; \
    for attempt in 1 2 3 4; do \
      if /opt/venv/bin/python -m pip install --no-cache-dir --only-binary=:all: --retries 5 --timeout 60 \
         -r /opt/app/cloud_render/scenebuilder/hybrid/requirements-codec.txt \
         -r /opt/app/cloud_render/scenebuilder/hybrid/requirements-captions.txt \
         -r /opt/app/cloud_render/scenebuilder/hybrid/requirements-asr.txt \
         nvidia-cuda-runtime-cu12==12.8.90 nvidia-cuda-nvrtc-cu12==12.8.93; then \
        break; \
      fi; \
      if [ "$attempt" -eq 4 ]; then echo "GPU dependency installation failed after four attempts" >&2; exit 1; fi; \
      echo "GPU dependency installation failed on attempt $attempt; retrying" >&2; \
      sleep "$((attempt * 10))"; \
    done; \
    /opt/venv/bin/python -m pip check

# Preseed the desktop's default small ASR model in the writable worker cache.
RUN /opt/venv/bin/python -c "from faster_whisper import download_model; download_model('small', cache_dir='/worker/asr-models')" \
    && chown -R 10001:10001 /worker/asr-models

ENV CONCAT_ASR_MODEL_CACHE=/worker/asr-models
ENV PATH=/opt/venv/bin:$PATH
ENV LD_LIBRARY_PATH=/opt/venv/lib/python3.12/site-packages/nvidia/cublas/lib:/opt/venv/lib/python3.12/site-packages/nvidia/cudnn/lib:/opt/venv/lib/python3.12/site-packages/nvidia/cuda_runtime/lib:/opt/venv/lib/python3.12/site-packages/nvidia/cuda_nvrtc/lib:/usr/local/nvidia/lib64
COPY upstream/cloud_render/scenebuilder/project_bundle.py /opt/app/cloud_render/scenebuilder/project_bundle.py
COPY upstream/cloud_render/scenebuilder/gpu/ /opt/app/cloud_render/scenebuilder/gpu/
COPY upstream/upstream/src/crates/concat/text-presets/ /opt/app/cloud_render/scenebuilder/gpu/text-presets/

# Build-time software capability checks; these do not claim a physical GPU test.
RUN ffmpeg -hide_banner -decoders 2>/dev/null | grep -q mjpeg_cuvid \
    && ffmpeg -hide_banner -decoders 2>/dev/null | grep -q h264_cuvid \
    && ffmpeg -hide_banner -filters 2>/dev/null | grep -q scale_cuda \
    && ffmpeg -hide_banner -encoders 2>/dev/null | grep -q h264_nvenc \
    && command -v ffprobe \
    && printf '%s' '{"version":2,"timelines":[]}' | concat-motion-expand > /dev/null

ENV PYTHONPATH=/opt/app
ENV PYTHONUNBUFFERED=1
ENV NVIDIA_VISIBLE_DEVICES=all
ENV NVIDIA_DRIVER_CAPABILITIES=compute,utility,video,graphics
ENV PORT=8080
ENV HOME=/worker
ENV XDG_CONFIG_HOME=/worker/.config
ENV XDG_DATA_HOME=/worker/.local/share

WORKDIR /worker
USER 10001:10001
EXPOSE 8080
ENTRYPOINT ["python3", "-m", "cloud_render.scenebuilder.gpu.worker"]
