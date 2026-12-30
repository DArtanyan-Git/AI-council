"""Local voice recognition (whisper.cpp), optional cloud Whisper (Groq/OpenAI), and 0-token local voice commands (SPEC §8)."""

from __future__ import annotations

import asyncio
import base64
import io
import os
import platform
import re
import shutil
import subprocess
import tempfile
import threading
import zipfile
from pathlib import Path
from typing import Any

import httpx
import httpx2

from .. import config, storage
from ..security import vault

# Pinned whisper.cpp release tag (SPEC §8.1 / P0_VERIFICATION: v1.9.x releases have no binaries; use b... tags).
WHISPER_TAG = "b5907"
WHISPER_WIN_X64_URL = f"https://github.com/ggml-org/whisper.cpp/releases/download/{WHISPER_TAG}/whisper-bin-x64.zip"
WHISPER_HF_BASE = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main"
WHISPER_MODELS: dict[str, dict[str, Any]] = {
    "tiny": {"file": "ggml-tiny.bin", "size_mb": 75, "min_ram_gb": 2, "label": "Tiny (быстрая, ~75 МБ)"},
    "base": {"file": "ggml-base.bin", "size_mb": 148, "min_ram_gb": 4, "label": "Base (лёгкая, ~148 МБ)"},
    "small": {"file": "ggml-small.bin", "size_mb": 488, "min_ram_gb": 8, "label": "Small (баланс RU/EN, ~488 МБ)"},
    "large-v3-turbo-q5": {
        "file": "ggml-large-v3-turbo-q5_0.bin",
        "size_mb": 574,
        "min_ram_gb": 12,
        "label": "Large v3 Turbo Q5 (макс. точность RU, ~574 МБ)",
    },
}

_install_lock = threading.Lock()
_install_state: dict[str, Any] = {
    "running": False,
    "stage": "idle",  # idle | downloading_cli | downloading_model | done | error
    "model": "",
    "progress": 0,
    "detail": "",
    "error": "",
}

# Local 0-token assistant commands (SPEC §8.6)
_LOCAL_COMMANDS: list[tuple[str, re.Pattern[str]]] = [
    ("stop_speaking", re.compile(r"^\s*(?:замолчи|тихо|стоп\s*голос|хватит\s*говорить|shut\s*up|be\s*quiet|stop\s*speaking)\s*[.!?]*\s*$", re.I)),
    ("summon_council", re.compile(r"^\s*(?:собери\s+совет|позови\s+совет|созови\s+совет|summon\s+(?:the\s+)?council|gather\s+council)\s*[.!?]*\s*$", re.I)),
    ("hide_assistant", re.compile(r"^\s*(?:спрячься|скройся|уйди|свернись|hide|go\s+away)\s*[.!?]*\s*$", re.I)),
]


class VoiceError(RuntimeError):
    """Text shown to the user."""


def models_dir() -> Path:
    d = config.data_dir() / "models"
    d.mkdir(parents=True, exist_ok=True)
    return d


def find_whisper_cli() -> str:
    """Locate whisper.cpp CLI binary inside <DATA_DIR>/models/bin or PATH."""
    bin_dir = models_dir() / "bin"
    candidates = [
        bin_dir / "whisper-cli.exe",
        bin_dir / "whisper-cli",
        bin_dir / "main.exe",
        bin_dir / "main",
    ]
    for c in candidates:
        if c.is_file():
            return str(c)
    for name in ("whisper-cli.exe", "whisper-cli", "whisper-cpp"):
        if found := shutil.which(name):
            return found
    return ""


def _total_ram_gb() -> float:
    try:
        if os.name == "nt":
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            st = MEMORYSTATUSEX(dwLength=ctypes.sizeof(MEMORYSTATUSEX))
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return st.ullTotalPhys / (1024**3)
        elif hasattr(os, "sysconf"):
            pages = os.sysconf("SC_PHYS_PAGES")
            size = os.sysconf("SC_PAGE_SIZE")
            return (pages * size) / (1024**3)
    except Exception:
        pass
    return 8.0


