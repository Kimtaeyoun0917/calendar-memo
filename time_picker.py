"""빠른 시간 선택 위젯.

시간 입력칸 옆 버튼을 누르면 "시"와 "분"을 버튼 그리드로
빠르게 고를 수 있는 팝업이 뜬다.
"""

from __future__ import annotations

from datetime import time as dtime

from PyQt6.QtCore import QTime, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)


class _TimePopup(QWidget):
    """시/분 버튼 그리드 팝업."""

    picked = pyqtSignal(QTime)

    def __init__(self, current: QTime, parent=None):
        super().__init__(parent, Qt.WindowType.Popup)
        self._hour = current.hour()
        self._minute = current.minute()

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
        self.preview.setText(f"{self._hour:02d}:{self._minute:02d}")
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
    """QTimeEdit + 빠른 선택 팝업 버튼 묶음."""

    timeChanged = pyqtSignal(QTime)  # noqa: N815 (Qt 스타일)

    def __init__(self, value: dtime | QTime | None = None, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self.edit = QTimeEdit()
        self.edit.setDisplayFormat("HH:mm")
        layout.addWidget(self.edit)

        self.pick_button = QPushButton("🕐")
        self.pick_button.setToolTip("시·분을 버튼으로 빠르게 선택")
        self.pick_button.setFixedWidth(36)
        self.pick_button.clicked.connect(self._open_popup)
        layout.addWidget(self.pick_button)

        if value is not None:
            self.set_time(value)
        self.edit.timeChanged.connect(self.timeChanged.emit)
        self._popup = None

    def time(self) -> QTime:
        return self.edit.time()

    def time_value(self) -> dtime:
        t = self.edit.time()
        return dtime(t.hour(), t.minute())

    def set_time(self, value: dtime | QTime) -> None:
        if isinstance(value, dtime):
            value = QTime(value.hour, value.minute)
        self.edit.setTime(value)

    # QTimeEdit 호환 별칭
    def setTime(self, value: QTime) -> None:  # noqa: N802
        self.edit.setTime(value)

    def setEnabled(self, enabled: bool) -> None:  # noqa: N802
        super().setEnabled(enabled)
        self.edit.setEnabled(enabled)
        self.pick_button.setEnabled(enabled)

    def _open_popup(self) -> None:
        self._popup = _TimePopup(self.edit.time(), parent=self)
        self._popup.picked.connect(self.edit.setTime)
        pos = self.mapToGlobal(self.rect().bottomLeft())
        self._popup.move(pos)
        self._popup.show()
