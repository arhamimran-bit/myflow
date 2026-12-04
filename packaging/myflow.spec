# PyInstaller spec: builds dist/MyFlow/MyFlow.exe (one folder, no console window).
# Build:  pyinstaller --noconfirm packaging/myflow.spec
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

ROOT = SPECPATH + "/.."

datas = collect_data_files("faster_whisper")  # silero VAD model
binaries = collect_dynamic_libs("ctranslate2")

a = Analysis(
    [ROOT + "/run.py"],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=["pystray._win32", "win32timezone"],
    excludes=["nvidia", "keyboard", "matplotlib", "pandas", "scipy", "torch", "IPython", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="MyFlow",
    icon=ROOT + "/assets/icon.ico",
    console=False,
    upx=False,
    version=None,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="MyFlow")
