# pyinstaller desktop-tauri/sidecar/council-sidecar.spec --distpath desktop-tauri/sidecar-dist --workpath build/pyinstaller
# One folder, not one file: a one-file build unpacks itself to TEMP on every start.
import hashlib
import sys
import tarfile
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).parents[1]

DATAS = [
    (str(ROOT / "frontend" / "dist" if (ROOT / "frontend" / "dist" / "index.html").is_file() else ROOT / "frontend"),
     "frontend/dist" if (ROOT / "frontend" / "dist" / "index.html").is_file() else "frontend"),
    (str(ROOT / "docs" / "ru"), "docs/ru"),
    (str(ROOT / "docs" / "en"), "docs/en"),
    (str(ROOT / "assets" / "ai-council.ico"), "assets"),  # the window and the tray icon of desktop-ywon
]
if (ROOT / "characters").is_dir():
    DATAS.append((str(ROOT / "characters"), "characters"))

desktop = ROOT / "desktop-ywon"
for name in ("main.cjs", "controller.cjs", "shell.cjs", "shell-preload.cjs", "voice-host.cjs", "native.cjs", "brain.cjs", "helper.cjs"):
    DATAS.append((str(desktop / name), "desktop-ywon"))
DATAS.append((str(desktop / "package.json"), "desktop-ywon"))
for name in ("vendor", "hands", "icons", "node_modules/electron/dist"):
    DATAS.append((str(desktop / name), f"desktop-ywon/{name}"))
# The native modules of the voice and of the built-in model with all they load, but not the tools that build them
for module in (desktop / "node_modules").iterdir():
    if module.name.startswith(".") or module.name in ("electron", "@electron", "@electron-internal", "@types", "cmake-js"):
        continue
    if module.name == "node-llama-cpp":
        for part in ("dist", "package.json", "LICENSE", "bins", "llama/binariesGithubRelease.json", "llama/llama.cpp.info.json"):
            if (module / part).exists():
                folder = Path("desktop-ywon/node_modules/node-llama-cpp") / part
                DATAS.append((str(module / part), str(folder if (module / part).is_dir() else folder.parent)))
        continue
    DATAS.append((str(module), f"desktop-ywon/node_modules/{module.name}"))

if sys.platform == "darwin":  # one archive, see shell_root in backend/config.py
    inside = [d for d in DATAS if d[1].split("/")[0] in ("desktop-ywon", "characters", "assets")]
    draft = Path(workpath) / "shell.tar"
    draft.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(draft, "w") as tar:
        for source, folder in inside:
            tar.add(source, folder if Path(source).is_dir() else f"{folder}/{Path(source).name}")
    archive = draft.with_name(f"shell-{hashlib.sha256(draft.read_bytes()).hexdigest()[:12]}.tar")
    draft.replace(archive)
    DATAS = [d for d in DATAS if d not in inside] + [(str(archive), ".")]

a = Analysis(
    [str(ROOT / "desktop-tauri" / "sidecar" / "main.py")],
    pathex=[str(ROOT)],
    datas=DATAS,
    hiddenimports=["mcp_bridge", "run_app", *collect_submodules("uvicorn"), *collect_submodules("keyring.backends")],
    excludes=["pytest", "PyInstaller", "webview", "pystray", "PIL"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, exclude_binaries=True, name="council-sidecar", console=True, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="council-sidecar", upx=False)
