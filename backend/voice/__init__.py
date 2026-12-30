"""Voice engine (whisper.cpp local + cloud Whisper + 1-click installer + local 0-token commands) and AI Polish."""

from .engine import (
    WHISPER_MODELS,
    WHISPER_TAG,
    VoiceError,
    configure_voice,
    detect_local_command,
    install_status,
    recommended_model,
    start_local_install,
    transcribe_audio,
    voice_status,
)
from .polish import polish_transcript

__all__ = [
    "WHISPER_MODELS",
    "WHISPER_TAG",
    "VoiceError",
    "configure_voice",
    "detect_local_command",
    "install_status",
    "polish_transcript",
    "recommended_model",
    "start_local_install",
    "transcribe_audio",
    "voice_status",
]