def recommended_model() -> str:
    ram = _total_ram_gb()
    if ram >= 14:
        return "large-v3-turbo-q5"
    if ram >= 7:
        return "small"
    if ram >= 4:
        return "base"
    return "tiny"


def installed_models() -> list[str]:
    root = models_dir()
    return [name for name, meta in WHISPER_MODELS.items() if (root / meta["file"]).is_file()]


def voice_settings() -> dict[str, Any]:
    return {
        "engine": storage.get_setting("voice_engine", "auto"),  # auto | local | groq | openai | browser
        "model": storage.get_setting("voice_model", recommended_model()),
        "language": storage.get_setting("voice_language", "ru"),
        "polish_enabled": storage.get_setting("voice_polish", "1") == "1",
        "tts_enabled": storage.get_setting("voice_tts", "0") == "1",
    }


def configure_voice(
    *,
    engine: str | None = None,
    model: str | None = None,
    language: str | None = None,
    polish_enabled: bool | None = None,
    tts_enabled: bool | None = None,
) -> dict[str, Any]:
    if engine in ("auto", "local", "groq", "openai", "browser"):
        storage.set_setting("voice_engine", engine)
    if model in WHISPER_MODELS:
        storage.set_setting("voice_model", model)
    if language in ("ru", "en", "auto"):
        storage.set_setting("voice_language", language)
    if polish_enabled is not None:
        storage.set_setting("voice_polish", "1" if polish_enabled else "0")
    if tts_enabled is not None:
        storage.set_setting("voice_tts", "1" if tts_enabled else "0")
    return voice_status()


def _cloud_key(provider: str) -> str | None:
    try:
        return vault.get_secret(f"http_{provider}")
    except vault.VaultUnavailable:
        return None


def voice_status() -> dict[str, Any]:
    cfg = voice_settings()
    cli = find_whisper_cli()
    installed = installed_models()
    has_groq = bool(_cloud_key("groq"))
    has_openai = bool(_cloud_key("openai"))
    return {
        **cfg,
        "whisper_tag": WHISPER_TAG,
        "whisper_cli": cli,
        "local_ready": bool(cli and installed),
        "can_auto_install": platform.system().lower() == "windows",
        "install": install_status(),
        "installed_models": installed,
        "recommended_model": recommended_model(),
        "models_catalog": WHISPER_MODELS,
        "cloud_ready": {"groq": has_groq, "openai": has_openai},
        "platform": platform.system().lower(),
        "ram_gb": round(_total_ram_gb(), 1),
    }


def install_status() -> dict[str, Any]:
    with _install_lock:
        return dict(_install_state)


def _set_install(**fields: Any) -> None:
    with _install_lock:
        _install_state.update(fields)


def _download_with_progress(url: str, dest: Path, stage: str, label: str, start_pct: int, end_pct: int) -> None:
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.parent.mkdir(parents=True, exist_ok=True)
    with httpx.Client(follow_redirects=True, timeout=120.0) as client:
        with client.stream("GET", url) as resp:
            if resp.status_code != 200:
                raise VoiceError(f"Не удалось скачать {label} (HTTP {resp.status_code}).")
            total = int(resp.headers.get("content-length") or 0)
            done = 0
            with open(tmp, "wb") as fh:
                for chunk in resp.iter_bytes(chunk_size=131072):
                    if not chunk:
                        continue
                    fh.write(chunk)
                    done += len(chunk)
                    if total > 0:
                        pct = start_pct + int((done / total) * (end_pct - start_pct))
                        mb_done, mb_tot = done / (1024 * 1024), total / (1024 * 1024)
                        _set_install(stage=stage, progress=min(end_pct, pct), detail=f"{label}: {mb_done:.1f} / {mb_tot:.1f} МБ")
    os.replace(tmp, dest)


