# pyinstaller desktop-tauri/sidecar/council-sidecar.spec --distpath desktop-tauri/sidecar-dist --workpath build/pyinstaller
# One folder, not one file: a one-file build unpacks itself to TEMP on every start.
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).parents[1]

DATAS = [
    (str(ROOT / "frontend" / "dist" if (ROOT / "frontend" / "dist" / "index.html").is_file() else ROOT / "frontend"),
     "frontend/dist" if (ROOT / "frontend" / "dist" / "index.html").is_file() else "frontend"),
    (str(ROOT / "docs" / "ru"), "docs/ru"),
    (str(ROOT / "docs" / "en"), "docs/en"),
]
if (ROOT / "characters").is_dir():
    DATAS.append((str(ROOT / "characters"), "characters"))

desktop = ROOT / "desktop-ywon"
for name in ("main.cjs", "controller.cjs", "package.json"):
    DATAS.append((str(desktop / name), "desktop-ywon"))
for name in ("vendor", "node_modules/electron/dist"):
    DATAS.append((str(desktop / name), f"desktop-ywon/{name}"))

a = Analysis(
    [str(ROOT / "desktop-tauri" / "sidecar" / "main.py")],
    pathex=[str(ROOT)],
    datas=DATAS,
    hiddenimports=["mcp_bridge", *collect_submodules("uvicorn"), *collect_submodules("keyring.backends")],
    excludes=["pytest", "PyInstaller", "webview", "pystray", "PIL"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, exclude_binaries=True, name="council-sidecar", console=True, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="council-sidecar", upx=False)
