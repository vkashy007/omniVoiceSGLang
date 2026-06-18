"""
OmniVoice multi-user TTS server.

Endpoints:
  POST /v1/audio/speech      — OpenAI-compatible TTS (streaming WAV / raw PCM)
  POST /v1/audio/voices      — Register a new voice (upload WAV + optional transcript)
  GET  /v1/audio/voices      — List registered voices
  GET  /health               — Health check

Start:
  PORT=8095 MAX_WORKERS=2 python server.py
"""

import asyncio
import contextlib
import io
import logging
import os
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from typing import AsyncGenerator, Optional

import numpy as np
import soundfile as sf
import torch
import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

import config
from voice_cache import VoiceCache

logging.basicConfig(
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("omnivoice_server")

# ---------------------------------------------------------------------------
# Global state (set during startup)
# ---------------------------------------------------------------------------
_model = None
_cache: VoiceCache = None
_executor: ThreadPoolExecutor = None
_semaphore: asyncio.Semaphore = None


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    global _model, _cache, _executor, _semaphore

    logger.info(f"Loading OmniVoice from '{config.MODEL_PATH}' ...")
    t0 = time.time()

    from omnivoice.models.omnivoice import OmniVoice

    device = config.DEVICE
    if device is None:
        device = "cuda" if torch.cuda.is_available() else "cpu"

    dtype_map = {"float16": torch.float16, "bfloat16": torch.bfloat16, "float32": torch.float32}
    dtype = dtype_map.get(config.DTYPE, torch.float16)

    _model = OmniVoice.from_pretrained(
        config.MODEL_PATH,
        device_map=device,
        dtype=dtype,
        load_asr=True,
    )
    logger.info(f"Model loaded in {time.time()-t0:.1f}s  sr={_model.sampling_rate}Hz  device={device}")

    _cache = VoiceCache(
        model=_model,
        voices_dir=config.VOICES_DIR,
        prompts_dir=config.PROMPTS_DIR,
        max_size=config.VOICE_CACHE_MAX,
    )

    _executor = ThreadPoolExecutor(max_workers=config.MAX_WORKERS, thread_name_prefix="tts")
    _semaphore = asyncio.Semaphore(config.MAX_WORKERS)
    logger.info(f"Server ready — {config.MAX_WORKERS} worker(s), port {config.PORT}")

    yield

    if _executor:
        _executor.shutdown(wait=False)


app = FastAPI(title="OmniVoice TTS Server", version="1.0", lifespan=lifespan)


# ---------------------------------------------------------------------------
# /health
# ---------------------------------------------------------------------------

@app.get("/health")
async def health():
    return {
        "status": "ok",
        "model": config.MODEL_PATH,
        "voices": len(_cache.list_voices()) if _cache else 0,
        "max_workers": config.MAX_WORKERS,
    }


# ---------------------------------------------------------------------------
# POST /v1/audio/voices — register a voice
# ---------------------------------------------------------------------------

@app.post("/v1/audio/voices")
async def register_voice(
    name: str = Form(...),
    audio_file: UploadFile = File(...),
    ref_text: Optional[str] = Form(default=None),
):
    if not name.replace("_", "").replace("-", "").isalnum():
        raise HTTPException(400, "Voice name must be alphanumeric (underscores/hyphens OK)")

    wav_path = os.path.join(config.VOICES_DIR, f"{name}.wav")

    # Save uploaded file as WAV (re-encode via soundfile to normalise format)
    raw = await audio_file.read()
    try:
        audio_np, sr = sf.read(io.BytesIO(raw))
        sf.write(wav_path, audio_np, sr)
    except Exception as e:
        raise HTTPException(400, f"Could not read audio file: {e}")

    duration = len(audio_np) / sr
    if duration < 2.0:
        raise HTTPException(400, f"Reference audio too short ({duration:.1f}s). Minimum 2s.")

    loop = asyncio.get_event_loop()
    async with _semaphore:
        try:
            await loop.run_in_executor(
                _executor,
                lambda: _cache.register(name, wav_path, ref_text),
            )
        except Exception as e:
            logger.exception(f"Failed to register voice '{name}'")
            raise HTTPException(500, str(e))

    return {"name": name, "duration_s": round(duration, 2), "status": "registered"}


# ---------------------------------------------------------------------------
# GET /v1/audio/voices — list voices
# ---------------------------------------------------------------------------

@app.get("/v1/audio/voices")
async def list_voices():
    return {"voices": _cache.list_voices()}


# ---------------------------------------------------------------------------
# POST /v1/audio/speech — synthesise
# ---------------------------------------------------------------------------

class SpeechRequest(BaseModel):
    input: str
    voice: Optional[str] = None         # name from cache; None = auto voice
    instruct: Optional[str] = None      # voice design mode
    language: Optional[str] = None
    response_format: str = "wav"        # "wav" | "pcm"
    speed: float = 1.0
    num_step: int = 32
    guidance_scale: float = 2.0


def _wav_header(num_samples: int, sample_rate: int, num_channels: int = 1, bits: int = 16) -> bytes:
    byte_rate = sample_rate * num_channels * bits // 8
    block_align = num_channels * bits // 8
    data_size = num_samples * block_align
    return struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF", 36 + data_size, b"WAVE",
        b"fmt ", 16, 1, num_channels, sample_rate,
        byte_rate, block_align, bits,
        b"data", data_size,
    )


