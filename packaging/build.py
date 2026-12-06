"""Build the downloadable MixMate app for the computer this runs on.

    pip install -r requirements.txt pyinstaller
    python packaging/build.py

Steps:
1. PyInstaller builds the app from packaging/mixmate.spec.
2. The built app runs its own self-test (analyses a sample song with the bundled
   libraries), so a package with something missing fails here, not on a user's computer.
3. The app is packed for download, into dist/release/:
   - macOS:   MixMate-<version>-macOS-<arm64|x86_64>.dmg (drag MixMate into Applications)
   - Windows: MixMate-<version>-Windows.zip
   - Linux:   MixMate-<version>-Linux-x86_64.tar.gz

A Mac builds the Mac app, a Windows PC the Windows app; GitHub Actions builds both
(see .github/workflows/release.yml).
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
RELEASE = DIST / "release"
sys.path.insert(0, str(ROOT))
from mixmate import __version__  # noqa: E402


def run(command: list[str], **kwargs) -> None:
    print("$", " ".join(command), flush=True)
    subprocess.run(command, check=True, **kwargs)


def build() -> None:
    run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
         "--distpath", str(DIST), "--workpath", str(ROOT / "build"), str(ROOT / "packaging" / "mixmate.spec")])


def executable() -> Path:
    if sys.platform == "darwin":
        return DIST / "MixMate.app" / "Contents" / "MacOS" / "MixMate"
    return DIST / "MixMate" / ("MixMate.exe" if sys.platform == "win32" else "MixMate")


def self_test() -> None:
    """Run the built app's --self-test in a throwaway data folder, and fail the build if it fails."""
    with tempfile.TemporaryDirectory() as home:
        env = dict(os.environ)
        # Keep the test's database and caches away from the real user's library.
        env.update(HOME=home, APPDATA=home, XDG_DATA_HOME=home, USERPROFILE=home)
        report = Path(home) / "self-test.txt"
        result = subprocess.run([str(executable()), "--self-test", str(report)], env=env, timeout=600)
        text = report.read_text(encoding="utf-8") if report.exists() else "(no report written)"
        print(text)
        if result.returncode != 0 or "self-test OK" not in text:
            sys.exit(f"The built app failed its self-test (exit code {result.returncode}).")


def package() -> Path:
    RELEASE.mkdir(parents=True, exist_ok=True)
    if sys.platform == "darwin":
        arch = "arm64" if platform.machine() == "arm64" else "x86_64"
        target = RELEASE / f"MixMate-{__version__}-macOS-{arch}.dmg"
        with tempfile.TemporaryDirectory() as staging:
            # The disk image shows MixMate next to a shortcut to Applications: drag one onto the other.
            run(["ditto", str(DIST / "MixMate.app"), str(Path(staging) / "MixMate.app")])
            os.symlink("/Applications", Path(staging) / "Applications")
            target.unlink(missing_ok=True)
            run(["hdiutil", "create", "-volname", "MixMate", "-srcfolder", staging,
                 "-fs", "HFS+", "-format", "UDZO", "-ov", str(target)])
        return target
    if sys.platform == "win32":
        target = RELEASE / f"MixMate-{__version__}-Windows"
        return Path(shutil.make_archive(str(target), "zip", root_dir=DIST, base_dir="MixMate"))
    target = RELEASE / f"MixMate-{__version__}-Linux-{platform.machine()}.tar.gz"
    with tarfile.open(target, "w:gz") as archive:
        archive.add(DIST / "MixMate", arcname="MixMate")
    return target


def main() -> None:
    build()
    self_test()
    target = package()
    size = target.stat().st_size / 1024 / 1024
    print(f"\nBuilt {target.relative_to(ROOT)} ({size:.0f} MB)")


if __name__ == "__main__":
    main()
