"""Settings of the screen character: one place for the server, the desktop shell and the settings page.

The set and the limits follow the original Ywon (packages/shared/src/settings.ts, character.ts). The desktop shell keeps
its own copy in <DATA_DIR>/youWon/view.json, so the character looks right before the server has answered.
"""

from __future__ import annotations

import json
import re
import sys
from typing import Any

from .. import config, storage
from . import packs

KEY = "character_settings"
PTT_KEYS = ("off", "capslock", "rctrl", "ralt", "f9", "pause", "scroll")
VOICES = {
    "vosk-female_1": ("ru", "Ювон, женский 1 (основной)", "tts-vosk-ru-0.9"),
    "vosk-female_2": ("ru", "Женский 2", "tts-vosk-ru-0.9"),
    "vosk-male_0": ("ru", "Мужской 1", "tts-vosk-ru-0.9"),
    "vosk-male_1": ("ru", "Мужской 2", "tts-vosk-ru-0.9"),
    "supertonic-ru-f1": ("ru", "Supertonic, женский 1 (быстрый)", "tts-supertonic-3"),
    "supertonic-ru-f2": ("ru", "Supertonic, женский 2 (быстрый)", "tts-supertonic-3"),
    "supertonic-ru-m1": ("ru", "Supertonic, мужской 1 (быстрый)", "tts-supertonic-3"),
    "supertonic-ru-m2": ("ru", "Supertonic, мужской 2 (быстрый)", "tts-supertonic-3"),
    "en_US-ljspeech": ("en", "LJ (US, female)", "tts-piper-en_US-ljspeech"),
    "en_GB-alba": ("en", "Alba (UK, female)", "tts-piper-en_GB-alba"),
    "en_US-john": ("en", "John (US, male)", "tts-piper-en_US-john"),
    "en_US-joe": ("en", "Joe (US, male)", "tts-piper-en_US-joe"),
    "supertonic-en-f1": ("en", "Supertonic, female 1", "tts-supertonic-3"),
    "supertonic-en-f2": ("en", "Supertonic, female 2", "tts-supertonic-3"),
    "supertonic-en-m1": ("en", "Supertonic, male 1", "tts-supertonic-3"),
    "supertonic-en-m2": ("en", "Supertonic, male 2", "tts-supertonic-3"),
}

# The woman and the man of the original, and the voices they speak with. The character and the voice change together
MALE = frozenset({"vosk-male_0", "vosk-male_1", "supertonic-ru-m1", "supertonic-ru-m2", "en_US-john", "en_US-joe", "supertonic-en-m1", "supertonic-en-m2"})
VOICE_KEYS = ("voiceId", "voiceIdEn")
MAIN_VOICES = ("vosk-female_1", "vosk-male_1", "en_US-ljspeech", "en_US-john")
CHOSEN = "character_voices"  # what each of them spoke with last

