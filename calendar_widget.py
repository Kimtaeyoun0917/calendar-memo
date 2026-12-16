"""삼성캘린더 스타일 월간 달력 위젯."""

from __future__ import annotations

from datetime import date, timedelta

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from db import Event
from holidays import holiday_name

WEEKDAYS = ["일", "월", "화", "수", "목", "금", "토"]
SUNDAY_COLOR = "#e53935"
SATURDAY_COLOR = "#1e6fd9"
TODAY_COLOR = "#1e6fd9"
SELECTED_BG = "#e3eefc"
OTHER_MONTH_COLOR = "#b0b7c3"
MAX_LABELS = 3


class DayCell(QFrame):
    """달력의 날짜 한 칸."""

    clicked = pyqtSignal(date)
    double_clicked = pyqtSignal(date)

    def __init__(self, day: date, in_month: bool, font_pt: int = 10,
                 parent=None):
        super().__init__(parent)
        self.day = day
        self.in_month = in_month
        self.font_pt = font_pt
        self.holiday = holiday_name(day)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Expanding)
        self.setMinimumSize(86, 78)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 3, 4, 3)
        layout.setSpacing(2)

        self.number = QLabel(str(day.day))
        self.number.setAlignment(Qt.AlignmentFlag.AlignCenter)
        size = max(26, font_pt * 2 + 8)
        self.number.setFixedSize(size, size)
        layout.addWidget(self.number, alignment=Qt.AlignmentFlag.AlignLeft)

        self.holiday_label = QLabel(self.holiday or "")
        self.holiday_label.setStyleSheet(
            f"color:{SUNDAY_COLOR}; font-size:{max(9, font_pt)}px;")
        self.holiday_label.setToolTip(self.holiday or "")
        if self.holiday and in_month:
            layout.addWidget(self.holiday_label)
        else:
            self.holiday_label.hide()

        self.event_labels: list[QLabel] = []
        for _ in range(MAX_LABELS + 1):  # 일정 3개 + "+n"
            label = QLabel("")
            label.setStyleSheet(
                "background:#dbeafe; color:#1e3a5f; border-radius:4px;"
                f" padding:1px 4px; font-size:{max(10, font_pt + 1)}px;")
            label.hide()
            layout.addWidget(label)
            self.event_labels.append(label)
        layout.addStretch(1)

        self._apply_number_style(selected=False)

    def _apply_number_style(self, selected: bool) -> None:
        today = date.today()
        weekday = (self.day.weekday() + 1) % 7  # 일=0 ... 토=6
        if not self.in_month:
            color = OTHER_MONTH_COLOR
        elif weekday == 0 or self.holiday:
            color = SUNDAY_COLOR
        elif weekday == 6:
            color = SATURDAY_COLOR
        else:
            color = "#222222"

        font = QFont()
        font.setPointSize(self.font_pt + 1)
        if self.day == today:
            # 오늘: 파란 원 + 흰 글자
            font.setBold(True)
            self.number.setStyleSheet(
                f"background:{TODAY_COLOR}; color:white;"
                f" border-radius:{self.number.width() // 2}px;"
                " font-weight:bold;")
        elif selected:
            font.setBold(True)
            self.number.setStyleSheet(
                f"color:{color}; border:2px solid {TODAY_COLOR};"
                f" border-radius:{self.number.width() // 2}px;"
                " font-weight:bold;")
        else:
            self.number.setStyleSheet(f"color:{color};")
        self.number.setFont(font)

    def set_selected(self, selected: bool) -> None:
        self.setStyleSheet(
            f"DayCell {{ background:{SELECTED_BG}; border-radius:8px; }}"
            if selected else
            "DayCell { background:transparent; }")
        self._apply_number_style(selected)

    def set_events(self, events: list[Event]) -> None:
        for label in self.event_labels:
            label.hide()
            label.setText("")
        for i, ev in enumerate(events[:MAX_LABELS]):
            text = ev.title
            if not ev.all_day and ev.start_time:
                text = f"{ev.start_time.strftime('%H:%M')} {text}"
            label = self.event_labels[i]
            bg = ev.color or "#dbeafe"
            label.setStyleSheet(
                f"background:{bg}; color:#1e3a5f; border-radius:4px;"
                f" padding:1px 4px;"
                f" font-size:{max(10, self.font_pt + 1)}px;")
            label.setText(text)
            label.setToolTip(ev.title)
            label.show()
        extra = len(events) - MAX_LABELS
        if extra > 0:
            label = self.event_labels[MAX_LABELS]
            label.setText(f"+{extra}")
            label.setStyleSheet(
                "background:transparent; color:#5a6577;"
                f" padding:0 4px; font-size:{max(10, self.font_pt + 1)}px;")
            label.show()

    def mousePressEvent(self, event):  # noqa: N802 (Qt 이름)
        self.clicked.emit(self.day)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):  # noqa: N802
        self.double_clicked.emit(self.day)
        super().mouseDoubleClickEvent(event)


