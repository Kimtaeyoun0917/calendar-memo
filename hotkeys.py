"""윈도우 전역 단축키와 창 최상단 끌어올리기 (ctypes, 추가 의존성 없음).

RegisterHotKey 로 등록하면 앱이 트레이에 숨어 있어도, 다른 앱을 쓰는
중이어도 단축키가 동작한다. Windows가 아닌 환경에서는 조용히 비활성화된다.
"""

from __future__ import annotations

import ctypes
import os
from typing import Callable, Optional

from PyQt6.QtCore import QAbstractNativeEventFilter

from crashlog import log_exception, run_guarded

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

HWND_TOPMOST = -1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_SHOWWINDOW = 0x0040
FLASHW_ALL = 0x00000003
FLASHW_TIMERNOFG = 0x0000000C

_SPECIAL_VK = {
    "SPACE": 0x20, "TAB": 0x09, "ESC": 0x1B, "ESCAPE": 0x1B,
    "ENTER": 0x0D, "RETURN": 0x0D, "HOME": 0x24, "END": 0x23,
    "PGUP": 0x21, "PAGEUP": 0x21, "PGDOWN": 0x22, "PAGEDOWN": 0x22,
    "INSERT": 0x2D, "DEL": 0x2E, "DELETE": 0x2E,
    "LEFT": 0x25, "UP": 0x26, "RIGHT": 0x27, "DOWN": 0x28,
    "`": 0xC0, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD,
    "\\": 0xDC, ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF,
}


def parse_hotkey(sequence: str) -> Optional[tuple[int, int]]:
    """'Ctrl+Alt+C' 같은 문자열을 (수정자, 가상 키 코드)로 바꾼다."""
    if not sequence:
        return None
    parts = [p.strip() for p in sequence.split("+") if p.strip()]
    if not parts:
        return None
    mods = 0
    key = None
    for part in parts:
        upper = part.upper()
        if upper in ("CTRL", "CONTROL"):
            mods |= MOD_CONTROL
        elif upper == "ALT":
            mods |= MOD_ALT
        elif upper == "SHIFT":
            mods |= MOD_SHIFT
        elif upper in ("WIN", "META", "SUPER"):
            mods |= MOD_WIN
        else:
            key = upper
    if key is None:
        return None
    if len(key) == 1 and key.isalnum():
        vk = ord(key)
    elif key in _SPECIAL_VK:
        vk = _SPECIAL_VK[key]
    elif key.startswith("F") and key[1:].isdigit():
        num = int(key[1:])
        if not 1 <= num <= 24:
            return None
        vk = 0x70 + num - 1
    else:
        return None
    return mods, vk


class _MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", ctypes.c_void_p),
        ("message", ctypes.c_uint),
        ("wParam", ctypes.c_size_t),
        ("lParam", ctypes.c_ssize_t),
        ("time", ctypes.c_uint),
        ("pt_x", ctypes.c_long),
        ("pt_y", ctypes.c_long),
    ]