# name -> (default, rule). A rule is a tuple of allowed values, a pair of limits, or a type.
FIELDS: dict[str, tuple[Any, Any]] = {
    # Look
    "characterId": ("ywon", ("ywon", "ignis")),
    "mode": ("character", ("character", "reactor", "quiet")),
    "size": ("medium", ("small", "medium", "large")),
    "placement": ("corner", ("corner", "free")),
    "corner": ("bottom-right", ("bottom-right", "bottom-left", "top-right", "top-left")),
    "freePos": (None, "point"),
    "opacity": (100, [30, 100]),
    "glow": ("brand", ("brand", "sky", "rose", "amber", "moon")),
    "energy": (50, [0, 100]),
    "lookAtCursor": (True, bool),
    "quickBar": (True, bool),
    "bubbleShow": (True, bool),
    "fullscreen": ("hide", ("hide", "stay")),
    "sleepAfterSec": (120, [15, 3600]),
    "lowPower": (False, bool),
    # Hearing and voice
    "voiceEnabled": (True, bool),
    "voiceId": ("vosk-female_1", tuple(v for v, meta in VOICES.items() if meta[0] == "ru")),
    "voiceIdEn": ("en_US-ljspeech", tuple(v for v, meta in VOICES.items() if meta[0] == "en")),
    "wakeName": (True, bool),
    "wakeSensitivity": ("normal", ("normal", "high", "max")),
    "wakeReply": (True, bool),
    "bargeIn": (True, bool),
    "keepListening": (True, bool),
    "listenPauseMs": (1500, (800, 1500, 2000, 3000)),
    "punctuation": (True, bool),
    "sayStress": ({}, "words"),
    # Caps Lock tells a Mac only that it was pressed, not that it is still held
    "pttKey": ("ralt" if sys.platform == "darwin" else "capslock", PTT_KEYS),
    "talkHotkey": ("Ctrl+Alt+Y", "hotkey"),
    "stopHotkey": ("Ctrl+Alt+Q", "hotkey"),
    # Manner of speech
    "relationship": ("partner", ("business", "partner", "organizer", "quiet")),
    "address": ("ty", ("ty", "vy")),
    "userName": ("", "name"),
    "chattiness": (40, [0, 100]),
    "humor": (30, [0, 100]),
    "greet": (True, bool),
    "celebrate": (True, bool),
    # Who thinks
    "brain": ("auto", ("auto", "local", "connected")),
    # fast: a light model and the shortest reasoning for the conversation, long work goes to the full one. full: as the member is set
    "pace": ("fast", ("fast", "full")),
    # Phrases for the agent the character is attached to: answer through its CLI or type into its window
    "delivery": ("answer", ("answer", "type")),
}
DEFAULTS = {name: default for name, (default, _) in FIELDS.items()}


def _clean(name: str, value: Any) -> Any:
    """The value as it may be stored. ValueError: it cannot."""
    rule = FIELDS[name][1]
    bad = ValueError(f"Недопустимое значение {name}: {value!r}")
    if rule is bool:
        if not isinstance(value, bool):
            raise bad
        return value
    if isinstance(rule, tuple):
        if value not in rule:
            raise bad
        return value
    if isinstance(rule, list):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise bad
        return max(rule[0], min(rule[1], round(value)))
    if rule == "point":
        if value is None:
            return None
        if not isinstance(value, dict) or not all(isinstance(value.get(k), (int, float)) for k in ("x", "y")):
            raise bad
        return {"x": round(value["x"]), "y": round(value["y"])}
    if rule == "name":
        return re.sub(r"[<>\"'`{}\[\]\\\x00-\x1f]", "", str(value)).strip()[:40]
    if rule == "hotkey":
        text = "+".join(p.strip() for p in str(value or "").split("+") if p.strip())
        if text and not re.fullmatch(r"(?:(?:Ctrl|Alt|Shift|Win)\+)+(?:[A-Z0-9]|F(?:[1-9]|1[0-9]|2[0-4])|Space)", text):
            raise ValueError("Сочетание должно выглядеть как Ctrl+Alt+Y.")
        return text
    # "words": a word -> the same word with a mark of the stress (в+оду)
    if not isinstance(value, dict) or len(value) > 200:
        raise bad
    return {str(k)[:40].lower(): str(v)[:60] for k, v in value.items() if str(k).strip() and "+" in str(v)}


def whose(voice: str) -> str:
    return "ignis" if voice in MALE else "ywon"


def male() -> bool:
    return get_settings()["characterId"] == "ignis"


def _chosen() -> dict[str, dict[str, str]]:
    try:
        return json.loads(storage.get_setting(CHOSEN, "") or "{}")
    except ValueError:
        return {}


