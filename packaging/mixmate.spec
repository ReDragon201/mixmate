# PyInstaller recipe for the downloadable MixMate app. Build with:  python packaging/build.py
#
# Produces a folder-style app (faster to start than a single-file exe, which would
# unpack ~300 MB to a temp folder on every launch):
# - macOS:   dist/MixMate.app
# - Windows: dist/MixMate/MixMate.exe (plus its support files)
# - Linux:   dist/MixMate/MixMate
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parent
sys.path.insert(0, str(ROOT))
from mixmate import __version__  # noqa: E402

ASSETS = ROOT / "mixmate" / "assets"
datas = [
    (str(path), "samples") for path in sorted((ROOT / "samples").glob("*.mp3"))
] + [
    (str(ASSETS / name), "mixmate/assets") for name in ("icon.png", "icon_256.png", "icon.ico", "icon.icns")
]
# CustomTkinter's themes and fonts; librosa's data files and the .pyi stubs its lazy loader reads.
datas += collect_data_files("customtkinter")
datas += collect_data_files("librosa", includes=["**/*.pyi", "**/*.json", "**/*.txt", "**/*.csv", "**/*.npz"])

# librosa imports its submodules lazily (on first use), so PyInstaller can't see them.
hiddenimports = collect_submodules("librosa") + ["matplotlib.backends.backend_tkagg"]

analysis = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    datas=datas,
    hiddenimports=hiddenimports,
    # Large packages MixMate never uses (pulled in only as optional extras).
    excludes=["IPython", "jupyter", "notebook", "pytest", "PyQt5", "PyQt6", "PySide2", "PySide6", "wx"],
    noarchive=False,
)
pyz = PYZ(analysis.pure)

icon = str(ASSETS / ("icon.icns" if sys.platform == "darwin" else "icon.ico"))
exe = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="MixMate",
    console=False,               # a normal app window, no terminal
    icon=icon,
    upx=False,
)
app_folder = COLLECT(exe, analysis.binaries, analysis.datas, name="MixMate", upx=False)

if sys.platform == "darwin":
    app = BUNDLE(
        app_folder,
        name="MixMate.app",
        icon=icon,
        bundle_identifier="io.github.mixmate.app",
        version=__version__,
        info_plist={
            "CFBundleDisplayName": "MixMate",
            "CFBundleShortVersionString": __version__,
            "CFBundleVersion": __version__,
            "LSApplicationCategoryType": "public.app-category.music",
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "11.0",
        },
    )