def _install_worker(model_name: str) -> None:
    try:
        meta = WHISPER_MODELS.get(model_name) or WHISPER_MODELS["small"]
        root = models_dir()
        bin_dir = root / "bin"

        # 1. Install whisper-cli binary on Windows if not present
        if not find_whisper_cli():
            if platform.system().lower() != "windows":
                raise VoiceError("Автоматическая загрузка whisper-cli доступна на Windows; на macOS/Linux установите whisper-cpp через brew/пакетный менеджер.")
            _set_install(stage="downloading_cli", progress=5, detail="Скачиваем движок распознавания речи...")
            zip_path = root / f"whisper-{WHISPER_TAG}.zip"
            _download_with_progress(WHISPER_WIN_X64_URL, zip_path, "downloading_cli", "Движок речи", 5, 25)
            bin_dir.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(zip_path) as zf:
                for member in zf.namelist():
                    base = Path(member).name
                    if base.lower().endswith((".exe", ".dll")):
                        with zf.open(member) as src, open(bin_dir / base, "wb") as dst:
                            shutil.copyfileobj(src, dst)
            zip_path.unlink(missing_ok=True)
            if not find_whisper_cli():
                raise VoiceError("Архив скачан, но whisper-cli.exe внутри не найден.")

        # 2. Download selected GGML model if not already present
        model_path = root / meta["file"]
        if not model_path.is_file():
            url = f"{WHISPER_HF_BASE}/{meta['file']}"
            _set_install(stage="downloading_model", progress=25, detail=f"Скачиваем модель {meta['label']}...")
            _download_with_progress(url, model_path, "downloading_model", f"Модель {model_name}", 25, 98)

        storage.set_setting("voice_model", model_name)
        storage.set_setting("voice_engine", "local")
        _set_install(running=False, stage="done", progress=100, detail=f"Готово! Локальная модель {model_name} установлена.", error="")
    except Exception as exc:
        _set_install(running=False, stage="error", detail="", error=str(exc))


def start_local_install(model_name: str | None = None) -> dict[str, Any]:
    """Start background download of whisper.cpp CLI + chosen GGML model into <DATA_DIR>/models/."""
    chosen = model_name if model_name in WHISPER_MODELS else voice_settings()["model"]
    with _install_lock:
        if _install_state["running"]:
            return dict(_install_state)
        _install_state.update({
            "running": True,
            "stage": "downloading_cli",
            "model": chosen,
            "progress": 2,
            "detail": "Подготовка загрузки...",
            "error": "",
        })
    t = threading.Thread(target=_install_worker, args=(chosen,), daemon=True)
    t.start()
    return install_status()


def detect_local_command(text: str) -> str | None:
    """Recognize local 0-token assistant voice commands without calling any LLM (SPEC §8.6)."""
    for cmd_name, pattern in _LOCAL_COMMANDS:
        if pattern.match(text or ""):
            return cmd_name
    return None