def _match_voices(s: dict[str, Any]) -> dict[str, Any]:
    """A voice of the other one gives way: to the last voice of this character, else to one like it, and first to one that is downloaded."""
    for key in VOICE_KEYS:
        now, who = s[key], s["characterId"]
        if whose(now) == who:
            continue
        lang, _, pack = VOICES[now]
        last = _chosen().get(who, {}).get(key)
        fitting = [v for v, meta in VOICES.items() if meta[0] == lang and whose(v) == who]
        s[key] = min(fitting, key=lambda v: (not packs.find(VOICES[v][2]), v != last, VOICES[v][2] != pack, v not in MAIN_VOICES))
    return s


def get_settings() -> dict[str, Any]:
    raw = storage.get_setting(KEY, "")
    if not raw:  # what the first version of the overlay has remembered
        try:
            raw = (config.data_dir() / "youWon" / "view.json").read_text(encoding="utf-8")
        except OSError:
            raw = "{}"
    try:
        saved = json.loads(raw)
    except ValueError:
        saved = {}
    out = {**DEFAULTS, "characterId": None}
    for name, value in (saved.items() if isinstance(saved, dict) else ()):
        if name in FIELDS:
            try:
                out[name] = _clean(name, value)
            except ValueError:
                pass
    # Settings of a version without the choice: a man's voice there means the man
    out["characterId"] = out["characterId"] or next((who for key in VOICE_KEYS if (who := whose(out[key])) != "ywon"), "ywon")
    return _match_voices(out)


def set_settings(changes: dict[str, Any]) -> dict[str, Any]:
    unknown = [name for name in changes if name not in FIELDS]
    if unknown:
        raise ValueError(f"Нет такой настройки персонажа: {', '.join(unknown)}")
    current = get_settings()
    before = {key: current[key] for key in ("characterId", *VOICE_KEYS)}
    clean = {name: _clean(name, value) for name, value in changes.items()}
    if "characterId" not in clean and (voice := next((clean[key] for key in VOICE_KEYS if key in clean), None)):
        clean["characterId"] = whose(voice)
    current.update(clean)
    if current["characterId"] != before["characterId"]:
        storage.set_setting(CHOSEN, json.dumps({**_chosen(), before.pop("characterId"): before}))
    _match_voices(current)
    storage.set_setting(KEY, json.dumps(current, ensure_ascii=False))
    return current


def describe() -> str:
    """The settings with their allowed values, for a model that changes them at the request of the user."""
    now = get_settings()

    def rule(name: str) -> str:
        allowed = FIELDS[name][1]
        if allowed is bool:
            return "true|false"
        if isinstance(allowed, tuple):
            return "|".join(map(str, allowed))
        return f"{allowed[0]}–{allowed[1]}" if isinstance(allowed, list) else str(allowed)

    return "\n".join(f"{name} = {json.dumps(now[name], ensure_ascii=False)} ({rule(name)})" for name in FIELDS)


def manner() -> str:
    """How to talk, for the system prompt."""
    s = get_settings()
    kind = {
        "business": "по-деловому: факты и действие, без лирики",
        "partner": "как напарник: тепло, просто, на равных",
        "organizer": "как собранный организатор: помогай доводить дела до конца, напоминай о сроках",
        "quiet": "сдержанно: только по делу, без лишних вопросов",
    }[s["relationship"]]
    parts = [f"Говори {kind}.", "Обращайся на «ты»." if s["address"] == "ty" else "Обращайся на «вы»."]
    if s["userName"]:
        parts.append(f"Пользователя зовут {s['userName']}.")
    parts.append("Отвечай одной-двумя фразами." if s["chattiness"] < 35 else "Можно отвечать подробнее, если это полезно."
                 if s["chattiness"] > 70 else "Отвечай коротко, обычно до трёх фраз.")
    if s["humor"] > 60:
        parts.append("Уместные шутки приветствуются.")
    elif s["humor"] < 15:
        parts.append("Без шуток.")
    parts.append("О себе говори в мужском роде." if s["characterId"] == "ignis" else "О себе говори в женском роде.")
    return " ".join(parts)
