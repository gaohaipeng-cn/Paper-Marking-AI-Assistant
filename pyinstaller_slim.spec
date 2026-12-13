# -*- mode: python ; coding: utf-8 -*-
# Slim packaging config used by build.bat.
# Excludes unused torch/scipy/onnxruntime and optional PyMuPDF/Qt/OpenCV parts.
from pathlib import Path

APPNAME = Path(SPECPATH).name
ICON = str(Path(SPECPATH) / "app_icon.ico")


def _norm(path):
    return str(path).replace("\\", "/").lower()


def _drop_data(name):
    low = _norm(name)
    return low.startswith("pymupdf/layout/") or low.startswith("pymupdf/mupdf-devel/")


def _drop_binary(name):
    low = _norm(name)
    base = low.rsplit("/", 1)[-1]
    if low.startswith("pymupdf/layout/") or low.startswith("pymupdf/mupdf-devel/"):
        return True
    if base.startswith("opencv_videoio_ffmpeg"):
        return True
    if base.startswith(("qt6quick", "qt6qml", "qt6pdf", "qt6virtualkeyboard",
                        "qt6opengl", "opengl32sw")):
        return True
    return False


a = Analysis(
    ["run.py"],
    pathex=[],
    binaries=[],
    datas=[(ICON, ".")],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "torch",
        "torchvision",
        "onnxruntime",
        "scipy",
        "sklearn",
        "sympy",
        "tensorflow",
        "jax",
        "paddle",
        "transformers",
        "cryptography",
        "IPython",
        "jupyter",
        "notebook",
        "tkinter",
        "doctest",
        "pydoc",
        "pytest",
        "pygame",
        "pyglet",
        "pymupdf.layout",
        "pymupdf.mupdf-devel",
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.QtPdf",
        "PySide6.QtOpenGL",
        "PySide6.QtVirtualKeyboard",
    ],
    noarchive=False,
    optimize=1,
)

a.datas = [x for x in a.datas if not _drop_data(x[0])]
a.binaries = [x for x in a.binaries if not _drop_binary(x[0])]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APPNAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[ICON],
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=APPNAME,
)
