"""Build script for Local Notebook Windows .exe bundle and Inno Setup installer."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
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
    pyinstaller_cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        str(SPEC_PATH),
    ]
    subprocess.run(pyinstaller_cmd, cwd=str(ROOT), check=True)

    exe_path = ROOT / "dist" / "LocalNotebook" / "LocalNotebook.exe"
    if not exe_path.exists():
        print(f"ERROR: Expected executable not found at {exe_path}")
        return 1
    print(f"[OK] Built executable: {exe_path}")

    iscc = find_iscc()
    if not iscc:
        print("[INFO] Inno Setup (ISCC.exe) not found; skipping Setup.exe creation.")
        print("       Install Inno Setup 6 (winget install JRSoftware.InnoSetup) and re-run to build LocalNotebookSetup-0.1.0.exe.")
        return 0

    print("[2/2] Building Windows installer with Inno Setup...")
    subprocess.run([iscc, str(ISS_PATH)], cwd=str(ROOT), check=True)
    setup_exe = ROOT / "dist" / "LocalNotebookSetup-0.1.0.exe"
    print(f"[OK] Built installer: {setup_exe}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
