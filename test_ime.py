"""한글 IME 기본 전환 코드 경로 테스트.

실제 IME 모드 전환은 윈도우에서만 동작하므로, 여기서는
- 윈도우가 아닐 때 조용히 무시되는지
- 포커스 이벤트에서 설정에 따라 setter가 호출되는지
를 목(mock)으로 확인한다.
"""

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_TMP = Path(tempfile.mkdtemp(prefix="calendar-memo-ime-"))
os.environ["XDG_CONFIG_HOME"] = str(_TMP / "config")

try:
    from PyQt6.QtCore import QEvent, QSettings
    from PyQt6.QtGui import QFocusEvent
    from PyQt6.QtWidgets import QApplication, QLabel, QLineEdit
except ImportError:
    print("PyQt6가 없어 IME 테스트를 건너뜁니다.")
    raise SystemExit(0)

PASS = 0


def check(name, condition):
    global PASS
    assert condition, f"실패: {name}"
    PASS += 1
    print(f"  ok - {name}")


def main():
    app = QApplication(sys.argv)
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat,
                      QSettings.Scope.UserScope, str(_TMP / "config"))
    app.setApplicationName("CalendarMemoImeTest")
    app.setOrganizationName("CalendarMemoImeTest")

    import ime

    check("IME_CMODE_NATIVE 상수", ime.IME_CMODE_NATIVE == 0x0001)
    if sys.platform != "win32":
        check("윈도우 아님: 지원 안 함으로 표시",
              ime.is_supported() is False)
        check("윈도우 아님: 호출해도 조용히 False",
              ime.set_korean_ime(12345) is False)
        check("핸들 없음: False", ime.set_korean_ime(0) is False)

    settings = QSettings("CalendarMemoImeTest", "CalendarMemoImeTest")
    calls = []
    helper = ime.KoreanImeHelper(
        settings, setter=lambda hwnd: calls.append(hwnd) or True)

    check("기본값 켜짐", helper.enabled() is True)

    edit = QLineEdit()
    edit.show()
    focus_in = QFocusEvent(QEvent.Type.FocusIn)
    helper.eventFilter(edit, focus_in)
    app.processEvents()
    check("입력칸 포커스 시 setter 호출", len(calls) >= 1)

    label = QLabel("텍스트 아님")
    before = len(calls)
    helper.eventFilter(label, focus_in)
    app.processEvents()
    check("입력칸이 아니면 호출 안 함", len(calls) == before)

    settings.setValue(ime.SETTINGS_KEY, False)
    check("설정 끄면 비활성", helper.enabled() is False)
    before = len(calls)
    helper.eventFilter(edit, focus_in)
    app.processEvents()
    check("설정 꺼짐: 포커스에도 호출 안 함", len(calls) == before)

    settings.setValue(ime.SETTINGS_KEY, True)
    helper.apply_to(edit)
    check("다시 켜면 적용됨", len(calls) == before + 1)

    print(f"\n전부 통과 ({PASS}개 검사)")


if __name__ == "__main__":
    main()
