"""
MOSS-TTS proxy server.

Manages voice registrations (name → WAV file + transcript) and proxies
/v1/audio/speech requests to sgl-omni, injecting the right `references`
field so the client only needs to pass `"voice": "Anna"`.

Audio encoding:
  sgl-omni always returns raw PCM (24kHz, 16-bit, mono).
  This proxy re-encodes to the client's requested format via a real-time
  ffmpeg pipe so clients receive compact audio without any buffering delay.

  Default: Opus in OGG container (32kbps) — 12× smaller than WAV,
  natively supported on all modern browsers, Android, and iOS 11+.

Endpoints:
  POST /v1/audio/voices      — register a voice (upload WAV + transcript)
  GET  /v1/audio/voices      — list registered voices
  POST /v1/audio/speech      — streaming TTS (Opus/MP3/AAC/WAV/PCM)
  GET  /health               — health check (also pings sgl-omni)
"""

import asyncio
import contextlib
import io
import json
import logging
import os
import time
from asyncio.subprocess import PIPE
from pathlib import Path
from typing import AsyncIterator, Literal, Optional

import httpx
import soundfile as sf
import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

logging.basicConfig(
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("moss_proxy")

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
SGLANG_URL   = os.getenv("SGLANG_URL",   "http://sglang-omni:8000")
VOICES_DIR   = Path(os.getenv("VOICES_DIR",  "/voices"))
PORT         = int(os.getenv("PORT", "8095"))
VOICES_INDEX = VOICES_DIR / "voices.json"

# Audio format → (ffmpeg output args, MIME type)
_FORMATS: dict[str, tuple[list[str], str]] = {
    "opus": (["-c:a", "libopus", "-b:a", "32k",  "-f", "ogg"],  "audio/ogg; codecs=opus"),
    "mp3":  (["-c:a", "libmp3lame", "-b:a", "64k", "-f", "mp3"], "audio/mpeg"),
    "aac":  (["-c:a", "aac",        "-b:a", "64k", "-f", "adts"],"audio/aac"),
    "wav":  (["-c:a", "pcm_s16le",              "-f", "wav"],    "audio/wav"),
    "pcm":  ([], "audio/L16"),   # passthrough — no ffmpeg needed
}

# ---------------------------------------------------------------------------
# Voice registry
# ---------------------------------------------------------------------------
_voices: dict[str, dict] = {}

def _load_voices():
    global _voices
    VOICES_DIR.mkdir(parents=True, exist_ok=True)
    if VOICES_INDEX.exists():
        try:
            _voices = json.loads(VOICES_INDEX.read_text())
            logger.info(f"Loaded {len(_voices)} voices from {VOICES_INDEX}")
        except Exception as e:
            logger.warning(f"Could not load voices index: {e}")
    _voices = _voices or {}

def _save_voices():
    VOICES_INDEX.write_text(json.dumps(_voices, indent=2))

# ---------------------------------------------------------------------------
# App lifecycle
# ---------------------------------------------------------------------------
@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    _load_voices()
    logger.info(f"Proxy ready  sgl-omni={SGLANG_URL}  voices={len(_voices)}")
    yield

app = FastAPI(title="MOSS-TTS Proxy", version="1.0", lifespan=lifespan)

# ---------------------------------------------------------------------------
# /health
# ---------------------------------------------------------------------------
@app.get("/health")
async def health():
    backend_ok = False
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            r = await client.get(f"{SGLANG_URL}/health")
            backend_ok = r.status_code == 200
    except Exception:
        pass
    return {
        "status": "ok" if backend_ok else "degraded",
        "backend": SGLANG_URL,
        "backend_healthy": backend_ok,
        "voices": len(_voices),
    }

# ---------------------------------------------------------------------------
# POST /v1/audio/voices
# ---------------------------------------------------------------------------
@app.post("/v1/audio/voices")
async def register_voice(
    name: str = Form(...),
    audio_file: UploadFile = File(...),
    ref_text: Optional[str] = Form(default=None),
):
    if not name.replace("_", "").replace("-", "").isalnum():
        raise HTTPException(400, "Voice name must be alphanumeric (hyphens/underscores OK)")

    raw = await audio_file.read()
    try:
        audio_np, sr = sf.read(io.BytesIO(raw))
    except Exception as e:
        raise HTTPException(400, f"Cannot read audio file: {e}")

    duration = len(audio_np) / sr
    if duration < 2.0:
        raise HTTPException(400, f"Reference audio too short ({duration:.1f}s). Minimum 2s.")

    VOICES_DIR.mkdir(parents=True, exist_ok=True)
    wav_path = VOICES_DIR / f"{name}.wav"
    sf.write(str(wav_path), audio_np, sr)

    _voices[name] = {"wav": str(wav_path), "ref_text": ref_text or ""}
    _save_voices()

    logger.info(f"Registered voice '{name}' ({duration:.1f}s)")
    return {"name": name, "duration_s": round(duration, 2), "status": "registered"}

# ---------------------------------------------------------------------------
# GET /v1/audio/voices
# ---------------------------------------------------------------------------
@app.get("/v1/audio/voices")
async def list_voices():
    result = []
    for name, meta in _voices.items():
        entry = {"name": name, "ref_audio": meta["wav"]}
        try:
            entry["duration_s"] = round(sf.info(meta["wav"]).duration, 2)
        except Exception:
            pass
        result.append(entry)
    return {"voices": result}

# ---------------------------------------------------------------------------
# Audio transcoding
# ---------------------------------------------------------------------------
async def _stream_from_backend(body: dict) -> AsyncIterator[bytes]:
    """Stream raw PCM chunks from sgl-omni."""
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(10.0, read=300.0)
    ) as client:
        async with client.stream(
            "POST",
            f"{SGLANG_URL}/v1/audio/speech",
            json=body,
        ) as resp:
            if resp.status_code != 200:
                err = await resp.aread()
                logger.error(f"sgl-omni {resp.status_code}: {err[:200]}")
                return
            async for chunk in resp.aiter_bytes(chunk_size=4096):
                yield chunk