class CalendarWidget(QWidget):
    """월간 달력. 날짜 클릭/더블클릭 시그널을 낸다."""

    date_selected = pyqtSignal(date)
    date_double_clicked = pyqtSignal(date)
    month_changed = pyqtSignal()

    def __init__(self, font_pt: int = 10, parent=None):
        super().__init__(parent)
        self.font_pt = font_pt
        self.current = date.today().replace(day=1)  # 보고 있는 달의 1일
        self.selected = date.today()
        self.cells: dict[date, DayCell] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        # 상단: 이전 / 연월 / 다음 / 오늘
        header = QHBoxLayout()
        self.prev_button = QPushButton("‹")
        self.next_button = QPushButton("›")
        for btn in (self.prev_button, self.next_button):
            btn.setFixedSize(34, 34)
            btn.setStyleSheet("font-size:18px; border:none;")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.title = QLabel("")
        title_font = QFont()
        title_font.setPointSize(font_pt + 6)
        title_font.setBold(True)
        self.title.setFont(title_font)
        self.today_button = QPushButton("오늘")
        header.addWidget(self.prev_button)
        header.addWidget(self.title)
        header.addWidget(self.next_button)
        header.addStretch(1)
        header.addWidget(self.today_button)
        root.addLayout(header)

        # 요일 헤더
        grid = QGridLayout()
        grid.setSpacing(2)
        self.weekday_labels = []
        for col, name in enumerate(WEEKDAYS):
            label = QLabel(name)
            self.weekday_labels.append(label)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            if col == 0:
                label.setStyleSheet(f"color:{SUNDAY_COLOR}; font-weight:bold;")
            elif col == 6:
                label.setStyleSheet(
                    f"color:{SATURDAY_COLOR}; font-weight:bold;")
            else:
                label.setStyleSheet("color:#5a6577; font-weight:bold;")
            grid.addWidget(label, 0, col)
        self.grid = grid
        root.addLayout(grid, stretch=1)

        self.prev_button.clicked.connect(lambda: self.move_month(-1))
        self.next_button.clicked.connect(lambda: self.move_month(1))
        self.today_button.clicked.connect(self.go_today)

        self._rebuild()

    # -- 공개 API -----------------------------------------------------------

    def set_font_size(self, font_pt: int) -> None:
        if font_pt == self.font_pt:
            return
        self.font_pt = font_pt
        title_font = self.title.font()
        title_font.setPointSize(font_pt + 6)
        self.title.setFont(title_font)
        for label in self.weekday_labels:
            font = label.font()
            font.setPointSize(font_pt)
            label.setFont(font)
        self._rebuild()
        self.month_changed.emit()  # 일정 라벨 다시 채우기

    def visible_range(self) -> tuple[date, date]:
        """화면에 보이는 첫날과 마지막 날 (앞뒤 달 날짜 포함)."""
        first = self._first_cell_date()
        return first, first + timedelta(days=41)

    def set_events(self, events_by_date: dict[date, list[Event]]) -> None:
        for day, cell in self.cells.items():
            cell.set_events(events_by_date.get(day, []))

    def refresh_holidays(self) -> None:
        """공휴일 데이터가 바뀐 뒤 날짜 칸을 다시 그린다."""
        self._rebuild()

    def select(self, day: date, emit: bool = True) -> None:
        if (day.year, day.month) != (self.current.year, self.current.month):
            self.current = day.replace(day=1)
            self._rebuild()
            self.month_changed.emit()
        for d, cell in self.cells.items():
            cell.set_selected(d == day)
        self.selected = day
        if emit:
            self.date_selected.emit(day)

    def move_month(self, delta: int) -> None:
        year = self.current.year + (self.current.month - 1 + delta) // 12
        month = (self.current.month - 1 + delta) % 12 + 1
        self.current = date(year, month, 1)
        self._rebuild()
        self.month_changed.emit()
        # 선택 날짜가 다른 달이면 그 달 1일로 선택을 옮긴다.
        if (self.selected.year, self.selected.month) != (year, month):
            self.select(self.current)
        else:
            self.select(self.selected)

    def go_today(self) -> None:
        self.select(date.today())

    # -- 내부 ---------------------------------------------------------------

    def _first_cell_date(self) -> date:
        # 달력 첫 칸은 그 달 1일이 속한 주의 일요일
        first = self.current
        offset = (first.weekday() + 1) % 7  # 일요일=0
        return first - timedelta(days=offset)

    def _rebuild(self) -> None:
        self.title.setText(
            f"{self.current.year}년 {self.current.month}월")
        # 기존 셀 제거
        for cell in self.cells.values():
            self.grid.removeWidget(cell)
            cell.deleteLater()
        self.cells.clear()

        first = self._first_cell_date()
        for i in range(42):  # 6주 x 7일
            day = first + timedelta(days=i)
            in_month = day.month == self.current.month
            cell = DayCell(day, in_month, self.font_pt)
            cell.clicked.connect(self.select)
            cell.double_clicked.connect(self.date_double_clicked.emit)
            self.grid.addWidget(cell, 1 + i // 7, i % 7)
            self.cells[day] = cell
        for col in range(7):
            self.grid.setColumnStretch(col, 1)
        for row in range(1, 7):
            self.grid.setRowStretch(row, 1)
        # 선택 표시 복원 (시그널 없이)
        for d, cell in self.cells.items():
            cell.set_selected(d == self.selected)
