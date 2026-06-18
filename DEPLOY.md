# MOSS-TTS-v1.5 + SGLang-Omni — L4 GPU Deployment

Multi-user streaming TTS for the AI tutor app.
- **Model**: OpenMOSS-Team/MOSS-TTS-v1.5 (Qwen3-8B backbone, 31 languages, Hindi+English)
- **Serving**: SGLang-Omni (streaming PCM, RadixAttention speaker cache)
- **Target**: NVIDIA L4 24GB (x86); also works on A10G, A100, H100

---

## Architecture

```
Client
  │  POST /v1/audio/speech  {"voice":"Anna","input":"..."}
  ▼
[proxy :8095]  ── voice registry (voices.json + WAV files)
  │  POST /v1/audio/speech  {"references":[{"audio_path":"/voices/Anna.wav",...}]}
  ▼
[sglang-omni :8000]  ── MOSS-TTS-v1.5, RadixAttention KV cache
  │  streaming PCM chunks (24kHz, 16-bit, mono)
  └──────────────────────────────────────────────────────► Client
```

The proxy translates `"voice": "Anna"` → the `references` field sgl-omni expects.
sgl-omni's RadixAttention caches the reference-audio KV prefix after the first
request for each voice — subsequent requests skip that prefill entirely.

---

## Prerequisites

```bash
# Docker with NVIDIA Container Toolkit
curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | sudo gpg --dearmor \
  -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
  | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' \
  | sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list
sudo apt-get update && sudo apt-get install -y nvidia-container-toolkit
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker
```

---

## Deploy

### 1. Clone this repo on the L4 host

```bash
git clone <repo> ~/moss-tts
cd ~/moss-tts
```

### 2. Build images

```bash
# First build takes ~15 min (UCX source compile + sglang-omni pip install)
docker compose build
```

### 3. Start

```bash
docker compose up -d
```

### 4. Wait for model download

MOSS-TTS-v1.5 (~16GB) downloads on first start. Watch progress:

```bash
docker logs -f moss-sglang-omni
# Ready when you see: "Application startup complete"
```

Subsequent starts use the cached weights (Docker volume `hf_cache`).

### 5. Check health

```bash
curl http://localhost:8095/health
# {"status":"ok","backend_healthy":true,"voices":0}
```

---

## Register voices (50 tutors)

### Single voice

```bash
curl -X POST http://localhost:8095/v1/audio/voices \
  -F "name=Anna" \
  -F "audio_file=@/path/to/anna_ref.wav" \
  -F "ref_text=The quick brown fox jumps over the lazy dog."
```

### Bulk register from a directory

```bash
# All *.wav files in a directory become voices named after the file basename
./scripts/register_voices.sh /path/to/voice_wavs http://localhost:8095
```

Reference audio: 3–10s clean speech, matches the language you'll synthesise in.
Transcript (`ref_text`) is optional but materially improves cloning quality.

---

## API

### `POST /v1/audio/speech`

```json
{
  "input": "Namaste! Aaj hum trigonometry padhenge.",
  "voice": "Anna",
  "response_format": "pcm",
  "language": "Hindi",
  "temperature": 1.0,
  "top_p": 0.95,
  "top_k": 25,
  "seed": 42
}
```

Response: streaming `audio/L16` — raw 16-bit PCM, 24kHz, mono.

For WAV: set `"response_format": "wav"` (note: collects full audio before responding,
use PCM for lowest latency).

### `GET /v1/audio/voices`

```bash
curl http://localhost:8095/v1/audio/voices
```

---

## Benchmark

```bash
# Install deps (outside Docker, on the host)
pip install aiohttp

# 5 concurrent users
python scripts/bench_concurrent.py --users 5 --voice Anna

# 10 concurrent users
python scripts/bench_concurrent.py --users 10 --voice Anna --url http://L4_IP:8095
```

Expected on L4 (concurrency 8):
- RTF ~0.8 (English), ~0.6 (Hindi) — faster than realtime
- TTFA first request: ~500–800ms (reference audio KV not yet cached)
- TTFA repeat requests: ~200–400ms (RadixAttention cache hit)

---

## Tuning

Edit `docker-compose.yml` → `sglang-omni` service `command:` to add flags:

```yaml
command: >
  sgl-omni serve
  --model-path OpenMOSS-Team/MOSS-TTS-v1.5
  --config /configs/moss_tts.yaml
  --allowed-local-media-path /voices
  --port 8000
  --max-concurrency 8
```

| Flag | Default | Notes |
|---|---|---|
| `--max-concurrency` | auto | Quality peaks at 8; raise for throughput |
| `--gpu-memory-utilization` | 0.9 | Lower if OOM (MOSS ~16GB fp16 + KV cache) |
| `--dtype` | auto | `float16` saves 2GB vs fp32 |

---

## GB10 note

SGLang-Omni requires flash-attn >=4.0.0b9 and UCX 1.20.x. Neither has prebuilt
aarch64 wheels — use x86 (L4/A10G/4090) for production.