async def _transcode(
    pcm_source: AsyncIterator[bytes],
    fmt: str,
) -> AsyncIterator[bytes]:
    """
    Pipe raw PCM from pcm_source through ffmpeg and yield encoded chunks.

    PCM spec from sgl-omni: signed 16-bit LE, 24000 Hz, 1 channel.
    ffmpeg reads from stdin, writes encoded audio to stdout.

    For fmt="pcm" the data is passed through unchanged (no subprocess).
    """
    if fmt == "pcm":
        async for chunk in pcm_source:
            yield chunk
        return

    codec_args, _ = _FORMATS[fmt]

    proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-f", "s16le", "-ar", "24000", "-ac", "1", "-i", "pipe:0",
        *codec_args, "pipe:1",
        "-hide_banner", "-loglevel", "error",
        stdin=PIPE, stdout=PIPE, stderr=PIPE,
    )

    async def _feed_stdin():
        try:
            async for chunk in pcm_source:
                proc.stdin.write(chunk)
                await proc.stdin.drain()
        except Exception as e:
            logger.warning(f"ffmpeg stdin feed error: {e}")
        finally:
            try:
                proc.stdin.close()
            except Exception:
                pass

    feed_task = asyncio.create_task(_feed_stdin())
    try:
        while True:
            chunk = await proc.stdout.read(4096)
            if not chunk:
                break
            yield chunk
    finally:
        feed_task.cancel()
        try:
            await feed_task
        except asyncio.CancelledError:
            pass
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        await proc.wait()

# ---------------------------------------------------------------------------
# POST /v1/audio/speech
# ---------------------------------------------------------------------------
class SpeechRequest(BaseModel):
    input: str
    voice: Optional[str] = None
    response_format: Literal["opus", "mp3", "aac", "wav", "pcm"] = "opus"
    language: Optional[str] = None
    temperature: float = 1.0
    top_p: float = 0.95
    top_k: int = 25
    seed: Optional[int] = None


@app.post("/v1/audio/speech")
async def speech(req: SpeechRequest):
    if not req.input.strip():
        raise HTTPException(400, "input must not be empty")

    body: dict = {
        "input": req.input,
        "stream": True,
        "response_format": "pcm",      # always PCM from backend; we transcode
        "temperature": req.temperature,
        "top_p": req.top_p,
        "top_k": req.top_k,
    }
    if req.seed is not None:
        body["seed"] = req.seed
    if req.language:
        body["language"] = req.language
    if req.voice:
        if req.voice not in _voices:
            raise HTTPException(
                404,
                f"Voice '{req.voice}' not registered. POST /v1/audio/voices first.",
            )
        meta = _voices[req.voice]
        body["references"] = [{"audio_path": meta["wav"], "text": meta["ref_text"]}]

    _, media_type = _FORMATS[req.response_format]

    t0 = time.perf_counter()
    logger.info(f"speech  voice={req.voice!r}  fmt={req.response_format}  len={len(req.input)}")

    pcm = _stream_from_backend(body)
    audio_stream = _transcode(pcm, req.response_format)

    async def _guarded():
        try:
            async for chunk in audio_stream:
                yield chunk
            logger.info(
                f"speech done  voice={req.voice!r}  elapsed={time.perf_counter()-t0:.2f}s"
            )
        except httpx.RequestError as e:
            logger.error(f"Backend unreachable: {e}")

    return StreamingResponse(_guarded(), media_type=media_type)

# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    uvicorn.run("server:app", host="0.0.0.0", port=PORT, log_level="info")
