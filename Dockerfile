# SGLang-Omni + MOSS-TTS-v1.5 inference container
#
# Build context: repo root
# Target GPU: NVIDIA L4 24GB (Ada Lovelace, sm_89) — also runs on A10G, A100, H100
#
# What this adds on top of lmsysorg/sglang:dev:
#   1. UCX 1.20.x  (sglang-omni requires >=1.20; base image ships 1.16)
#   2. sglang-omni (source install from GitHub)
#   3. soundfile   (needed for base64 audio_path decoding)

FROM lmsysorg/sglang:dev

# ── UCX 1.20.x ────────────────────────────────────────────────────────────────
# Mirrors the exact build flags from sgl-project/sglang-omni/docker/Dockerfile
RUN apt-get update && apt-get install -y --no-install-recommends \
        autoconf automake libtool pkg-config \
        libibverbs-dev librdmacm-dev ibverbs-providers \
        && rm -rf /var/lib/apt/lists/*

RUN git clone --depth=1 --branch v1.20.x https://github.com/openucx/ucx.git /tmp/ucx \
    && cd /tmp/ucx \
    && ./autogen.sh \
    && ./configure \
        --prefix=/usr/local \
        --enable-shared \
        --enable-mt \
        --enable-optimizations \
        --enable-devel-headers \
        --with-cuda=/usr/local/cuda \
        --with-verbs \
        --with-dm \
        --enable-cma \
        --with-mcast \
        --disable-logging \
        --disable-debug \
        --disable-assertions \
        --disable-params-check \
    && make -j$(nproc) install \
    && ldconfig \
    && rm -rf /tmp/ucx

# ── sglang-omni ───────────────────────────────────────────────────────────────
RUN git clone --depth=1 https://github.com/sgl-project/sglang-omni.git /opt/sglang-omni \
    && pip install -v /opt/sglang-omni \
    && pip install soundfile

# ── model config ──────────────────────────────────────────────────────────────
COPY configs/moss_tts.yaml /configs/moss_tts.yaml

# ── entrypoint ────────────────────────────────────────────────────────────────
# Voices directory is mounted at runtime: -v ./voices:/voices
# HuggingFace cache is mounted at runtime: -v hf_cache:/root/.cache/huggingface

EXPOSE 8000

CMD ["sgl-omni", "serve", \
     "--model-path", "OpenMOSS-Team/MOSS-TTS-v1.5", \
     "--config", "/configs/moss_tts.yaml", \
     "--allowed-local-media-path", "/voices", \
     "--port", "8000"]
