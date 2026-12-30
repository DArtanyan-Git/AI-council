"""Voice engine (whisper.cpp local + cloud Whisper + local 0-token commands) and AI Polish (SPEC §8)."""

from .engine import (
    WHISPER_TAG,
    detect_local_command,
    recommended_model,
    transcribe_audio,
    voice_status,
)
from .polish import polish_transcript

__all__ = [
    "WHISPER_TAG",
    "detect_local_command",
    "polish_transcript",
    "recommended_model",
    "transcribe_audio",
    "voice_status",
]