async def _transcribe_local(audio_bytes: bytes, ext: str, model_name: str, language: str) -> str:
    cli = find_whisper_cli()
    if not cli:
        raise VoiceError("Локальный бинарник whisper.cpp не установлен. Выберите облачный Whisper (Groq/OpenAI) или установите whisper.cpp.")
    meta = WHISPER_MODELS.get(model_name) or WHISPER_MODELS["small"]
    model_path = models_dir() / meta["file"]
    if not model_path.is_file():
        raise VoiceError(f"Модель {model_name} ({meta['file']}) не загружена в {models_dir()}.")

    def run_cli() -> str:
        with tempfile.TemporaryDirectory(prefix="aic-voice-") as tmp:
            src = Path(tmp) / f"in{ext}"
            src.write_bytes(audio_bytes)
            wav = src
            if ext.lower() != ".wav":
                ffmpeg = shutil.which("ffmpeg")
                if not ffmpeg:
                    raise VoiceError("Для конвертации аудио в WAV нужен ffmpeg (или отправляйте WAV).")
                wav = Path(tmp) / "in.wav"
                conv = subprocess.run(
                    [ffmpeg, "-y", "-i", str(src), "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(wav)],
                    capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if conv.returncode != 0:
                    raise VoiceError("Не удалось конвертировать аудио в WAV.")
            cmd = [cli, "-m", str(model_path), "-f", str(wav), "--no-timestamps"]
            if language and language != "auto":
                cmd += ["-l", language]
            done = subprocess.run(
                cmd, capture_output=True, timeout=180, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if done.returncode != 0:
                err = done.stderr.decode("utf-8", "replace").strip()[:300]
                raise VoiceError(f"whisper.cpp завершился с ошибкой: {err}")
            return done.stdout.decode("utf-8", "replace").strip()

    return await asyncio.to_thread(run_cli)


async def _transcribe_cloud(audio_bytes: bytes, filename: str, provider: str, language: str) -> str:
    key = _cloud_key(provider)
    if not key:
        raise VoiceError(f"Нет ключа {provider.title()} в системном хранилище. Добавьте подключение в «Подключениях».")
    url = (
        "https://api.groq.com/openai/v1/audio/transcriptions"
        if provider == "groq"
        else "https://api.openai.com/v1/audio/transcriptions"
    )
    model = "whisper-large-v3-turbo" if provider == "groq" else "whisper-1"
    data = {"model": model}
    if language and language != "auto":
        data["language"] = language
    async with httpx2.AsyncClient(timeout=60) as client:
        resp = await client.post(
            url,
            headers={"Authorization": f"Bearer {key}"},
            data=data,
            files={"file": (filename, audio_bytes, "audio/webm")},
        )
        if resp.status_code != 200:
            raise VoiceError(f"{provider.title()} Whisper вернул HTTP {resp.status_code}: {resp.text[:250]}")
        payload = resp.json()
        return str(payload.get("text") or "").strip()


async def transcribe_audio(
    audio_b64: str,
    *,
    filename: str = "dictation.webm",
    engine: str | None = None,
    language: str | None = None,
) -> dict[str, Any]:
    """Decode base64/data-URL audio and transcribe via local whisper.cpp or cloud Groq/OpenAI Whisper."""
    raw_str = (audio_b64 or "").strip()
    if "," in raw_str and raw_str.startswith("data:"):
        raw_str = raw_str.split(",", 1)[1]
    try:
        audio_bytes = base64.b64decode(raw_str)
    except Exception as exc:
        raise VoiceError(f"Некорректные аудиоданные: {exc}") from exc
    if not audio_bytes:
        raise VoiceError("Пустая аудиозапись.")
    if len(audio_bytes) > 25 * 1024 * 1024:
        raise VoiceError("Аудиозапись больше 25 МБ.")

    cfg = voice_settings()
    chosen = engine or cfg["engine"]
    lang = language or cfg["language"]
    ext = Path(filename or "dictation.webm").suffix or ".webm"

    if chosen == "auto":
        st = voice_status()
        if st["local_ready"]:
            chosen = "local"
        elif st["cloud_ready"]["groq"]:
            chosen = "groq"
        elif st["cloud_ready"]["openai"]:
            chosen = "openai"
        else:
            raise VoiceError(
                "Ни локальный whisper.cpp, ни облачный Groq/OpenAI Whisper не настроены. "
                "Используйте быстрый режим браузера или добавьте ключ Groq/OpenAI в «Подключениях»."
            )

    if chosen == "local":
        text = await _transcribe_local(audio_bytes, ext, cfg["model"], lang)
    elif chosen in ("groq", "openai"):
        text = await _transcribe_cloud(audio_bytes, filename, chosen, lang)
    else:
        raise VoiceError(f"Неподдерживаемый движок распознавания: {chosen}")

    command = detect_local_command(text)
    return {"text": text, "engine": chosen, "language": lang, "command": command}
