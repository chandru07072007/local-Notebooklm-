"""Build script for Local Notebook Windows .exe bundle and Inno Setup installer."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC_PATH = ROOT / "packaging" / "local_notebook.spec"
ISS_PATH = ROOT / "packaging" / "installer.iss"


def find_iscc() -> str | None:
    """Finds Inno Setup compiler (iscc.exe) on PATH or default Windows directories."""
    found = shutil.which("iscc")
    if found:
        return found
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
        Path(os.environ.get("ProgramFiles(x86)", "")) / "Inno Setup 6" / "ISCC.exe",
        Path(os.environ.get("ProgramFiles", "")) / "Inno Setup 6" / "ISCC.exe",
    ]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return None


def main() -> int:
    print("[1/2] Building Windows .exe bundle with PyInstaller...")
    # Collect into a fresh directory. Recursively replacing synced directories
    # can fail midway through deletion on Windows.
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    target = dist / "LocalNotebook"
    with TemporaryDirectory(prefix="local-notebook-build-") as work:
        subprocess.run(
            [sys.executable, "-m", "PyInstaller", "--workpath", work,
             "--distpath", str(Path(work) / "out"), "--clean", str(SPEC_PATH)],
            cwd=str(ROOT), check=True,
        )

        staged = Path(work) / "out" / "LocalNotebook"
        for executable in ("LocalNotebook.exe", "local-notebook.exe"):
            if not (staged / executable).is_file():
                raise FileNotFoundError(staged / executable)
        backup = dist / f"LocalNotebook-previous-{uuid4().hex[:8]}"
        if target.exists():
            target.rename(backup)
            print(f"Previous bundle preserved at {backup}")
        try:
            shutil.move(str(staged), str(target))
        except OSError:
            if backup.exists() and not target.exists():
                backup.rename(target)
            raise

    exe_path = target / "LocalNotebook.exe"
    if not exe_path.exists():
        print(f"ERROR: Expected executable not found at {exe_path}")
        return 1
    print(f"[OK] Built executable: {exe_path}")

    iscc = find_iscc()
    if not iscc:
        print("[INFO] Inno Setup (ISCC.exe) not found; skipping Setup.exe creation.")
        print("       Install Inno Setup 6 (winget install JRSoftware.InnoSetup) and re-run to build LocalNotebookSetup-0.3.1.exe.")
        return 0

    print("[2/2] Building Windows installer with Inno Setup...")
    subprocess.run([iscc, str(ISS_PATH)], cwd=str(ROOT), check=True)
    setup_exe = ROOT / "dist" / "LocalNotebookSetup-0.3.1.exe"
    print(f"[OK] Built installer: {setup_exe}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
