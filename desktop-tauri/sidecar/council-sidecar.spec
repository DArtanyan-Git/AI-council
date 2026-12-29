# pyinstaller desktop-tauri/sidecar/council-sidecar.spec --distpath desktop-tauri/sidecar-dist --workpath build/pyinstaller
# One folder, not one file: a one-file build unpacks itself to TEMP on every start.
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).parents[1]

a = Analysis(
    [str(ROOT / "desktop-tauri" / "sidecar" / "main.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "frontend"), "frontend")],
    hiddenimports=["mcp_bridge", *collect_submodules("uvicorn"), *collect_submodules("keyring.backends")],
    excludes=["pytest", "PyInstaller", "webview", "pystray", "PIL"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, exclude_binaries=True, name="council-sidecar", console=True, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="council-sidecar", upx=False)