def _user32():
    """64비트 핸들이 잘리지 않게 ctypes 서명을 지정한 user32를 반환."""
    user32 = ctypes.windll.user32
    user32.RegisterHotKey.argtypes = [
        ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
    user32.RegisterHotKey.restype = ctypes.c_bool
    user32.UnregisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.UnregisterHotKey.restype = ctypes.c_bool
    user32.SetWindowPos.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    user32.SetWindowPos.restype = ctypes.c_bool
    user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
    user32.SetForegroundWindow.restype = ctypes.c_bool
    user32.FlashWindowEx.argtypes = [ctypes.c_void_p]
    user32.FlashWindowEx.restype = ctypes.c_bool
    return user32


class GlobalHotkeys(QAbstractNativeEventFilter):
    """전역 단축키 등록/해제와 WM_HOTKEY 수신.

    QObject를 함께 상속하면 sip 다중 상속 문제가 생길 수 있어
    QAbstractNativeEventFilter만 상속한다 (참조는 메인 창이 유지).
    """

    def __init__(self, parent=None):
        super().__init__()
        self._callbacks: dict[int, Callable[[], None]] = {}
        self._ids: dict[str, int] = {}
        self._next_id = 1
        self._installed = False

    @property
    def supported(self) -> bool:
        return os.name == "nt"

    def register(self, name: str, sequence: str,
                 callback: Callable[[], None]) -> tuple[bool, str]:
        """단축키를 등록한다. (성공 여부, 실패 사유)를 반환한다."""
        self.unregister(name)
        if not sequence:
            return True, ""
        parsed = parse_hotkey(sequence)
        if parsed is None:
            return False, f"'{sequence}' 단축키 형식을 이해할 수 없습니다."
        if not self.supported:
            return False, "전역 단축키는 Windows에서만 동작합니다."
        from PyQt6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None and not self._installed:
            app.installNativeEventFilter(self)
            self._installed = True
        hotkey_id = self._next_id
        self._next_id += 1
        mods, vk = parsed
        try:
            ok = _user32().RegisterHotKey(
                None, hotkey_id, mods | MOD_NOREPEAT, vk)
        except Exception:
            log_exception("전역 단축키 등록")
            return False, f"'{sequence}' 단축키를 등록하지 못했습니다."
        if not ok:
            return False, (f"'{sequence}' 단축키는 다른 프로그램이 "
                           "이미 사용 중이라 등록하지 못했습니다.")
        self._callbacks[hotkey_id] = callback
        self._ids[name] = hotkey_id
        return True, ""

    def unregister(self, name: str) -> None:
        hotkey_id = self._ids.pop(name, None)
        if hotkey_id is None:
            return
        self._callbacks.pop(hotkey_id, None)
        if self.supported:
            run_guarded("전역 단축키 해제",
                        lambda: _user32().UnregisterHotKey(
                            None, hotkey_id))

    def unregister_all(self) -> None:
        for name in list(self._ids):
            self.unregister(name)

    def nativeEventFilter(self, event_type, message):  # noqa: N802
        # 네이티브 이벤트 필터에서 예외가 새면 앱이 죽을 수 있어 전부 막는다.
        try:
            if self.supported and event_type == b"windows_generic_MSG":
                msg = ctypes.cast(
                    int(message), ctypes.POINTER(_MSG)).contents
                if msg.message == WM_HOTKEY:
                    callback = self._callbacks.get(int(msg.wParam))
                    if callback is not None:
                        run_guarded("전역 단축키 콜백", callback)
                        return True, 0
        except Exception:
            log_exception("전역 단축키 메시지 처리")
        return False, 0


def bring_to_front(widget, topmost: bool = False,
                   flash: bool = True, activate: bool = True) -> None:
    """창을 다른 창 위로 강제로 끌어올린다 (Windows 전용 보강 포함).

    전체화면(독점 모드) 게임/동영상 위에서는 윈도우 정책상 어떤 창도
    확실히 뜰 수 없지만, 작업표시줄 깜빡임으로 알린다.
    어떤 단계가 실패해도 예외를 밖으로 던지지 않는다.
    """
    try:
        widget.show()
        widget.raise_()
        if activate:
            widget.activateWindow()
    except Exception:
        log_exception("창 앞으로 가져오기")
        return
    if os.name != "nt":
        return
    try:
        hwnd = ctypes.c_void_p(int(widget.winId()))
        user32 = _user32()
        if topmost:
            user32.SetWindowPos(
                hwnd, ctypes.c_void_p(HWND_TOPMOST), 0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
        if activate:
            user32.SetForegroundWindow(hwnd)
        if flash:
            class FLASHWINFO(ctypes.Structure):
                _fields_ = [
                    ("cbSize", ctypes.c_uint),
                    ("hwnd", ctypes.c_void_p),
                    ("dwFlags", ctypes.c_uint),
                    ("uCount", ctypes.c_uint),
                    ("dwTimeout", ctypes.c_uint),
                ]
            info = FLASHWINFO(
                ctypes.sizeof(FLASHWINFO), hwnd,
                FLASHW_ALL | FLASHW_TIMERNOFG, 3, 0)
            user32.FlashWindowEx(ctypes.byref(info))
    except Exception:
        # 최상단 보강 실패가 앱 동작을 막으면 안 된다.
        log_exception("창 최상단 보강(Windows)")