async def _stream_audio(pcm_int16: np.ndarray, sr: int, fmt: str) -> AsyncGenerator[bytes, None]:
    chunk_samples = 4096
    if fmt == "wav":
        yield _wav_header(len(pcm_int16), sr)
    for i in range(0, len(pcm_int16), chunk_samples):
        yield pcm_int16[i : i + chunk_samples].tobytes()
        await asyncio.sleep(0)  # yield control to event loop


@app.post("/v1/audio/speech")
async def speech(req: SpeechRequest):
    if not req.input.strip():
        raise HTTPException(400, "input must not be empty")
    if req.response_format not in ("wav", "pcm"):
        raise HTTPException(400, "response_format must be 'wav' or 'pcm'")

    voice_clone_prompt = None
    if req.voice:
        voice_clone_prompt = _cache.get(req.voice)
        if voice_clone_prompt is None:
            raise HTTPException(404, f"Voice '{req.voice}' not found. Register it first.")

    t0 = time.time()

    loop = asyncio.get_event_loop()
    async with _semaphore:
        try:
            audios = await loop.run_in_executor(
                _executor,
                lambda: _model.generate(
                    text=req.input,
                    language=req.language,
                    voice_clone_prompt=voice_clone_prompt,
                    instruct=req.instruct,
                    speed=req.speed,
                    num_step=req.num_step,
                    guidance_scale=req.guidance_scale,
                ),
            )
        except Exception as e:
            logger.exception("generate() failed")
            raise HTTPException(500, str(e))

    audio_f32: np.ndarray = audios[0]
    sr = _model.sampling_rate
    duration = len(audio_f32) / sr
    elapsed = time.time() - t0
    rtf = elapsed / duration if duration > 0 else 0
    logger.info(
        f"speech: voice={req.voice!r} dur={duration:.2f}s elapsed={elapsed:.2f}s RTF={rtf:.3f}"
    )

    pcm_int16 = (np.clip(audio_f32, -1.0, 1.0) * 32767).astype(np.int16)

    media_type = "audio/wav" if req.response_format == "wav" else "audio/L16"
    return StreamingResponse(
        _stream_audio(pcm_int16, sr, req.response_format),
        media_type=media_type,
        headers={
            "X-Audio-Duration": str(round(duration, 3)),
            "X-Elapsed": str(round(elapsed, 3)),
            "X-RTF": str(round(rtf, 4)),
        },
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    uvicorn.run(
        "server:app",
        host="0.0.0.0",
        port=config.PORT,
        log_level="info",
    )
