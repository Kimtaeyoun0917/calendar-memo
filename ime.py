"""윈도우 IME를 한글 입력 모드로 기본 전환한다.

일정 제목·메모·자연어 입력창처럼 글자를 적는 칸에 포커스가 가면
imm32의 ImmSetConversionStatus로 IME_CMODE_NATIVE(한글 모드)를
설정해, 영문 모드인 채로 타이핑을 시작하는 일을 줄인다.

윈도우 전용 기능이라 다른 OS에서는 조용히 무시된다.
설정에서 끌 수 있다 (opt_korean_ime, 기본 켜짐).
"""

from __future__ import annotations

import sys

from PyQt6.QtCore import QEvent, QObject, QTimer
from PyQt6.QtWidgets import QLineEdit, QPlainTextEdit, QTextEdit

from crashlog import log_exception, run_guarded

# imm32 변환 모드 상수
IME_CMODE_NATIVE = 0x0001      # 한글(자국어) 입력 모드
IME_CMODE_FULLSHAPE = 0x0008   # 전각 문자 모드

SETTINGS_KEY = "opt_korean_ime"

_TEXT_WIDGETS = (QLineEdit, QTextEdit, QPlainTextEdit)


def is_supported() -> bool:
    """이 OS에서 IME 모드 전환을 할 수 있는지."""
    return sys.platform == "win32"


def set_korean_ime(hwnd: int) -> bool:
    """주어진 윈도우 핸들의 IME를 한글 모드로 바꾼다.

    윈도우가 아니거나 실패하면 False를 돌려주고 조용히 넘어간다.
    """
    if not is_supported() or not hwnd:
        return False
    try:
        import ctypes

        imm32 = ctypes.windll.imm32
        # HIMC는 포인터다. 기본 int 반환으로 두면 64비트에서 잘릴 수 있다.
        imm32.ImmGetContext.argtypes = [ctypes.c_void_p]
        imm32.ImmGetContext.restype = ctypes.c_void_p
        imm32.ImmSetOpenStatus.argtypes = [ctypes.c_void_p, ctypes.c_bool]
        imm32.ImmSetOpenStatus.restype = ctypes.c_bool
        imm32.ImmSetConversionStatus.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint]
        imm32.ImmSetConversionStatus.restype = ctypes.c_bool
        imm32.ImmReleaseContext.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p]
        imm32.ImmReleaseContext.restype = ctypes.c_bool
        handle = ctypes.c_void_p(int(hwnd))
        context = imm32.ImmGetContext(handle)
        if not context:
            return False
        try:
            imm32.ImmSetOpenStatus(context, True)
            ok = imm32.ImmSetConversionStatus(
                context, IME_CMODE_NATIVE, 0)
            return bool(ok)
        finally:
            imm32.ImmReleaseContext(handle, context)
    except Exception:
        log_exception("한글 IME 전환")
        return False


class KoreanImeHelper(QObject):
    """텍스트 입력칸에 포커스가 갈 때 한글 모드로 전환하는 필터.

    QApplication에 이벤트 필터로 설치하면 일정 추가/수정 창의
    제목·메모, 자연어 입력창, 검색창 등 모든 입력칸에 적용된다.
    """

    def __init__(self, settings, parent=None, setter=set_korean_ime):
        super().__init__(parent)
        self.settings = settings
        self._setter = setter

    def enabled(self) -> bool:
        try:
            return bool(self.settings.value(
                SETTINGS_KEY, True, type=bool))
        except Exception:
            log_exception("한글 IME 설정 읽기")
            return False

    def apply_to(self, widget) -> None:
        """위젯에 한글 모드를 적용한다 (설정 꺼짐이면 아무것도 안 함)."""
        if not self.enabled():
            return
        # 위젯이 이미 삭제됐으면 winId()에서 RuntimeError가 날 수 있다.
        run_guarded("한글 IME 적용",
                    lambda: self._setter(int(widget.winId())))

    def eventFilter(self, obj, event):  # noqa: N802 (Qt 이름)
        try:
            if (event.type() == QEvent.Type.FocusIn
                    and isinstance(obj, _TEXT_WIDGETS)):
                self.apply_to(obj)
                # 포커스가 완전히 자리 잡은 뒤 한 번 더 적용한다.
                # (창이 막 열린 직후에는 IME 컨텍스트가 없을 수 있다)
                QTimer.singleShot(50, lambda: self.apply_to(obj))
        except Exception:
            log_exception("한글 IME 포커스 처리")
        return False
