import os

MODEL_PATH = os.getenv("OMNIVOICE_MODEL_PATH", "k2-fsa/OmniVoice")
PORT = int(os.getenv("PORT", "8095"))
MAX_WORKERS = int(os.getenv("MAX_WORKERS", "2"))
DEVICE = os.getenv("DEVICE", None)        # None → auto-detect (cuda if available)
DTYPE = os.getenv("DTYPE", "float16")     # float16 | bfloat16 | float32
VOICE_CACHE_MAX = int(os.getenv("VOICE_CACHE_MAX", "128"))
VOICES_DIR = os.path.join(os.path.dirname(__file__), "voices")
PROMPTS_DIR = os.path.join(os.path.dirname(__file__), "voice_prompts")
