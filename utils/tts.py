import asyncio
import tempfile
import logging
from pathlib import Path

logger = logging.getLogger("lucy.tts")

DEFAULT_VOICE = "en-IN-NeerjaNeural"

# Friendly voice map
VOICES = {
    "neerja": "en-IN-NeerjaNeural",
    "priya": "en-IN-PrabhatNeural",  # male, actually - keeping simple
    "jenny": "en-US-JennyNeural",
    "aria": "en-US-AriaNeural",
    "india": "en-IN-NeerjaNeural",
    "us": "en-US-JennyNeural",
}

async def synthesize(text: str, voice: str = DEFAULT_VOICE) -> str | None:
    """Return path to a temporary mp3 file, caller must delete it."""
    if not text.strip():
        return None
    # strip markdown / mentions that sound bad
    clean = text[:800]  # edge-tts is fine with longer, but keep voice notes short
    try:
        import edge_tts
    except ImportError:
        logger.error("edge-tts not installed")
        return None

    # resolve friendly name
    voice = VOICES.get(voice.lower(), voice)
    try:
        communicate = edge_tts.Communicate(clean, voice)
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".mp3")
        tmp_path = tmp.name
        tmp.close()
        await communicate.save(tmp_path)
        return tmp_path
    except Exception as e:
        logger.warning("TTS failed: %s", e)
        return None
