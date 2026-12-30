"""The hands at work on a real desktop: windows, typing, keys, mouse, pictures, text recognition, sound, push-to-talk.

    python desktop-ywon/smoke-hands.py --take-the-desktop [folder for the pictures]

It takes the mouse and the keyboard for about a minute, so it is meant for a build machine. The same steps run on Windows and on a Mac."""
import base64
from contextlib import suppress
import ctypes
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable

HERE = Path(__file__).resolve().parent / "hands"
MAC = sys.platform == "darwin"
CHECKS: list[tuple[str, Callable[["Desk"], str | None]]] = []


class Skip(Exception):
    """This machine has no such thing."""


class Hands:
    def __init__(self) -> None:
        self.proc = subprocess.Popen([str(HERE / ("ywon-hands" if MAC else "ywon-hands.exe"))], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.lines = reader(self.proc)
        self.count = 0
        assert json.loads(self.lines.get(timeout=30))["ready"]

    def __call__(self, op: str, **args: Any) -> Any:
        self.count += 1
        assert self.proc.stdin
        self.proc.stdin.write((json.dumps({"id": self.count, "op": op, "args": args}) + "\n").encode())
        self.proc.stdin.flush()
        answer = json.loads(self.lines.get(timeout=40))
        if not answer["ok"]:
            raise RuntimeError(f"{op}: {answer['error']}")
        return answer["result"]


def reader(proc: subprocess.Popen[bytes]) -> "queue.Queue[str]":
    lines: queue.Queue[str] = queue.Queue()

    def read() -> None:
        assert proc.stdout
        for line in proc.stdout:
            lines.put(line.decode("utf-8").strip())

    threading.Thread(target=read, daemon=True).start()
    return lines


def until(what: Callable[[], Any], seconds: float = 15) -> Any:
    end = time.monotonic() + seconds
    while True:
        found = what()
        if found or time.monotonic() > end:
            return found
        time.sleep(.3)


class Desk:
    def __init__(self, folder: Path) -> None:
        self.hands = Hands()
        self.file = folder / "ywon-live.txt"
        self.file.write_text("\n".join(f"строка {i:03} line" for i in range(1, 201)), encoding="utf-8")
        self.id: dict[str, Any] = {}
        self.pictures = Path(sys.argv[2] if len(sys.argv) > 2 else folder)
        self.pictures.mkdir(parents=True, exist_ok=True)

    def windows(self) -> list[dict[str, Any]]:
        return self.hands("windows.list")

    def now(self) -> dict[str, Any]:
        found = [w for w in self.windows() if w["hwnd"] == self.id["hwnd"]]
        assert found, "the window is gone"
        return found[0]

    def do(self, op: str, **args: Any) -> Any:
        return self.hands(op, **self.id, **args)

    def seen(self) -> str:
        """The text on the picture. The picture stays for a person to look at."""
        shot = self.do("screen.capture")
        (self.pictures / f"window-{self.hands.count}.jpg").write_bytes(base64.b64decode(shot["image"]))
        return "\n".join(line["text"] for line in self.do("screen.read", mode="ocr")["lines"])


def step(name: str) -> Callable[[Callable[[Desk], str | None]], None]:
    return lambda fn: CHECKS.append((name, fn))


@step("open a document")
def _(d: Desk) -> str:
    d.hands("open.path", path=str(d.file))
    w = until(lambda: next((w for w in d.windows() if d.file.stem in w["title"]), None), 40)
    assert w, [w["title"] for w in d.windows()]
    d.id = {"hwnd": w["hwnd"], "pid": w["pid"]}
    return f'{w["process"]}: {w["title"]} {w["rect"]}'


@step("bring it to the front")
def _(d: Desk) -> None:
    assert d.do("windows.focus")["focused"] and d.now()["active"]


@step("maximize and restore")
def _(d: Desk) -> str:
    small = d.now()["rect"]
    d.do("windows.maximize")
    assert until(lambda: d.now()["maximized"], 5), d.now()
    large = d.now()["rect"]
    d.do("windows.restore")
    assert until(lambda: not d.now()["maximized"], 5), d.now()
    assert large[2] > small[2] and d.now()["rect"] == small, (small, large, d.now()["rect"])
    return f"{small} -> {large}"


@step("minimize and bring back")
def _(d: Desk) -> None:
    d.do("windows.minimize")
    assert until(lambda: d.now()["minimized"], 5)
    assert d.do("windows.focus")["focused"] and not d.now()["minimized"]


@step("read the text on the picture")
def _(d: Desk) -> str:
    text = d.seen()
    assert "001" in text and "line" in text, text[:300]
    return text.splitlines()[0][:60]


@step("take a picture of the window")
def _(d: Desk) -> str:
    shot = d.do("screen.capture", max_w=800)
    assert base64.b64decode(shot["image"])[:2] == b"\xff\xd8" and shot["width"] <= 800
    return f'{shot["width"]}x{shot["height"]}'


@step("take a picture of the screen")
def _(d: Desk) -> str:
    shot = d.hands("screen.capture")
    assert len(shot["image"]) > 20_000, "the picture is empty"
    return f'{shot["width"]}x{shot["height"]}'


@step("scroll")
def _(d: Desk) -> None:
    d.do("input.scroll", direction="down", amount=15)
    time.sleep(1)
    text = d.seen()
    assert text and "001" not in text, text[:200]
    d.do("input.scroll", direction="up", amount=20)
    time.sleep(1)
    assert "001" in d.seen()


@step("select all, copy, read the clipboard")
def _(d: Desk) -> None:
    d.hands("clipboard.write", text="прежнее")
    assert d.hands("clipboard.read")["text"] == "прежнее"
    d.do("input.hotkey", keys="Ctrl+A")
    d.do("input.hotkey", keys="Ctrl+C")
    time.sleep(.5)
    text = d.hands("clipboard.read")["text"]
    assert text.startswith("строка 001") and "строка 200" in text, text[:80]


@step("type over it in Russian and English, save")
def _(d: Desk) -> str:
    # After a full stop and at the start of a line macOS likes to put a capital, and two hyphens become a dash
    phrase = "проверка. без правок -- Привет, Ywon! Ёж, їжак & 100% — готово"
    started = time.monotonic()
    done = d.do("input.type", text=phrase + "\nвторая строка")
    spent = time.monotonic() - started
    assert "stopped" not in done, done
    d.do("input.hotkey", keys="Ctrl+S")
    text = until(lambda: (t := d.file.read_text(encoding="utf-8-sig")) and phrase in t and t, 6)
    assert text and text.split() == (phrase + "\nвторая строка").split(), d.file.read_text(encoding="utf-8-sig")[:200]
    return f"{done['typed']} letters in {spent:.1f} s"


@step("find the text among the elements of the window")
def _(d: Desk) -> str:
    items = d.do("screen.read", mode="a11y")["items"]
    assert any("Привет, Ywon!" in i.get("value", "") + i["name"] for i in items), items[:5]
    return f"{len(items)} elements"


@step("click")
def _(d: Desk) -> str:
    d.do("input.hotkey", keys="Ctrl+A")
    d.hands("clipboard.write", text="ничего не выделено")
    _, _, width, height = d.now()["rect"]
    clicked = d.do("input.click", x=width // 2, y=height // 2)
    time.sleep(.5)
    d.do("input.hotkey", keys="Ctrl+C")
    time.sleep(.5)
    assert d.hands("clipboard.read")["text"] == "ничего не выделено", "the click did not take the selection away"
    return clicked["type"]


@step("start a program and put two windows side by side")
def _(d: Desk) -> str:
    app = d.hands("apps.find", name="calculator" if MAC else "paint")
    assert app, "not found"
    known = {w["hwnd"] for w in d.windows()}
    d.hands("apps.launch", path=app[0]["path"], target=app[0]["target"], args=app[0]["args"])
    other = until(lambda: next((w for w in d.windows() if w["hwnd"] not in known), None), 30)
    assert other, "no window"
    d.hands("windows.arrange", hwnds=[d.id, {"hwnd": other["hwnd"], "pid": other["pid"]}])
    time.sleep(1)
    left, right = d.now()["rect"], next(w for w in d.windows() if w["hwnd"] == other["hwnd"])["rect"]
    assert left[0] < right[0], (left, right)
    d.hands("windows.close", hwnd=other["hwnd"], pid=other["pid"])
    return f'{other["process"]}: {left} {right}'


@step("volume")
def _(d: Desk) -> str:
    try:
        d.hands("volume.set", level=40)
    except RuntimeError as exc:
        raise Skip(str(exc))
    level = d.hands("volume.get")["level"]
    assert abs(level - 40) <= 4, level
    assert d.hands("volume.mute", mute=True)["muted"] and not d.hands("volume.mute", mute=False)["muted"]
    return str(level)


@step("the media key")
def _(d: Desk) -> None:
    d.hands("media", action="next")


@step("close the window")
def _(d: Desk) -> None:
    done = d.do("windows.close")
    assert done["closed"], done


def press(down: bool) -> None:
    """The right Option of a Mac: as if by a finger, not through the hands."""
    cg = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
    cg.CGEventCreateKeyboardEvent.restype = ctypes.c_void_p
    cg.CGEventCreateKeyboardEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint16, ctypes.c_bool]
    cg.CGEventSetFlags.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
    cg.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
    event = cg.CGEventCreateKeyboardEvent(None, 61, down)
    cg.CGEventSetFlags(event, 0x80040 if down else 0)
    cg.CGEventPost(0, event)


@step("hold a key to talk")
def _(d: Desk) -> str:
    if not MAC:
        raise Skip("ywon-keys.exe does not listen to presses made by a program")
    proc = subprocess.Popen([str(HERE / "ywon-hands"), "--keys", str(0xA5)], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        lines = reader(proc)
        assert lines.get(timeout=12) == "ready"
        press(True)
        time.sleep(.1)
        press(False)
        time.sleep(.5)
        assert lines.empty(), "a short press is not a talk"
        press(True)
        started = time.monotonic()
        assert lines.get(timeout=3) == "down"
        spent = time.monotonic() - started
        press(False)
        assert lines.get(timeout=3) == "up"
        return f"after {spent:.2f} s"
    finally:
        proc.kill()


def main() -> int:
    if "--take-the-desktop" not in sys.argv:
        print(__doc__)
        return 2
    failed = 0
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        desk = Desk(Path(temp).resolve())
        for name, check in CHECKS:
            started = time.monotonic()
            try:
                mark, note = "OK", check(desk) or ""
            except Skip as exc:
                mark, note = "skipped", str(exc)
            except Exception as exc:  # the other steps still tell something
                mark, note, failed = "FAILED", f"{type(exc).__name__}: {exc}"[:600], failed + 1
                with suppress(Exception):
                    shot = desk.hands("screen.capture")
                    (desk.pictures / f"failed-{failed}.jpg").write_bytes(base64.b64decode(shot["image"]))
                    note += "\n        " + str([(w["process"], w["title"]) for w in desk.windows()])
            print(f"{mark:8}{name} ({time.monotonic() - started:.1f} s) {note}", flush=True)
        desk.hands.proc.kill()
    print("failed:", failed)
    return int(bool(failed))


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUTF8", "1")
    sys.exit(main())
