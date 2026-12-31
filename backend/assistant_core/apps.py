"""Open what the user has named: a program wherever it lies on this computer, or a well-known site.

First the search of the original (the Start menu, the Store). Then shortcuts of the desktop, the list of installed programs
and the usual folders, then the sites, and at last all the disks. Names come from speech, so they are compared loosely.
"""

from __future__ import annotations

import asyncio
import difflib
import os
import re
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

from . import hands

WAIT = 8.0  # seconds the user waits for all the disks
WALK = 180.0  # the search goes on in the background, so that the next time everything is known
KEEP = 1800.0  # and how long the result is remembered
NOISE = re.compile(r"unins|setup|install|update|crash|helper|report|redist|деинстал|удал[ие]", re.I)
SHELLS = {"powershell", "pwsh", "cmd", "wscript", "cscript", "mshta", "rundll32", "regsvr32", "regedit", "bash", "python", "pythonw", "node", "wt"}
SKIP = {"windows", "$recycle.bin", "system volume information", "node_modules", ".git", "winsxs", "temp", "tmp", "package cache", "site-packages",
        "__pycache__", ".venv", "venv", "installer", "driverstore", "windowsapps", "recovery"}
WORDS = re.compile(r"\b(?:мне|пожалуйста|программ[уа]|приложени[ея]|сайт|сервис|the|app|application|program|site|website)\b", re.I)
# Names of one site are divided by |
SITES = {
    "https://www.youtube.com/": "youtube|ютуб|ютюб|ютьюб|ютуп", "https://www.google.com/": "google|гугл", "https://ya.ru/": "yandex|яндекс",
    "https://mail.google.com/": "gmail|гмейл|джимейл|гугл почта", "https://mail.yandex.ru/": "яндекс почта", "https://mail.ru/": "mail.ru|мейл ру",
    "https://vk.com/": "vk|вк|вконтакте", "https://web.telegram.org/": "telegram|телеграм|телеграмм|телега", "https://web.whatsapp.com/": "whatsapp|вотсап|ватсап|вацап",
    "https://www.instagram.com/": "instagram|инстаграм|инстаграмм|инста", "https://www.facebook.com/": "facebook|фейсбук", "https://www.tiktok.com/": "tiktok|тикток|тик ток",
    "https://x.com/": "twitter|твиттер", "https://www.reddit.com/": "reddit|реддит", "https://www.pinterest.com/": "pinterest|пинтерест",
    "https://www.linkedin.com/": "linkedin|линкедин", "https://www.netflix.com/": "netflix|нетфликс", "https://www.twitch.tv/": "twitch|твич",
    "https://rutube.ru/": "rutube|рутуб", "https://dzen.ru/": "dzen|дзен", "https://www.kinopoisk.ru/": "kinopoisk|кинопоиск", "https://open.spotify.com/": "spotify|спотифай",
    "https://music.youtube.com/": "youtube music|ютуб музыка", "https://music.yandex.ru/": "яндекс музыка", "https://github.com/": "github|гитхаб",
    "https://chatgpt.com/": "chatgpt|чат гпт|чат джипити|чатгпт", "https://gemini.google.com/": "gemini|гемини|джемини", "https://claude.ai/": "claude|клод",
    "https://www.perplexity.ai/": "perplexity|перплексити", "https://www.notion.so/": "notion|ноушен", "https://www.figma.com/": "figma|фигма", "https://www.canva.com/": "canva|канва",
    "https://trello.com/": "trello|трелло", "https://discord.com/app": "discord|дискорд", "https://ru.wikipedia.org/": "wikipedia|википедия|википедию",
    "https://www.google.com/maps": "google maps|гугл карты|карты", "https://yandex.ru/maps/": "яндекс карты", "https://translate.google.com/": "google translate|гугл переводчик|переводчик",
    "https://drive.google.com/": "google drive|гугл диск", "https://docs.google.com/": "google docs|гугл документы", "https://calendar.google.com/": "google calendar|гугл календарь",
    "https://www.ozon.ru/": "ozon|озон", "https://www.wildberries.ru/": "wildberries|вайлдберриз|вайлдберис", "https://www.avito.ru/": "avito|авито",
    "https://www.amazon.com/": "amazon|амазон", "https://www.booking.com/": "booking|букинг", "https://www.gosuslugi.ru/": "госуслуги", "https://zoom.us/": "zoom|зум",
}
NAMES = {name: url for url, names in SITES.items() for name in names.split("|")}
_LATIN = str.maketrans({**dict(zip("абвгдезийклмнопрстуфхыэ", "abvgdeziiklmnoprstufhie")), "ё": "e", "ъ": "", "ь": "", "ж": "zh", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch", "ю": "u", "я": "ia"})


class NotFound(hands.HandsError):
    pass


def plain(text: str) -> str:
    return " ".join(re.sub(r"[^\w.+#]+", " ", WORDS.sub(" ", text.casefold().replace("ё", "е"))).split()).strip(".")


def _key(text: str) -> str:
    """The same for "Фотошоп" and "Photoshop", as far as letters can tell."""
    low = plain(text).translate(_LATIN)
    for a, b in (("ph", "f"), ("ch", "h"), ("ck", "k"), ("c", "k"), ("w", "v"), ("x", "ks"), ("y", "i"), ("j", "i")):
        low = low.replace(a, b)
    return re.sub(r"[^a-z0-9+#]+", "", low)


def likeness(asked: str, label: str, loose: bool = True) -> float:
    """1: the same name. 0.8 and more is close enough to open it. loose: with a mistake inside of the word."""
    a, b = _key(asked), _key(label)
    if len(a) < 2 or not b:
        return 0.0
    if a == b:
        return 1.0
    words = [_key(w) for w in re.split(r"[\s_.-]+", label)]
    if len(a) >= 3 and (b.startswith(a) or a in words):
        return (0.98 if a in words else 0.9) - min(len(b) - len(a), 40) / 1000  # the shortest name first
    if not loose:
        return 0.0
    ratio = max(difflib.SequenceMatcher(None, a, w).ratio() for w in (b, *words))
    return ratio if ratio >= (0.8 if len(a) >= 5 else 0.85) and len(a) >= 4 else 0.0


def site(name: str) -> str | None:
    asked = plain(name)
    if asked in NAMES:
        return NAMES[asked]
    near = difflib.get_close_matches(asked, NAMES, 1, 0.85) if len(asked) >= 5 else []
    return NAMES[near[0]] if near else None


def _names(asked: str) -> list[str]:
    """«Ютуб» is called "YouTube" on the disk."""
    url = site(asked)
    return list(dict.fromkeys([asked, SITES[url].split("|")[0]])) if url else [asked]


def _best(asked: str, found: list[tuple[str, str]]) -> tuple[str, str] | None:
    names, wanted = _names(asked), site(asked)
    # "YouTube Music" is not "YouTube". And a name that is known is not looked for with mistakes: "клод" is not "Cloud"
    others = (row for row in found if not wanted or NAMES.get(plain(row[0]), wanted) == wanted)
    score, label, path = max(((max(likeness(n, label, not wanted) for n in names), label, path) for label, path in others), default=(0.0, "", ""))
    return (label, path) if score >= 0.8 else None


def _allowed(path: str) -> bool:
    stem = Path(path).stem
    return not NOISE.search(stem) and stem.casefold() not in SHELLS


def _listed() -> list[tuple[str, str]]:
    """What the computer itself knows: shortcuts, the list of installed programs, the folders of programs."""
    if sys.platform == "darwin":
        return _mac()
    import winreg

    out: list[tuple[str, str]] = []
    env = os.environ
    for root in (Path.home() / "Desktop", Path.home() / "OneDrive" / "Desktop", Path(env.get("PUBLIC", r"C:\Users\Public")) / "Desktop",
                 *(Path(env[v]) / "Microsoft" / "Windows" / "Start Menu" for v in ("APPDATA", "PROGRAMDATA") if v in env)):
        for folder, _, names in os.walk(root):  # does not stop at a folder that may not be read
            out += [(os.path.splitext(n)[0], os.path.join(folder, n)) for n in names if n.casefold().endswith((".lnk", ".url", ".appref-ms")) and _allowed(n)]
    for hive, view in ((winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY), (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY), (winreg.HKEY_CURRENT_USER, 0)):
        try:
            top = winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", 0, winreg.KEY_READ | view)
        except OSError:
            continue
        with top:
            for i in range(winreg.QueryInfoKey(top)[0]):
                try:
                    with winreg.OpenKey(top, winreg.EnumKey(top, i)) as entry:
                        name, icon = (str(winreg.QueryValueEx(entry, v)[0]) for v in ("DisplayName", "DisplayIcon"))
                except OSError:
                    continue
                path = re.sub(r",-?\d+$", "", icon).strip('" ')
                if path.casefold().endswith(".exe") and _allowed(path) and os.path.isfile(path):
                    out.append((name, path))
    for base in (*(env[v] for v in ("ProgramFiles", "ProgramFiles(x86)") if v in env), os.path.join(env.get("LOCALAPPDATA", ""), "Programs")):
        for folder, inner, names in os.walk(base):
            if folder[len(base):].count(os.sep) >= 2:
                inner.clear()
            out += [(n[:-4], os.path.join(folder, n)) for n in names if n.casefold().endswith(".exe") and _allowed(n)]
    return out


def _mac() -> list[tuple[str, str]]:
    try:
        done = subprocess.run(["/usr/bin/mdfind", "kMDItemContentType == 'com.apple.application-bundle'"], capture_output=True, text=True, timeout=20, check=False)
        paths = set(done.stdout.splitlines())
    except (OSError, subprocess.SubprocessError):
        paths = set()
    for root in ("/Applications", str(Path.home() / "Applications"), "/System/Applications"):  # Spotlight may be switched off
        paths |= {str(p) for depth in ("*.app", "*/*.app") for p in Path(root).glob(depth)}
    # A program inside of another one is its part
    return [(Path(p).stem, p) for p in sorted(paths) if ".app/" not in p and _allowed(p)]


def _drives() -> list[str]:
    import ctypes

    return [f"{c}:\\" for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if ctypes.windll.kernel32.GetDriveTypeW(f"{c}:\\") == 3]


class Disks:
    """All programs on all the disks. The folders near the root first."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._walks: list[threading.Thread] = []
        self._found: list[tuple[str, str]] = []
        self._since = -KEEP

    def programs(self) -> list[tuple[str, str]]:
        if sys.platform != "win32":
            return []  # Spotlight has already told about the whole disk
        with self._lock:
            if time.monotonic() - self._since >= KEEP and not any(t.is_alive() for t in self._walks):
                self._since, self._found = time.monotonic(), []
                self._walks = [threading.Thread(target=self._walk, args=(d, self._found), daemon=True) for d in _drives()]
                for t in self._walks:
                    t.start()
            walks, found = self._walks, self._found
        end = time.monotonic() + WAIT
        for t in walks:
            t.join(max(0.0, end - time.monotonic()))
        return list(found)

    @staticmethod
    def _walk(drive: str, found: list[tuple[str, str]]) -> None:
        todo, end = deque([drive]), time.monotonic() + WALK
        while todo and time.monotonic() < end:
            try:
                with os.scandir(todo.popleft()) as entries:
                    for e in entries:
                        low = e.name.casefold()
                        if e.is_dir(follow_symlinks=False):
                            if low not in SKIP:
                                todo.append(e.path)
                        elif low.endswith(".exe") and _allowed(e.name):
                            found.append((e.name[:-4], e.path))
            except OSError:
                continue


disks = Disks()


def _start(path: str) -> None:
    try:
        if sys.platform == "darwin":
            subprocess.run(["/usr/bin/open", path], check=True, timeout=20, capture_output=True)
        else:
            os.startfile(path)  # type: ignore[attr-defined]
    except (OSError, subprocess.SubprocessError) as exc:
        raise hands.HandsError(f"«{Path(path).stem}» не запускается: {exc}") from exc


async def launch(name: str, confirm: hands.Confirm, sites: bool = True) -> str:
    """Opens it and tells what has been opened. NotFound: there is no such program and no such site."""
    asked = plain(name) or name.strip()
    hands.check("launch")
    for called in _names(asked):
        ready = await hands.helper.call("prepare", tool="ywon_launch", args={"app": called})
        if not ready.get("error"):
            await hands.perform(ready, confirm)
            return f"Открываю {called}."
    if found := _best(asked, await asyncio.to_thread(_listed)):
        await asyncio.to_thread(_start, found[1])
        return f"Открываю {found[0]}."
    if sites and (url := site(asked)):
        await hands.tool("ywon_open", {"target": url}, confirm)
        return f"Программы «{asked}» на компьютере нет, открываю сайт в браузере."
    if sites and (found := _best(asked, await asyncio.to_thread(disks.programs))):
        # It lies outside of the folders of programs, a downloaded file for example: the user has to see what will start
        if not await confirm(f"Запустить {found[0]}?", [found[1]]):
            raise hands.Denied("Пользователь не разрешил это действие. Не повторяй его и не ищи обход.")
        await asyncio.to_thread(_start, found[1])
        return f"Открываю {found[0]}."
    raise NotFound(f"Не нашла «{asked}» ни среди программ на всех дисках, ни среди известных сайтов.")
