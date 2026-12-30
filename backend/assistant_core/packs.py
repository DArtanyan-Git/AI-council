"""Downloadable parts of the character: hearing, the name, voices and the built-in model.

The catalogue is the one of the original Ywon (desktop-ywon/vendor/packs.json): pinned addresses, sizes and SHA-256. The
layout on the disk is the same too, so parts already downloaded by the original program are used from its folder and
never downloaded twice. Nothing starts to download without the user.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import shutil
import tarfile
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Callable

import httpx2

from .. import config

CATALOG = config.shell_root() / "desktop-ywon" / "vendor" / "packs.json"
HEARING = ["vad-silero-v5", "stt-gigaam-v2-ctc", "kws-vosk-small-streaming"]
# What the first start offers. The second voice is lighter and answers sooner on a weak computer
BUNDLES: dict[str, dict[str, Any]] = {
    "hearing": {"ru": HEARING, "en": ["vad-silero-v5", "stt-parakeet-110m-en", "kws-gigaspeech-en"]},
    "voice": {"ru": ["tts-vosk-ru-0.9", "stress-ruaccent-tiny"], "en": ["tts-piper-en_US-ljspeech"]},
    "voice_fast": {"ru": ["tts-supertonic-3", "stress-ruaccent-tiny"], "en": ["tts-supertonic-3"]},
    "punctuation": {"ru": ["stt-gigaam-v3-punct"], "en": []},
    "brain": {"ru": ["qwen3-4b-q4km"], "en": ["qwen3-4b-q4km"]},
}
# The site of the author gives 0.4 MB a second: half an hour for the Russian voice. The same files lie unpacked in a place that is fifty
# times faster. It belongs to somebody else, so the sums below are of the files from the author's archive, and that one stays in reserve
_FAST = "https://huggingface.co/drakulavich/vosk-tts-ru-0.9-multi/resolve/37c7b45a32b3fa62f3a2bbce89677080dcd2107f/"
MIRRORS: dict[str, list[dict[str, Any]]] = {
    "tts-vosk-ru-0.9": [
        {"name": name, "url": _FAST + name, "bytes": size, "sha256": sha} for name, size, sha in (
            ("bert/model.onnx", 654361598, "2e2f1740eaae5e29c2b4844625cbb01ff644b2b5fb0560bd34374c35d8a092c1"),
            ("bert/vocab.txt", 1780720, "bbe5063cc3d7a314effd90e9c5099cf493b81f2b9552c155264e16eeab074237"),
            ("model.onnx", 179314533, "0fa5a36b22a8bf7fe7179a3882c6371d2c01e5317019e717516f892d329c24b9"),
            ("dictionary", 101431118, "2939e72c170bb41ac8e256828cca1c5fac4db1e36717f9f53fde843b00a220ba"),
            ("config.json", 1518, "e155fb266a730e1858a2420442b465acf08a3236dffad7d1a507bf155b213d50"),
        )
    ],
}
RESERVE = 500 * 2**20  # bytes to leave free on the disk
SAFE_NAME = re.compile(r"(?!\.{1,2}$)[\w.-]{1,120}")


class Cancelled(Exception):
    pass


def catalog() -> list[dict[str, Any]]:
    try:
        data = json.loads(CATALOG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    # The brain lies in its own folder, like in the original
    return [*data["voice"], *({**m, "group": "brain", "sub": "llm"} for m in data["brain"])]


def own_dir() -> Path:
    override = os.environ.get("AI_COUNCIL_MODELS_DIR", "").strip()
    return Path(override) if override else config.data_dir() / "models"


def original_dir() -> Path | None:
    """Parts downloaded by the original Ywon: read only."""
    base = Path.home() / "Library" / "Application Support" if sys.platform == "darwin" else os.environ.get("APPDATA")
    path = Path(base) / "Ywon Widget" / "models" if base else None
    return path if path and path.is_dir() else None


def folders() -> list[Path]:
    second = original_dir()
    return [own_dir(), *([second] if second else [])]


def _place(part: dict[str, Any], root: Path) -> Path:
    name = part.get("folder") or part["file"]
    assert SAFE_NAME.fullmatch(name)
    return root / part.get("sub", "") / name


def _verified(part: dict[str, Any], root: Path) -> bool:
    place = _place(part, root)
    try:
        if part.get("folder"):
            return (place / ".ok").read_text(encoding="utf-8").strip() == part["sha256"] and all(
                (place / f["name"]).stat().st_size == f["bytes"] for f in part.get("files") or []
            )
        mark = place.with_name(place.name + ".sha256")
        return place.stat().st_size == part["bytes"] and mark.read_text(encoding="utf-8").strip() == part["sha256"]
    except OSError:
        return False


def find(part_id: str) -> Path | None:
    """The part ready for use."""
    part = next((p for p in catalog() if p["id"] == part_id), None)
    return next((_place(part, root) for root in folders() if _verified(part, root)), None) if part else None


def _sha256(path: Path, cancelled: Callable[[], bool]) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while block := fh.read(4 << 20):
            if cancelled():
                raise Cancelled
            digest.update(block)
    return digest.hexdigest()


def _inside(root: Path, name: str) -> Path:
    target = (root / name).resolve()
    if not target.is_relative_to(root.resolve()):
        raise ValueError("Архив пытается записать файл за пределы своей папки")
    return target


def unpack(archive: Path, kind: str, dest: Path) -> None:
    dest.mkdir(parents=True)
    if kind == "zip":
        with zipfile.ZipFile(archive) as z:
            for name in z.namelist():
                _inside(dest, name)
            z.extractall(dest)
    elif kind == "tar.bz2":
        with tarfile.open(archive, "r:bz2") as t:
            t.extractall(dest, filter="data")
    else:
        raise ValueError(f"Неизвестный архив {kind}")


class Downloads:
    """One part after another in the background. A stopped download continues from the same byte."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._queue: list[str] = []
        self._now: dict[str, Any] | None = None
        self._errors: dict[str, str] = {}
        self._stop: set[str] = set()
        self._scale = 1.0
        self._thread: threading.Thread | None = None
        self.on_ready: Callable[[str], None] = lambda _part: None

    def status(self) -> dict[str, Any]:
        roots, second = folders(), original_dir()
        with self._lock:
            now, queue, errors = dict(self._now) if self._now else None, list(self._queue), dict(self._errors)
        items = []
        for part in catalog():
            ready = next((root for root in roots if _verified(part, root)), None)
            state = "ready" if ready else "absent"
            done = part["bytes"] if ready else 0
            if now and now["id"] == part["id"]:
                state, done = now["state"], now["done"]
            elif part["id"] in queue:
                state = "queued"
            elif not ready and part["id"] in errors:
                state = "error"
            items.append({
                **{k: part.get(k) for k in ("id", "title", "about", "bytes", "group", "voices", "lang", "license")},
                "state": state, "done": done, "error": errors.get(part["id"], "") if state == "error" else "",
                "shared": ready is not None and ready == second,
            })
        free = shutil.disk_usage(next(p for p in (own_dir(), *own_dir().parents) if p.exists())).free
        return {"items": items, "bundles": BUNDLES, "free": free, "folder": str(own_dir()), "busy": now is not None}

    def start(self, ids: list[str]) -> None:
        known = {p["id"]: p for p in catalog()}
        for part_id in ids:
            if part_id not in known:
                raise ValueError(f"Нет такого пакета: {part_id}")
        with self._lock:
            for part_id in ids:
                busy = part_id in self._queue or (self._now and self._now["id"] == part_id)
                self._stop.discard(part_id)
                if not busy and not any(_verified(known[part_id], root) for root in folders()):
                    self._errors.pop(part_id, None)
                    self._queue.append(part_id)
            if self._queue and not (self._thread and self._thread.is_alive()):
                self._thread = threading.Thread(target=self._work, daemon=True)
                self._thread.start()

    def cancel(self, part_id: str = "") -> None:
        with self._lock:
            now = [self._now["id"]] if self._now else []
            wanted = [part_id] if part_id else [*self._queue, *now]
            self._queue = [p for p in self._queue if p not in wanted]
            self._stop.update(p for p in wanted if p in now)

    def remove(self, part_id: str) -> None:
        part = next((p for p in catalog() if p["id"] == part_id), None)
        if not part:
            raise ValueError(f"Нет такого пакета: {part_id}")
        self.cancel(part_id)
        place = _place(part, own_dir())
        for path in (place, place.with_name(place.name + ".sha256"), *self._temporary(part)):
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)

    @staticmethod
    def _temporary(part: dict[str, Any]) -> list[Path]:
        base = own_dir() / part.get("sub", "")
        return [base / (part["file"] + ".part"), base / (part.get("folder", part["file"]) + ".downloading"), base / (part.get("folder", part["file"]) + ".unpacking")]

    def _work(self) -> None:
        while True:
            with self._lock:
                if not self._queue:
                    self._thread = None
                    return
                part_id = self._queue.pop(0)
                self._now = {"id": part_id, "state": "downloading", "done": 0}
            part = next(p for p in catalog() if p["id"] == part_id)
            error = ""
            try:
                self._fetch(part)
            except Cancelled:
                pass
            except (OSError, ValueError, httpx2.HTTPError, tarfile.TarError, zipfile.BadZipFile) as exc:
                error = str(exc) or type(exc).__name__
            with self._lock:
                self._now = None
                self._stop.discard(part_id)
                if error:
                    self._errors[part_id] = error
            if _verified(part, own_dir()):
                self.on_ready(part_id)

    def _stopped(self, part_id: str) -> bool:
        return part_id in self._stop

    def _set(self, **fields: Any) -> None:
        with self._lock:
            if self._now:
                if "done" in fields:
                    fields["done"] = int(fields["done"] * self._scale)
                self._now.update(fields)

    def _fetch(self, part: dict[str, Any]) -> None:
        root = own_dir() / part.get("sub", "")
        root.mkdir(parents=True, exist_ok=True)
        archive, loose, unpacked = self._temporary(part)
        if shutil.disk_usage(root).free < part["bytes"] + RESERVE:
            raise OSError("Не хватает места на диске")
        stopped = lambda: self._stopped(part["id"])  # noqa: E731
        place = _place(part, own_dir())
        mirror = MIRRORS.get(part["id"])
        if mirror and not archive.exists():
            try:
                self._scale = part["bytes"] / sum(f["bytes"] for f in mirror)  # unpacked files are larger than the archive
                self._collect(mirror, loose, place, part["sha256"], stopped)
                return
            except (OSError, ValueError, httpx2.HTTPError):
                pass  # what has come stays: without the network the archive fails too, and the next try goes on from here
            finally:
                self._scale = 1.0
        if part.get("files"):
            self._collect(part["files"], loose, place, part["sha256"], stopped)
            return
        self._pull(part["url"], archive, part["bytes"], part["sha256"], 0, stopped)
        if part.get("unpack"):
            self._set(state="unpacking")
            shutil.rmtree(unpacked, ignore_errors=True)
            try:
                unpack(archive, part["unpack"], unpacked)
                self._finish(unpacked / part["folder"], place, part["sha256"])
            finally:
                shutil.rmtree(unpacked, ignore_errors=True)
            archive.unlink(missing_ok=True)
            shutil.rmtree(loose, ignore_errors=True)
        else:
            os.replace(archive, place)
            place.with_name(place.name + ".sha256").write_text(part["sha256"], encoding="utf-8")

    def _collect(self, files: list[dict[str, Any]], loose: Path, place: Path, sha: str, stopped: Callable[[], bool]) -> None:
        """A part that comes as separate files."""
        loose.mkdir(exist_ok=True)
        base = 0
        for f in files:
            assert all(SAFE_NAME.fullmatch(step) for step in f["name"].split("/"))
            target = loose / f["name"]
            target.parent.mkdir(exist_ok=True)
            if not (target.is_file() and target.stat().st_size == f["bytes"] and _sha256(target, stopped) == f["sha256"]):
                self._pull(f["url"], target.with_name(target.name + ".part"), f["bytes"], f["sha256"], base, stopped)
                os.replace(target.with_name(target.name + ".part"), target)
            base += f["bytes"]
        self._finish(loose, place, sha)

    @staticmethod
    def _finish(ready: Path, place: Path, sha: str) -> None:
        if not ready.is_dir():
            raise ValueError("В архиве не та папка")
        shutil.rmtree(place, ignore_errors=True)
        os.replace(ready, place)
        (place / ".ok").write_text(sha, encoding="utf-8")

    def _pull(self, url: str, dest: Path, size: int, sha: str, base: int, stopped: Callable[[], bool]) -> None:
        problem: Exception | None = None
        for attempt in range(5):
            have = dest.stat().st_size if dest.exists() else 0
            if have >= size:
                break
            try:
                with httpx2.stream("GET", url, headers={"Range": f"bytes={have}-"}, follow_redirects=True, timeout=30) as resp:
                    if resp.status_code == 200:
                        have = 0
                    elif resp.status_code != 206:
                        raise OSError(f"Сервер ответил HTTP {resp.status_code}")
                    self._set(state="downloading", done=base + have)
                    with dest.open("ab" if have else "wb") as fh:
                        for block in resp.iter_bytes(1 << 18):
                            if stopped():
                                raise Cancelled
                            if have + len(block) > size:
                                raise ValueError("Файл больше, чем должен быть")
                            fh.write(block)
                            have += len(block)
                            self._set(done=base + have)
            except (httpx2.HTTPError, OSError) as exc:
                problem = exc
                for _ in range(20 * (attempt + 1)):
                    if stopped():
                        raise Cancelled from exc
                    time.sleep(0.1)
        if not dest.exists() or dest.stat().st_size != size:
            raise OSError(f"Не удалось скачать до конца: {problem or 'файл оборвался'}")
        self._set(state="verifying")
        if _sha256(dest, stopped) != sha:
            dest.unlink()
            raise ValueError("Контрольная сумма не совпала, файл удалён")


downloads = Downloads()
