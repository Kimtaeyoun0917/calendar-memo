"""빠른 시간 선택 + 직접 입력 위젯.

시간을 키보드로 직접 타이핑할 수 있고(예: 09:30, 1430, 14:30, 오후 2시 30분),
옆의 🕐 버튼을 누르면 "시"와 "분"을 버튼 그리드로 빠르게 고를 수 있는
팝업이 뜬다.
"""

from __future__ import annotations

import re
from datetime import time as dtime
from typing import Optional

from PyQt6.QtCore import QEvent, QTime, QTimer, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

def format_time_text(hour: int, minute: int,
                     hour_format: int = 24) -> str:
    """시간을 표시 문자열로. 12시간제는 오전/오후를 붙인다."""
    if hour_format == 12:
        meridiem = "오전" if hour < 12 else "오후"
        hour12 = hour % 12 or 12
        return f"{meridiem} {hour12}:{minute:02d}"
    return f"{hour:02d}:{minute:02d}"


_COLON_RE = re.compile(r"^(\d{1,2})\s*:\s*(\d{1,2})$")
_KOREAN_RE = re.compile(r"^(\d{1,2})\s*시\s*(?:(\d{1,2})\s*분?)?$")
_GAP_RE = re.compile(r"^(\d{1,2})\s+(\d{1,2})$")
_DIGITS_RE = re.compile(r"^\d{1,4}$")

_MERIDIEM_LABELS = (
    ("오전", "am"), ("오후", "pm"),
    ("a.m.", "am"), ("p.m.", "pm"),
    ("am", "am"), ("pm", "pm"),
)


def parse_time_text(text: str, hour_format: int = 24,
                    current_hour: Optional[int] = None
                    ) -> Optional[dtime]:
    """사람이 타이핑한 시간 문자열을 time으로 바꾼다. 못 읽으면 None.

    받아들이는 예: 09:30 / 9:30 / 1430 / 930 / 14 / 9 / 14시 30분 /
    오후 2시 / PM 2:30 / 2:30pm
    """
    if text is None:
        return None
    s = str(text).strip()
    if not s:
        return None
    s = s.replace("：", ":").replace("．", ":").replace("。", ":")

    meridiem: Optional[str] = None
    low = s.lower()
    for label, kind in _MERIDIEM_LABELS:
        if low.startswith(label):
            meridiem = kind
            s = s[len(label):].strip()
            break
        if low.endswith(label):
            meridiem = kind
            s = s[:-len(label)].strip()
            break
    if not s:
        return None

    hour: Optional[int] = None
    minute: Optional[int] = None
    m = _COLON_RE.match(s)
    if m:
        hour, minute = int(m.group(1)), int(m.group(2))
    else:
        m = _KOREAN_RE.match(s)
        if m:
            hour = int(m.group(1))
            minute = int(m.group(2)) if m.group(2) is not None else 0
        else:
            m = _GAP_RE.match(s)
            if m:
                hour, minute = int(m.group(1)), int(m.group(2))
            elif _DIGITS_RE.match(s):
                if len(s) <= 2:
                    hour, minute = int(s), 0
                else:
                    # 930 -> 9:30, 1430 -> 14:30
                    hour, minute = int(s[:-2]), int(s[-2:])
    if hour is None or minute is None:
        return None

    if meridiem is None and hour_format == 12 and 1 <= hour <= 12:
        # 12시간제에서 오전/오후 없이 적으면 현재 칸의 오전/오후 유지
        meridiem = "pm" if (current_hour or 0) >= 12 else "am"
    if meridiem == "pm":
        if not 1 <= hour <= 12:
            return None
        if hour < 12:
            hour += 12
    elif meridiem == "am":
        if not 1 <= hour <= 12:
            return None
        if hour == 12:
            hour = 0

    if not (0 <= hour < 24 and 0 <= minute < 60):
        return None
    try:
        return dtime(hour, minute)
    except ValueError:
        return None


