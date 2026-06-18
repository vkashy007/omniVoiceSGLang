"""
Speaker cache: name → VoiceClonePrompt (pre-encoded reference audio).

create_voice_clone_prompt() is the expensive step (codec tokenization).
Results are persisted to disk so they survive server restarts.
"""

import dataclasses
import logging
import os
from collections import OrderedDict
from threading import Lock

import soundfile as sf
import torch

logger = logging.getLogger(__name__)


class VoiceCache:
    def __init__(self, model, voices_dir: str, prompts_dir: str, max_size: int = 128):
        self._model = model
        self._voices_dir = voices_dir
        self._prompts_dir = prompts_dir
        self._max_size = max_size
        self._cache: OrderedDict = OrderedDict()  # LRU order
        self._lock = Lock()
        os.makedirs(voices_dir, exist_ok=True)
        os.makedirs(prompts_dir, exist_ok=True)
        self._load_from_disk()

    # ------------------------------------------------------------------ #
    # Public API                                                           #
    # ------------------------------------------------------------------ #

    def get(self, name: str):
        """Return cached VoiceClonePrompt for name, or None."""
        with self._lock:
            if name not in self._cache:
                return None
            self._cache.move_to_end(name)
            return self._cache[name]

    def register(self, name: str, wav_path: str, ref_text: str | None = None):
        """
        Pre-encode reference audio and add to cache + disk.
        wav_path must already be saved; this method only computes the prompt.
        """
        logger.info(f"Encoding voice '{name}' from {wav_path} ...")
        prompt = self._model.create_voice_clone_prompt(
            ref_audio=wav_path,
            ref_text=ref_text,
        )
        with self._lock:
            self._cache[name] = prompt
            self._cache.move_to_end(name)
            if len(self._cache) > self._max_size:
                evicted, _ = self._cache.popitem(last=False)
                logger.info(f"Evicted voice '{evicted}' from LRU cache")
        self._save_to_disk(name, prompt)
        logger.info(f"Voice '{name}' registered.")
        return prompt

    def list_voices(self) -> list[dict]:
        """Return metadata list for all cached voices."""
        result = []
        with self._lock:
            names = list(self._cache.keys())
        for name in names:
            wav = os.path.join(self._voices_dir, f"{name}.wav")
            duration = None
            if os.path.exists(wav):
                try:
                    info = sf.info(wav)
                    duration = round(info.duration, 2)
                except Exception:
                    pass
            result.append({"name": name, "ref_audio": wav, "duration_s": duration})
        return result

    def __contains__(self, name: str) -> bool:
        with self._lock:
            return name in self._cache

    # ------------------------------------------------------------------ #
    # Disk persistence                                                     #
    # ------------------------------------------------------------------ #

    def _pkl_path(self, name: str) -> str:
        return os.path.join(self._prompts_dir, f"{name}.pt")

    def _prompt_to_cpu(self, prompt):
        """Move all tensor fields to CPU before saving (generate() calls .to(device) anyway)."""
        fields = {
            f.name: getattr(prompt, f.name)
            for f in dataclasses.fields(prompt)
        }
        cpu_fields = {
            k: v.cpu() if isinstance(v, torch.Tensor) else v
            for k, v in fields.items()
        }
        return type(prompt)(**cpu_fields)

    def _save_to_disk(self, name: str, prompt):
        path = self._pkl_path(name)
        try:
            torch.save(self._prompt_to_cpu(prompt), path)
            logger.info(f"Saved voice prompt to {path}")
        except Exception as e:
            logger.warning(f"Could not save voice prompt to disk: {e}")

    def _load_from_disk(self):
        loaded = 0
        for fname in sorted(os.listdir(self._prompts_dir)):
            if not fname.endswith(".pt"):
                continue
            name = fname[:-3]
            path = os.path.join(self._prompts_dir, fname)
            try:
                prompt = torch.load(path, map_location="cpu", weights_only=False)
                self._cache[name] = prompt
                loaded += 1
                logger.info(f"Loaded cached voice '{name}' from disk")
            except Exception as e:
                logger.warning(f"Could not load {path}: {e}")
        logger.info(f"Voice cache ready — {loaded} voices loaded from disk")
