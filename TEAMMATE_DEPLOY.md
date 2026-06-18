# Deploying MOSS-TTS on E2E Cloud L4 GPU — Step-by-Step Guide

This guide takes you from zero to a running multi-user TTS server on an E2E Cloud L4 GPU.
No prior cloud experience needed — every command is spelled out.

**Time required:** ~30 min (most of it waiting for downloads)  
**Cost:** ₹49/hr (L4 24GB on E2E Cloud)  
**What you'll get:** A streaming TTS API at `http://<your-ip>:8095`

---

## What you need before starting

- E2E Cloud account (https://myaccount.e2enetworks.com)
- SSH key pair on your laptop (see Step 1 if you don't have one)
- The voice WAV files to register (ask Vishal — files are in
  `/home/vk/aiapps/tts/storybook/characters/`)
- This repo: https://github.com/vkashy007/omniVoiceSGLang

---

## Step 1 — Create an SSH key (skip if you already have one)

On your laptop:

```bash
# Check if you already have a key
ls ~/.ssh/id_rsa.pub 2>/dev/null || ls ~/.ssh/id_ed25519.pub 2>/dev/null

# If nothing found, create one:
ssh-keygen -t ed25519 -C "your@email.com"
# Press Enter three times to accept defaults

# Print your public key — you'll paste this into E2E Cloud
cat ~/.ssh/id_ed25519.pub
```

---

## Step 2 — Rent the L4 instance on E2E Cloud

1. Log in to https://myaccount.e2enetworks.com
2. In the left sidebar click **GPU Cloud** → **GPU Nodes**
3. Click **Create Node** (or **+** / **Launch Instance**)
4. Fill in the form:
   - **GPU Type**: NVIDIA L4 (24GB — ₹49/hr)
   - **OS Image**: Ubuntu 22.04 LTS  
     *(if "vLLM pre-configured" or "PyTorch pre-configured" is available, choose that — Docker + NVIDIA toolkit will already be installed)*
   - **Disk**: 100 GB minimum (model weights = 16GB, Docker images = ~10GB, build artifacts)
   - **SSH Key**: paste the public key from Step 1
   - **Node Name**: `moss-tts` (or anything you like)
5. Click **Create** / **Launch**
6. Wait ~1 minute → the node appears with a **Public IP address** (e.g. `103.x.x.x`)

> **Save the IP** — you'll use it throughout this guide.

---

## Step 3 — Open port 8095 in the firewall

The TTS API runs on port 8095. E2E Cloud blocks all ports except 22 (SSH) by default.

1. In the E2E Cloud dashboard, find your node → click **Security Group** or **Firewall Rules**
2. Add an **Inbound rule**:
   - Protocol: **TCP**
   - Port: **8095**
   - Source: `0.0.0.0/0` (allow from anywhere) — or restrict to your office IP for safety
3. Save the rule

---

## Step 4 — SSH into the server

```bash
ssh ubuntu@<YOUR-IP>
# or root@<YOUR-IP> depending on the OS image
# Accept the fingerprint prompt by typing: yes
```

You should see a Linux shell prompt. All remaining commands run **on the server**.

---

## Step 5 — Install Docker + NVIDIA Container Toolkit

> **Skip this step** if you chose a pre-configured PyTorch/vLLM image — Docker and the toolkit
> will already be installed. Test by running `docker run hello-world` and `nvidia-smi`.

```bash
# Update packages
sudo apt-get update && sudo apt-get upgrade -y

# Install Docker
curl -fsSL https://get.docker.com | sudo bash
sudo usermod -aG docker $USER
newgrp docker               # apply group change without logout

# Verify Docker works
docker run hello-world

# Install NVIDIA Container Toolkit
curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey \
  | sudo gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg

curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
  | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' \
  | sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list

sudo apt-get update && sudo apt-get install -y nvidia-container-toolkit
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker

# Verify GPU is visible to Docker
docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi
# You should see the L4 GPU listed
```

---

## Step 6 — Clone the repository

```bash
cd /home/ubuntu          # or /root if you're root
git clone https://github.com/vkashy007/omniVoiceSGLang.git
cd omniVoiceSGLang
```

---

## Step 7 — Build the Docker images

```bash
docker compose build
```

This step takes **~15–20 minutes** the first time. It compiles UCX 1.20.x from source
and installs sglang-omni. Get a coffee.

You'll see a lot of compiler output — that's normal. It's done when you see:
```
[+] Building XXX.Xs (N/N) FINISHED
```

---

## Step 8 — Start the services

```bash
docker compose up -d
```

This starts two containers:
- `moss-sglang-omni` — the MOSS-TTS-v1.5 inference engine (port 8000, internal)
- `moss-proxy` — the API gateway you talk to (port 8095, public)

Check they started:
```bash
docker compose ps
# Both should show status "Up"
```

---

## Step 9 — Wait for the model to download

MOSS-TTS-v1.5 is ~16GB. On first start it downloads from HuggingFace automatically.
Watch the progress:

```bash
docker logs -f moss-sglang-omni
```

You'll see download progress bars. When it's ready you'll see:
```
Application startup complete.
```

Press **Ctrl+C** to stop watching logs (the container keeps running).

This download only happens **once** — subsequent restarts are instant (weights are cached
in a Docker volume).

---

## Step 10 — Verify everything is healthy

```bash
curl http://localhost:8095/health
```

Expected response:
```json
{"status":"ok","backend_healthy":true,"voices":0}
```

If `backend_healthy` is `false`, sgl-omni is still loading — wait another minute and retry.

---

## Step 10b — Full smoke test (after registering voices)

Once you've registered at least one voice (Step 11), run the smoke test to verify the whole
stack end-to-end — health, voice list, English TTS, and Hindi TTS:

```bash
# From your laptop (just needs curl — no Python needed)
bash scripts/smoke_test.sh http://<YOUR-IP>:8095 Narrator

# Or from the server itself
bash scripts/smoke_test.sh http://localhost:8095 Narrator
```

Expected output:
```
MOSS-TTS smoke test → http://<IP>:8095
────────────────────────────────────────────
✓ healthy  {"status":"ok","backend_healthy":true,"voices":1}
✓ 1 voice(s) registered
✓ got 12800 bytes of Opus audio → /tmp/moss_smoke_test.ogg
✓ got 11200 bytes → /tmp/moss_smoke_test_hindi.ogg
────────────────────────────────────────────
All tests passed. Server is ready.
```

The test saves two `.ogg` files locally — open them to verify audio quality.

---

## Step 11 — Upload voice WAV files

Each "voice" is a 3–10 second reference audio clip. The server learns from it and clones
that voice for all future TTS requests.

**Copy WAV files from your laptop to the server first:**
```bash
# Run this on YOUR LAPTOP (not the server):
scp /path/to/narrator.wav ubuntu@<YOUR-IP>:~/omniVoiceSGLang/
scp /path/to/anna.wav     ubuntu@<YOUR-IP>:~/omniVoiceSGLang/
# etc. for all your tutor voices
```

**Then register each voice (run on the server):**
```bash
curl -X POST http://localhost:8095/v1/audio/voices \
  -F "name=Narrator" \
  -F "audio_file=@narrator.wav" \
  -F "ref_text=The jungle was alive with the sounds of birds and rustling leaves."

curl -X POST http://localhost:8095/v1/audio/voices \
  -F "name=Anna" \
  -F "audio_file=@anna.wav" \
  -F "ref_text=Hello everyone, welcome to today's lesson."
```

Or register all WAVs in a directory at once:
```bash
bash scripts/register_voices.sh /path/to/wav/directory http://localhost:8095
```

Verify voices registered:
```bash
curl http://localhost:8095/v1/audio/voices
```

---

## Step 12 — Test TTS

**From the server itself:**
```bash
curl -X POST http://localhost:8095/v1/audio/speech \
  -H "Content-Type: application/json" \
  -d '{
    "input": "Namaste! Aaj hum mathematics ke baare mein baat karenge.",
    "voice": "Narrator",
    "response_format": "opus",
    "language": "Hindi"
  }' \
  --output test.ogg

# Check the file was created and has content
ls -lh test.ogg
```

**From your laptop (replace with your server IP):**
```bash
curl -X POST http://<YOUR-IP>:8095/v1/audio/speech \
  -H "Content-Type: application/json" \
  -d '{"input":"Hello! Great question.","voice":"Anna","response_format":"mp3"}' \
  --output test.mp3

# Play it (macOS)
open test.mp3

# Play it (Linux)
ffplay test.mp3
```

---

## Step 13 — Run the concurrent benchmark

```bash
# Install benchmark dependency on the server
pip3 install aiohttp

# 5 simultaneous users
python3 scripts/bench_concurrent.py --users 5 --voice Narrator --url http://localhost:8095

# 8 simultaneous users (expected peak quality point)
python3 scripts/bench_concurrent.py --users 8 --voice Narrator --url http://localhost:8095
```

> **Tip:** Run the smoke test first (`scripts/smoke_test.sh`) to confirm the server is healthy
> before starting a load test.

Expected results on L4:
```
Avg TTFA : 300–600 ms
Avg RTF  : 0.6–0.8  (faster than realtime = good)
```

---

## API reference

All requests go to `http://<YOUR-IP>:8095`

### Synthesise speech — `POST /v1/audio/speech`

```json
{
  "input":           "Text to speak",
  "voice":           "Narrator",
  "response_format": "opus",
  "language":        "Hindi",
  "temperature":     1.0,
  "seed":            42
}
```

| `response_format` | MIME type | Size | Use for |
|---|---|---|---|
| `opus` | `audio/ogg; codecs=opus` | smallest (32kbps) | web, Android, iOS 11+ |
| `mp3`  | `audio/mpeg` | medium (64kbps) | universal fallback |
| `aac`  | `audio/aac` | medium (64kbps) | iOS native |
| `wav`  | `audio/wav` | large | offline / testing |
| `pcm`  | `audio/L16` | largest | server-to-server |

Response is a **streaming** audio file — you can start playing before it finishes generating.

### Register a voice — `POST /v1/audio/voices`

```bash
curl -X POST http://<IP>:8095/v1/audio/voices \
  -F "name=VoiceName" \
  -F "audio_file=@reference.wav" \
  -F "ref_text=Exact transcript of the reference audio."
```

### List voices — `GET /v1/audio/voices`

```bash
curl http://<IP>:8095/v1/audio/voices
```

### Health check — `GET /health`

```bash
curl http://<IP>:8095/health
```

---

## Useful Docker commands

```bash
# See running containers
docker compose ps

# Watch live logs
docker logs -f moss-sglang-omni    # inference engine
docker logs -f moss-proxy          # API gateway

# Restart everything
docker compose restart

# Stop everything
docker compose down

# Stop and delete volumes (WARNING: deletes downloaded model weights)
docker compose down -v

# GPU usage
nvidia-smi
```

---

## Troubleshooting

**`backend_healthy: false` in /health**
→ sgl-omni is still loading or downloading. Wait and retry. Check:
`docker logs moss-sglang-omni | tail -20`

**Port 8095 not reachable from laptop**
→ Check E2E Cloud firewall rule (Step 3). Also verify the proxy is up:
`docker compose ps`

**`docker: command not found`**
→ Docker wasn't pre-installed. Run Step 5.

**`CUDA out of memory`**
→ Something else is using the GPU. Check `nvidia-smi` and stop other processes.

**Voice not found error**
→ Register the voice first (Step 11) before calling `/v1/audio/speech`.

**Audio output is silent**
→ The `ref_text` you provided doesn't match the audio. Re-register with the correct transcript.

---

## ⚠️ Security note

This deployment has **no API key authentication** — anyone who knows the IP and port can use it.
This is fine for internal testing. Before sharing the URL outside the team, ask Vishal to
add auth keys to the proxy.

---

## Cost management

The L4 costs ₹49/hr. **Stop the instance when not in use.**

In E2E Cloud dashboard: find your node → **Stop** (not Delete — stopping preserves your
disk and you won't need to re-download the model).

**Delete** only when you're done with the project entirely.
