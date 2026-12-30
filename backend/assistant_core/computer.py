"""Embedded PC Control ('руки и глаза') ported from Ywon's computer.ts concept into native Python.

Every action is strictly gated by user-controlled toggles in Settings -> Security (`assistant_permissions`):
- open_links_apps: open web URLs (YouTube, sites) and launch installed apps
- read_screen: list open windows, take screenshots, read clipboard
- input_control: media/volume keys, window focus/minimize/maximize, typing/hotkeys
- app_control: let the assistant manage AI Council rooms, rounds, tasks, and MCP integrations
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
import sys
import uuid
import webbrowser
from pathlib import Path
from typing import Any

from .. import config, storage

DEFAULT_PERMS: dict[str, Any] = {
    "open_links_apps": True,
    "read_screen": False,
    "input_control": False,
    "app_control": True,
    "overlay_autostart": True,
    "target_mode": "ai_council",  # ai_council | antigravity | codex | claude
}

KNOWN_SITES: dict[str, tuple[str, str]] = {
    "youtube": ("YouTube", "https://www.youtube.com"),
    "ютуб": ("YouTube", "https://www.youtube.com"),
    "ютьюб": ("YouTube", "https://www.youtube.com"),
    "github": ("GitHub", "https://github.com"),
    "гитхаб": ("GitHub", "https://github.com"),
    "google": ("Google", "https://www.google.com"),
    "гугл": ("Google", "https://www.google.com"),
    "yandex": ("Яндекс", "https://ya.ru"),
    "яндекс": ("Яндекс", "https://ya.ru"),
    "telegram": ("Telegram Web", "https://web.telegram.org"),
    "notion": ("Notion", "https://www.notion.so"),
    "gmail": ("Gmail", "https://mail.google.com"),
    "почту": ("Gmail", "https://mail.google.com"),
    "openrouter": ("OpenRouter", "https://openrouter.ai"),
}

KNOWN_APPS_WIN: dict[str, tuple[str, list[str]]] = {
    "блокнот": ("Блокнот", ["notepad.exe"]),
    "notepad": ("Notepad", ["notepad.exe"]),
    "калькулятор": ("Калькулятор", ["calc.exe"]),
    "calc": ("Calculator", ["calc.exe"]),
    "проводник": ("Проводник", ["explorer.exe"]),
    "explorer": ("Explorer", ["explorer.exe"]),
    "терминал": ("PowerShell", ["powershell.exe"]),
    "powershell": ("PowerShell", ["powershell.exe"]),
    "vscode": ("VS Code", ["code"]),
    "код": ("VS Code", ["code"]),
    "chrome": ("Chrome", ["chrome.exe"]),
    "хром": ("Chrome", ["chrome.exe"]),
    "edge": ("Edge", ["msedge.exe"]),
}


def get_permissions() -> dict[str, Any]:
    raw = storage.get_setting("assistant_permissions", "")
    out = dict(DEFAULT_PERMS)
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                for k in out:
                    if k in parsed:
                        out[k] = parsed[k]
        except ValueError:
            pass
    return out


def set_permissions(updates: dict[str, Any]) -> dict[str, Any]:
    cur = get_permissions()
    for k in ("open_links_apps", "read_screen", "input_control", "app_control"):
        if k in updates and updates[k] is not None:
            cur[k] = bool(updates[k])
    if updates.get("target_mode") in ("ai_council", "antigravity", "codex", "claude"):
        cur["target_mode"] = updates["target_mode"]
    storage.set_setting("assistant_permissions", json.dumps(cur, ensure_ascii=False))
    return cur


def _require_perm(key: str, label: str) -> str | None:
    perms = get_permissions()
    if not perms.get(key):
        return f"Действие «{label}» сейчас выключено. Включите его в «Настройки → Безопасность → Разрешения помощника»."
    return None


def open_url(url: str) -> dict[str, Any]:
    if err := _require_perm("open_links_apps", "Открытие сайтов и программ"):
        return {"ok": False, "error": err}
    if not re.match(r"^https?://", url, re.I):
        return {"ok": False, "error": "Разрешены только ссылки http:// и https://."}
    webbrowser.open(url)
    return {"ok": True, "message": f"Открыл {url}"}


def launch_app(query: str) -> dict[str, Any]:
    if err := _require_perm("open_links_apps", "Открытие сайтов и программ"):
        return {"ok": False, "error": err}
    low = (query or "").strip().lower()
    if sys.platform == "win32":
        for key, (label, cmd) in KNOWN_APPS_WIN.items():
            if key in low:
                try:
                    subprocess.Popen(cmd, creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
                    return {"ok": True, "message": f"Запустил {label}."}
                except OSError as exc:
                    return {"ok": False, "error": f"Не удалось запустить {label}: {exc}"}
        # Search Start Menu shortcuts safely
        start_dirs = [
            Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
            Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        ]
        for sdir in start_dirs:
            if not sdir.is_dir():
                continue
            for lnk in sdir.rglob("*.lnk"):
                if low in lnk.stem.lower():
                    os.startfile(str(lnk))  # type: ignore[attr-defined]
                    return {"ok": True, "message": f"Запустил {lnk.stem}."}
    return {"ok": False, "error": f"Программа «{query}» не найдена."}


def list_windows() -> dict[str, Any]:
    if err := _require_perm("read_screen", "Чтение экрана и окон"):
        return {"ok": False, "error": err}
    if sys.platform != "win32":
        return {"ok": False, "error": "Список окон пока поддерживается только на Windows."}
    titles: list[dict[str, Any]] = []
    user32 = ctypes.windll.user32
    EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd: int, _lparam: int) -> bool:
        if user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                t = buf.value.strip()
                if t and t != "Program Manager":
                    titles.append({"hwnd": str(hwnd), "title": t})
        return True

    user32.EnumWindows(EnumWindowsProc(_cb), 0)
    return {"ok": True, "windows": titles[:25]}


def media_or_volume(action: str) -> dict[str, Any]:
    if err := _require_perm("input_control", "Управление вводом, медиа и громкостью"):
        return {"ok": False, "error": err}
    if sys.platform != "win32":
        return {"ok": False, "error": "Управление медиа/громкостью пока поддерживается только на Windows."}
    vk_map = {
        "mute": 0xAD,
        "volume_down": 0xAE,
        "volume_up": 0xAF,
        "next": 0xB0,
        "prev": 0xB1,
        "play_pause": 0xB3,
    }
    vk = vk_map.get(action)
    if not vk:
        return {"ok": False, "error": f"Неизвестное действие: {action}"}
    repeats = 5 if action in ("volume_down", "volume_up") else 1
    for _ in range(repeats):
        ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
        ctypes.windll.user32.keybd_event(vk, 0, 2, 0)
    return {"ok": True, "message": f"Выполнено: {action}."}


def capture_screenshot() -> dict[str, Any]:
    if err := _require_perm("read_screen", "Чтение экрана и окон"):
        return {"ok": False, "error": err}
    if sys.platform != "win32":
        return {"ok": False, "error": "Скриншот пока поддерживается только на Windows."}
    out_dir = config.uploads_dir() / "assistant"
    out_dir.mkdir(parents=True, exist_ok=True)
    fname = f"screen_{uuid.uuid4().hex[:8]}.png"
    target = out_dir / fname
    ps = (
        "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
        "$b = [System.Windows.Forms.SystemInformation]::VirtualScreen; "
        "$bmp = New-Object System.Drawing.Bitmap($b.Width, $b.Height); "
        "$g = [System.Drawing.Graphics]::FromImage($bmp); "
        "$g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size); "
        f"$bmp.Save('{str(target)}', [System.Drawing.Imaging.ImageFormat]::Png); "
        "$g.Dispose(); $bmp.Dispose()"
    )
    res = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", ps],
        capture_output=True, timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if res.returncode != 0 or not target.is_file():
        return {"ok": False, "error": "Не удалось сделать снимок экрана."}
    return {"ok": True, "path": str(target), "url": f"/api/uploads/assistant/{fname}", "message": "Снимок экрана сохранён."}


def focus_window(query: str) -> dict[str, Any]:
    if err := _require_perm("input_control", "Управление вводом и окнами"):
        return {"ok": False, "error": err}
    if sys.platform != "win32":
        return {"ok": False, "error": "Переключение окон поддерживается только на Windows."}
    q = (query or "").strip().lower()
    if not q:
        return {"ok": False, "error": "Не указано название окна."}
    wins = list_windows()
    if not wins.get("ok"):
        return wins
    match = next((w for w in wins.get("windows", []) if q in w["title"].lower()), None)
    if not match:
        return {"ok": False, "error": f"Окно «{query}» не найдено среди открытых."}
    hwnd = int(match["hwnd"])
    user32 = ctypes.windll.user32
    SW_RESTORE = 9
    user32.ShowWindow(hwnd, SW_RESTORE)
    user32.SetForegroundWindow(hwnd)
    return {"ok": True, "window": match, "message": f"Переключил на окно «{match['title']}»."}


def get_clipboard() -> dict[str, Any]:
    if err := _require_perm("read_screen", "Чтение экрана и буфера"):
        return {"ok": False, "error": err}
    if sys.platform != "win32":
        return {"ok": False, "error": "Чтение буфера пока поддерживается только на Windows."}
    res = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
        capture_output=True, text=True, errors="replace", timeout=5,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    txt = (res.stdout or "").strip()
    return {"ok": True, "text": txt, "message": f"В буфере обмена:\n\n{txt[:600]}" if txt else "Буфер обмена пуст."}


def try_direct_pc_action(text: str) -> dict[str, Any] | None:
    """Fast 0-token router for clear PC commands ('открой YouTube', 'запусти блокнот', 'сделай тише', 'какие окна открыты', 'переключись на...')."""
    raw = (text or "").strip()
    low = raw.lower()

    # 1. Switch / focus window
    m_focus = re.match(r"^(?:пожалуйста,?\s*)?(?:переключись\s+на|перейди\s+в|покажи\s+окно|фокус\s+на)\s+(.+?)[.!?]*$", low)
    if m_focus:
        return focus_window(m_focus.group(1).strip())

    # 2. Clipboard read
    if re.search(r"\b(?:что\s+в\s+буфере|прочитай\s+буфер|буфер\s+обмена)\b", low):
        return get_clipboard()

    # 3. Open explicit URL or known site (e.g., "открой YouTube" / "открой https://...")
    m_open = re.match(r"^(?:пожалуйста,?\s*)?(?:открой|открыть|запусти|запустить|включи|open|launch)\s+(.+?)[.!?]*$", low)
    if m_open:
        target = m_open.group(1).strip()
        m_url = re.search(r"https?://\S+", raw)
        if m_url:
            return open_url(m_url.group(0))
        for kw, (label, url) in KNOWN_SITES.items():
            if kw in target:
                res = open_url(url)
                if res.get("ok"):
                    res["message"] = f"Открыл **{label}** в браузере."
                return res
        # Try launching a local app
        return launch_app(target)

    # 4. Volume / media shortcuts
    if re.search(r"\b(?:выключи\s+звук|без\s+звука|mute)\b", low):
        return media_or_volume("mute")
    if re.search(r"\b(?:сделай\s+тише|убавь\s+звук|тише\s+звук)\b", low):
        return media_or_volume("volume_down")
    if re.search(r"\b(?:сделай\s+громче|прибавь\s+звук|громче\s+звук)\b", low):
        return media_or_volume("volume_up")
    if re.search(r"\b(?:поставь\s+на\s+паузу|пауза\s+музык|продолжи\s+музык)\b", low):
        return media_or_volume("play_pause")

    # 5. Open windows list
    if re.search(r"\b(?:какие\s+окна\s+открыты|список\s+окон|открытые\s+окна)\b", low):
        res = list_windows()
        if res.get("ok"):
            lines = "\n".join(f"- {w['title']}" for w in res["windows"][:15])
            res["message"] = f"Сейчас открыты окна:\n{lines}" if lines else "Видимых окон не найдено."
        return res

    # 6. Screenshot
    if re.search(r"\b(?:сделай\s+скриншот|снимок\s+экрана|сфоткай\s+экран)\b", low):
        return capture_screenshot()

    return None