class _TimePopup(QWidget):
    """시/분 버튼 그리드 팝업."""

    picked = pyqtSignal(QTime)

    def __init__(self, current: QTime, parent=None,
                 hour_format: int = 24):
        super().__init__(parent, Qt.WindowType.Popup)
        self._hour = current.hour()
        self._minute = current.minute()
        self._hour_format = 12 if hour_format == 12 else 24

        app = QApplication.instance()
        font_pt = app.font().pointSize() if app is not None else 10
        from theme import scaled
        self._font_pt = font_pt
        layout = QVBoxLayout(self)
        m = scaled(10, font_pt)
        layout.setContentsMargins(m, m, m, m)
        layout.setSpacing(scaled(6, font_pt))

        self.preview = QLabel("")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setStyleSheet(
            f"font-size:{font_pt + 6}pt; font-weight:bold;")
        layout.addWidget(self.preview)

        layout.addWidget(QLabel("<b>시</b>"))
        hour_grid = QGridLayout()
        hour_grid.setSpacing(3)
        self._hour_buttons = []
        for hour in range(24):
            btn = QPushButton(str(hour))
            btn.setFixedSize(scaled(38, font_pt), scaled(28, font_pt))
            btn.setCheckable(True)
            btn.clicked.connect(
                lambda _checked=False, h=hour: self._set_hour(h))
            hour_grid.addWidget(btn, hour // 6, hour % 6)
            self._hour_buttons.append(btn)
        layout.addLayout(hour_grid)

        layout.addWidget(QLabel("<b>분</b>"))
        minute_grid = QGridLayout()
        minute_grid.setSpacing(3)
        self._minute_buttons = []
        for i, minute in enumerate(range(0, 60, 5)):
            btn = QPushButton(f"{minute:02d}")
            btn.setFixedSize(scaled(38, font_pt), scaled(28, font_pt))
            btn.setCheckable(True)
            btn.clicked.connect(
                lambda _checked=False, m=minute: self._set_minute(m))
            minute_grid.addWidget(btn, i // 6, i % 6)
            self._minute_buttons.append(btn)
        layout.addLayout(minute_grid)

        # 1분 단위 미세 조정
        fine = QHBoxLayout()
        for delta in (-1, 1):
            btn = QPushButton(f"{delta:+d}분")
            btn.clicked.connect(
                lambda _checked=False, d=delta: self._nudge(d))
            fine.addWidget(btn)
        now_btn = QPushButton("지금")
        now_btn.clicked.connect(self._set_now)
        fine.addWidget(now_btn)
        layout.addLayout(fine)

        buttons = QHBoxLayout()
        cancel_btn = QPushButton("취소")
        cancel_btn.clicked.connect(self.close)
        ok_btn = QPushButton("확인")
        ok_btn.setDefault(True)
        ok_btn.setStyleSheet(
            "background:#2563eb; color:white; font-weight:bold;"
            " border-radius:6px; padding:6px 18px;")
        ok_btn.clicked.connect(self._confirm)
        buttons.addWidget(cancel_btn)
        buttons.addWidget(ok_btn)
        layout.addLayout(buttons)

        self._sync()

    def _set_hour(self, hour: int) -> None:
        self._hour = hour
        self._sync()

    def _set_minute(self, minute: int) -> None:
        self._minute = minute
        self._sync()

    def _nudge(self, delta: int) -> None:
        total = (self._hour * 60 + self._minute + delta) % (24 * 60)
        self._hour, self._minute = divmod(total, 60)
        self._sync()

    def _set_now(self) -> None:
        now = QTime.currentTime()
        self._hour, self._minute = now.hour(), now.minute()
        self._sync()

    def _sync(self) -> None:
        self.preview.setText(format_time_text(
            self._hour, self._minute, self._hour_format))
        for hour, btn in enumerate(self._hour_buttons):
            btn.setChecked(hour == self._hour)
            btn.setStyleSheet(
                "background:#2563eb; color:white; font-weight:bold;"
                if hour == self._hour else "")
        for i, btn in enumerate(self._minute_buttons):
            minute = i * 5
            btn.setChecked(minute == self._minute)
            btn.setStyleSheet(
                "background:#2563eb; color:white; font-weight:bold;"
                if minute == self._minute else "")

    def _confirm(self) -> None:
        self.picked.emit(QTime(self._hour, self._minute))
        self.close()


class TimePicker(QWidget):
    """직접 입력할 수 있는 시간 칸 + 빠른 선택 팝업 버튼 묶음."""

    timeChanged = pyqtSignal(QTime)  # noqa: N815 (Qt 스타일)

    def __init__(self, value: dtime | QTime | None = None, parent=None,
                 hour_format: int = 24):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self._hour = 0
        self._minute = 0
        self._setting = False
        self._hour_format = 12 if hour_format == 12 else 24

        self.edit = QLineEdit()
        self.edit.setPlaceholderText("HH:MM")
        self.edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.edit.setMaximumWidth(
            112 if self._hour_format == 12 else 88)
        self.edit.setToolTip(
            "시간을 직접 입력하세요 (예: 09:30, 1430, 오후 2:30).\n"
            "클릭하면 전체가 선택되어 바로 덮어쓸 수 있습니다.\n"
            "🕐 버튼으로 시·분을 고를 수도 있습니다.")
        # 클릭하면 전체가 선택되어 바로 덮어쓸 수 있게 한다.
        self.edit.installEventFilter(self)
        layout.addWidget(self.edit)

        self.pick_button = QPushButton("🕐")
        self.pick_button.setToolTip("시·분을 버튼으로 빠르게 선택")
        self.pick_button.setFixedWidth(36)
        self.pick_button.clicked.connect(self._open_popup)
        layout.addWidget(self.pick_button)

        if value is not None:
            self._apply_value(value, emit=False)
        else:
            self._apply_value(dtime(0, 0), emit=False)
        self.edit.textChanged.connect(self._on_text_changed)
        self.edit.editingFinished.connect(self._on_editing_finished)
        self._popup = None

    @property
    def hour_format(self) -> int:
        return self._hour_format

    def set_hour_format(self, hour_format: int) -> None:
        """24시간제/12시간제 표시를 바꾼다. 시간 값은 그대로다."""
        self._hour_format = 12 if hour_format == 12 else 24
        self.edit.setMaximumWidth(
            112 if self._hour_format == 12 else 88)
        self._apply_value(dtime(self._hour, self._minute), emit=False)

    def eventFilter(self, watched, event):  # noqa: N802 (Qt 이름)
        if watched is self.edit and event.type() in (
                QEvent.Type.MouseButtonPress, QEvent.Type.FocusIn):
            # 클릭 위치에 커서가 놓인 뒤 전체를 선택한다(Ctrl+A처럼).
            QTimer.singleShot(0, self.edit.selectAll)
        return super().eventFilter(watched, event)

    def time(self) -> QTime:
        return QTime(self._hour, self._minute)

    def time_value(self) -> dtime:
        return dtime(self._hour, self._minute)

    def set_time(self, value: dtime | QTime) -> None:
        self._apply_value(value, emit=True)

    def _apply_value(self, value: dtime | QTime, emit: bool = True,
                     update_text: bool = True) -> None:
        if isinstance(value, QTime):
            hour, minute = value.hour(), value.minute()
        else:
            hour, minute = value.hour, value.minute
        if not (0 <= hour < 24 and 0 <= minute < 60):
            return
        changed = (hour, minute) != (self._hour, self._minute)
        self._hour, self._minute = hour, minute
        if update_text:
            text = format_time_text(hour, minute, self._hour_format)
            if self.edit.text() != text:
                self._setting = True
                self.edit.setText(text)
                self._setting = False
        if changed and emit:
            self.timeChanged.emit(QTime(hour, minute))

    def _on_text_changed(self, text: str) -> None:
        if self._setting:
            return
        parsed = parse_time_text(text, self._hour_format, self._hour)
        if parsed is None:
            return
        # 입력 중에는 사용자가 쓴 글자(예: "1430")를 그대로 두고
        # 시간 값만 바꾼다. 칸을 벗어나면 표시 형식으로 정리된다.
        self._apply_value(parsed, emit=True, update_text=False)

    def _on_editing_finished(self) -> None:
        parsed = parse_time_text(
            self.edit.text(), self._hour_format, self._hour)
        if parsed is None:
            # 잘못 적었으면 마지막으로 유효했던 시간으로 되돌린다.
            self._apply_value(dtime(self._hour, self._minute), emit=False)
            return
        self._apply_value(parsed, emit=True)

    # QTimeEdit 호환 별칭
    def setTime(self, value: QTime) -> None:  # noqa: N802
        self.set_time(value)

    def setEnabled(self, enabled: bool) -> None:  # noqa: N802
        super().setEnabled(enabled)
        self.edit.setEnabled(enabled)
        self.pick_button.setEnabled(enabled)

    def _open_popup(self) -> None:
        self._popup = _TimePopup(self.time(), parent=self,
                                 hour_format=self._hour_format)
        self._popup.picked.connect(self.set_time)
        pos = self.mapToGlobal(self.rect().bottomLeft())
        self._popup.move(pos)
        self._popup.show()
