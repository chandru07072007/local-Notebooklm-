# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Local Notebook Desktop & CLI Windows executables."""
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parent

hiddenimports = (
    collect_submodules("llama_index.core")
    + collect_submodules("tiktoken_ext")
    + collect_submodules("pygments.lexers")
    + collect_submodules("sklearn.utils")
    + collect_submodules("reportlab")
    + collect_submodules("pptx")
    + [
        "markdown_it",
        "mdit_py_plugins",
        "edge_tts",
        "pypdf",
        "pydantic",
        "typer",
        "rich",
        "lxml",
        "xlsxwriter",
    ]
)

datas = [
    (str(ROOT / "samples"), "samples"),
    (str(ROOT / "assets"), "assets"),
    (str(ROOT / "docker-compose.yml"), "."),
]
datas += collect_data_files("llama_index.core")
datas += collect_data_files("tiktoken")

ICON_PATH = str(ROOT / "assets" / "icon.ico")

desktop_a = Analysis(
    [str(ROOT / "local_notebook" / "desktop.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "playwright"],
    noarchive=False,
)

cli_a = Analysis(
    [str(ROOT / "local_notebook" / "cli.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "playwright"],
    noarchive=False,
)

MERGE(
    (desktop_a, "LocalNotebook", "LocalNotebook"),
    (cli_a, "local-notebook", "local-notebook"),
)

desktop_pyz = PYZ(desktop_a.pure)
desktop_exe = EXE(
    desktop_pyz,
    desktop_a.scripts,
    [],
    exclude_binaries=True,
    name="LocalNotebook",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    icon=ICON_PATH,
    disable_windowed_traceback=False,
)

cli_pyz = PYZ(cli_a.pure)
cli_exe = EXE(
    cli_pyz,
    cli_a.scripts,
    [],
    exclude_binaries=True,
    name="local-notebook",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    icon=ICON_PATH,
)

coll = COLLECT(
    desktop_exe,
    desktop_a.binaries,
    desktop_a.datas,
    cli_exe,
    cli_a.binaries,
    cli_a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="LocalNotebook",
)
