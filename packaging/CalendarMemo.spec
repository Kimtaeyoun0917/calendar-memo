# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for CalendarMemo (optimised v1.1.0+).

Build modes (set CM_ONEFILE=1 for the portable single-file EXE):
  onedir (installer payload, fast start - no _MEI extraction on every launch):
      pyinstaller --noconfirm --clean --distpath dist packaging/CalendarMemo.spec
  onefile (portable EXE):
      CM_ONEFILE=1 pyinstaller --noconfirm --clean --distpath dist_portable packaging/CalendarMemo.spec

The app imports only QtCore/QtGui/QtWidgets/QtNetwork. Unused PyQt6 modules,
Qt DLLs/plugins/translations and stdlib modules are excluded/pruned to shrink
both artifacts and cut memory and start-up time. UPX stays off.
"""

import os
import sys

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
ICON = os.path.join(ROOT, "installer", "calendar_memo.ico")
ONEFILE = os.environ.get("CM_ONEFILE") == "1"

# --- unused PyQt6 modules (app imports only QtCore/QtGui/QtWidgets/QtNetwork) ---
QT_EXCLUDES = [
    "PyQt6.QtBluetooth",
    "PyQt6.QtDBus",
    "PyQt6.QtDesigner",
    "PyQt6.QtHelp",
    "PyQt6.QtMultimedia",
    "PyQt6.QtMultimediaWidgets",
    "PyQt6.QtNfc",
    "PyQt6.QtOpenGL",
    "PyQt6.QtOpenGLWidgets",
    "PyQt6.QtPdf",
    "PyQt6.QtPdfWidgets",
    "PyQt6.QtPositioning",
    "PyQt6.QtPrintSupport",
    "PyQt6.QtQml",
    "PyQt6.QtQuick",
    "PyQt6.QtQuick3D",
    "PyQt6.QtQuickControls2",
    "PyQt6.QtQuickWidgets",
    "PyQt6.QtRemoteObjects",
    "PyQt6.QtSensors",
    "PyQt6.QtSerialPort",
    "PyQt6.QtSpatialAudio",
    "PyQt6.QtSql",
    "PyQt6.QtStateMachine",
    "PyQt6.QtSvg",
    "PyQt6.QtSvgWidgets",
    "PyQt6.QtTest",
    "PyQt6.QtTextToSpeech",
    "PyQt6.QtWebChannel",
    "PyQt6.QtWebEngine",
    "PyQt6.QtWebEngineCore",
    "PyQt6.QtWebEngineWidgets",
    "PyQt6.QtWebSockets",
    "PyQt6.QtXml",
]

# --- unused Python standard library modules ---
STDLIB_EXCLUDES = [
    "tkinter", "_tkinter", "turtle", "turtledemo", "unittest", "pydoc",
    "pydoc_data", "idlelib", "lib2to3", "doctest", "ensurepip", "venv",
    "test", "curses", "pipes", "multiprocessing", "concurrent",
]

# --- Qt plugins kept: windows platform + offscreen/minimal (self-test/headless),
#     common image formats, windows style and network info (small) ---
KEEP_QT_PLUGINS = {
    "qwindows.dll", "qoffscreen.dll", "qminimal.dll",
    "qico.dll", "qjpeg.dll", "qgif.dll", "qwebp.dll",
    # Linux equivalents (only for local smoke builds; absent on Windows)
    "libqoffscreen.so", "libqminimal.so",
    "libqico.so", "libqjpeg.so", "libqgif.so", "libqwebp.so",
}

# --- Qt runtime DLLs never loaded by this app ---
DROP_BIN_BASENAMES = {
    "opengl32sw.dll", "d3dcompiler_47.dll", "libegl.dll", "libglesv2.dll",
    "vk_swiftshader.dll", "vk_swiftshader_icd.json", "dxcompiler.dll",
    "dxil.dll", "qmltooling", "avcodec-61.dll", "avformat-61.dll",
    "avutil-59.dll", "swresample-5.dll", "swscale-8.dll",
}

# Qt module DLLs kept (base names, lower-case, strip nothing)
KEEP_QT_MODULES = ("qt6core", "qt6gui", "qt6widgets", "qt6network", "qt6dbus")


def _norm(name: str) -> str:
    return name.replace("\\", "/").lower()


def should_drop(name: str) -> bool:
    n = _norm(name)
    base = n.rsplit("/", 1)[-1]

    # Qt translations are unused (the app has its own Korean texts).
    if "/qt6/translations/" in n or n.startswith("qt6/translations/"):
        return True
    # QML files (not used at all).
    if "/qt6/qml/" in n or n.startswith("qt6/qml/"):
        return True

    # Qt plugins: only a small allow-list is kept.
    if "/plugins/" in n:
        after = n.split("/plugins/", 1)[1]
        parts = after.split("/")
        if len(parts) >= 2:
            kind = parts[0]
            if kind in ("platforms", "imageformats"):
                return base not in KEEP_QT_PLUGINS
            if kind == "styles":
                return False  # qmodernwindowsstyle.dll etc. (tiny)
            if kind == "networkinformation":
                return False  # tiny, used by QtNetwork on Windows
            return True
        return True

    if base in DROP_BIN_BASENAMES:
        return True

    # Unused Qt6 module binaries (keep only the few modules the app uses).
    if base.startswith("qt6") and base.endswith(".dll"):
        return not base.startswith(KEEP_QT_MODULES)
    if base.startswith("libqt6") and ".so" in base:
        return not base.startswith(tuple("lib" + m for m in KEEP_QT_MODULES))

    # PyQt6 binding extensions: keep only the modules the app imports.
    if base.endswith((".pyd", ".so")) and base.startswith("qt") \
            and ("pyqt6" in n):
        return not base.startswith((
            "qtcore", "qtgui", "qtwidgets", "qtnetwork"))
    return False


a = Analysis(
    [os.path.join(ROOT, "main.py")],
    pathex=[ROOT],
    binaries=[],
    datas=[],
    hiddenimports=["PyQt6.QtNetwork"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=QT_EXCLUDES + STDLIB_EXCLUDES,
    noarchive=False,
    optimize=0,
)

_before_bins = len(a.binaries)
a.binaries = [b for b in a.binaries if not should_drop(b[0])]
_before_datas = len(a.datas)
a.datas = [d for d in a.datas if not should_drop(d[0])]
print(
    f"[calendar-memo] spec pruning: binaries {_before_bins}->{len(a.binaries)}, "
    f"datas {_before_datas}->{len(a.datas)}, onefile={ONEFILE}"
)

pyz = PYZ(a.pure)

if ONEFILE:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name="CalendarMemo",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        upx_exclude=[],
        runtime_tmpdir=None,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon=ICON if sys.platform.startswith("win") else None,
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="CalendarMemo",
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
        icon=ICON if sys.platform.startswith("win") else None,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        upx_exclude=[],
        name="CalendarMemo",
    )
