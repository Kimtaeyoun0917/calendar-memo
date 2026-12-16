"""항상 위에 띄울 수 있는 미니 달력 창.

날짜를 클릭하면 그날 일정이 아래에 보이고, 더블클릭하면 일정 추가,
일정을 더블클릭하면 수정 창이 열린다. 위치와 표시 상태는 저장된다.
"""

from __future__ import annotations

from datetime import date, timedelta

from PyQt6.QtCore import QDate, Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QFont, QTextCharFormat
from PyQt6.QtWidgets import (
    QCalendarWidget,
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from db import Store
from holidays import holiday_name
from theme import DARK, LIGHT, event_colors
from window_placement import available_screen_rects, position_at_cursor


class MiniCalendar(QWidget):
    add_requested = pyqtSignal(date)
    edit_requested = pyqtSignal(int)
    context_requested = pyqtSignal(int, object)
    visibility_changed = pyqtSignal(bool)

    def __init__(self, store: Store, settings, font_pt: int = 10,
                 dark: bool = False, parent=None):
        super().__init__(parent)
        self.store = store
        self.settings = settings
        self.font_pt = font_pt
        self.theme = DARK if dark else LIGHT
        self.allow_close = False
        self._formatted: list[QDate] = []

        self.setWindowTitle("미니 달력")
        self.resize(320, 460)
        geometry = settings.value("mini_geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        header = QHBoxLayout()
        self.top_check = QCheckBox("항상 위")
        self.top_check.setChecked(
            settings.value("mini_always_top", True, type=bool))
        self.top_check.toggled.connect(self._apply_always_top)
        header.addWidget(self.top_check)
        header.addStretch(1)
        today_btn = QPushButton("오늘")
        today_btn.clicked.connect(self._go_today)
        header.addWidget(today_btn)
        layout.addLayout(header)

        self.calendar = QCalendarWidget()
        self.calendar.setGridVisible(True)
        self.calendar.setFirstDayOfWeek(Qt.DayOfWeek.Sunday)
        self.calendar.setVerticalHeaderFormat(
            QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
        self.calendar.clicked.connect(
            lambda qd: self._show_day(self._to_date(qd)))
        self.calendar.activated.connect(
            lambda qd: self.add_requested.emit(self._to_date(qd)))
        self.calendar.currentPageChanged.connect(
            lambda _y, _m: self.refresh())
        layout.addWidget(self.calendar)

        self.day_title = QLabel("")
        title_font = QFont()
        title_font.setBold(True)
        self.day_title.setFont(title_font)
        layout.addWidget(self.day_title)

        self.event_list = QListWidget()
        self.event_list.itemDoubleClicked.connect(self._edit_selected)
        self.event_list.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu)
        self.event_list.customContextMenuRequested.connect(
            self._on_context_requested)
        layout.addWidget(self.event_list, stretch=1)

        add_btn = QPushButton("＋ 이 날짜에 일정 추가")
        add_btn.clicked.connect(
            lambda: self.add_requested.emit(self.selected_date()))
        layout.addWidget(add_btn)

        self.summary = QLabel("")
        self.summary.setStyleSheet(
            f"color:{self.theme.muted};")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        self._apply_always_top(self.top_check.isChecked())
        self.apply_font(font_pt)
        self.refresh()
        self._show_day(date.today())

    # -- 공개 API -----------------------------------------------------------

    def show_at_cursor(self, cursor_pos=None) -> None:
        """마우스 커서 위치에 미니 달력을 띄운다.

        화면 밖으로 나가지 않게 커서가 있는 모니터 안으로 보정한다.
        cursor_pos를 주면 그 좌표를 쓴다(테스트·좌표 주입용).
        """
        from PyQt6.QtGui import QCursor
        cursor = cursor_pos if cursor_pos is not None else QCursor.pos()
        # 한 번도 안 뜬 창은 크기가 확정되지 않았을 수 있어 보정한다.
        size = self.size()
        if size.width() < 200 or size.height() < 200:
            size = self.sizeHint()
        frame_extra_w = max(0, self.frameGeometry().width()
                            - self.geometry().width())
        frame_extra_h = max(0, self.frameGeometry().height()
                            - self.geometry().height())
        from PyQt6.QtCore import QSize
        total = QSize(size.width() + frame_extra_w,
                      size.height() + frame_extra_h)
        pos = position_at_cursor(cursor, total,
                                 available_screen_rects())
        self.move(pos)
        self.show()
        self.raise_()
        self.activateWindow()

    def selected_date(self) -> date:
        return self._to_date(self.calendar.selectedDate())

    def apply_theme(self, dark: bool) -> None:
        self.theme = DARK if dark else LIGHT
        self.summary.setStyleSheet(f"color:{self.theme.muted};")
        self.refresh()

    def apply_font(self, font_pt: int) -> None:
        self.font_pt = font_pt
        font = self.font()
        font.setPointSize(font_pt)
        self.setFont(font)
        self.calendar.setFont(font)
        title_font = self.day_title.font()
        title_font.setPointSize(font_pt + 1)
        self.day_title.setFont(title_font)

    def refresh(self) -> None:
        """공휴일·일정 있는 날 표시와 목록·요약을 새로고침한다."""
        # 이전 표시 지우기
        empty = QTextCharFormat()
        for qd in self._formatted:
            self.calendar.setDateTextFormat(qd, empty)
        self._formatted.clear()

        year = self.calendar.yearShown()
        month = self.calendar.monthShown()
        first = date(year, month, 1) - timedelta(days=7)
        last = first + timedelta(days=49)
        events_by_date = self.store.events_between(first, last)

        day = first
        while day <= last:
            fmt = QTextCharFormat()
            marked = False
            if holiday_name(day):
                fmt.setForeground(QBrush(QColor(self.theme.sunday)))
                fmt.setFontWeight(QFont.Weight.Bold)
                marked = True
            if events_by_date.get(day):
                fmt.setFontWeight(QFont.Weight.Bold)
                fmt.setBackground(
                    QBrush(QColor(self.theme.marked_bg)))
                marked = True
            if marked:
                qd = QDate(day.year, day.month, day.day)
                self.calendar.setDateTextFormat(qd, fmt)
                self._formatted.append(qd)
            day += timedelta(days=1)

        self._show_day(self.selected_date())
        today_events = self.store.events_on(date.today())
        if today_events:
            titles = ", ".join(ev.title for ev in today_events[:3])
            more = (f" 외 {len(today_events) - 3}개"
                    if len(today_events) > 3 else "")
            self.summary.setText(
                f"오늘 일정 {len(today_events)}개: {titles}{more}")
        else:
            self.summary.setText("오늘 일정이 없습니다.")

    # -- 내부 ---------------------------------------------------------------

    @staticmethod
    def _to_date(qdate: QDate) -> date:
        return date(qdate.year(), qdate.month(), qdate.day())

    def _go_today(self) -> None:
        today = date.today()
        self.calendar.setSelectedDate(
            QDate(today.year, today.month, today.day))
        self.refresh()

    def _show_day(self, day: date) -> None:
        holiday = holiday_name(day)
        suffix = f" · {holiday}" if holiday else ""
        self.day_title.setText(
            f"{day.month}월 {day.day}일 일정{suffix}")
        self.event_list.clear()
        events = self.store.events_on(day)
        if not events:
            item = QListWidgetItem("일정이 없습니다. 더블클릭으로 추가")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.event_list.addItem(item)
            return
        for ev in events:
            when = ("종일" if ev.all_day
                    else ev.start_time.strftime("%H:%M")
                    if ev.start_time else "")
            item = QListWidgetItem(f"{when}  {ev.title}")
            item.setData(Qt.ItemDataRole.UserRole, ev.id)
            bg, fg, _accent = event_colors(ev.color, self.theme.dark,
                                           strong=True)
            item.setBackground(QBrush(QColor(bg)))
            item.setForeground(QBrush(QColor(fg)))
            self.event_list.addItem(item)

    def _edit_selected(self, item: QListWidgetItem) -> None:
        event_id = item.data(Qt.ItemDataRole.UserRole)
        if event_id is not None:
            self.edit_requested.emit(event_id)

    def _on_context_requested(self, pos) -> None:
        item = self.event_list.itemAt(pos)
        if item is None:
            return
        event_id = item.data(Qt.ItemDataRole.UserRole)
        if event_id is not None:
            self.context_requested.emit(
                event_id, self.event_list.mapToGlobal(pos))

    def _apply_always_top(self, on_top: bool) -> None:
        self.settings.setValue("mini_always_top", on_top)
        flags = Qt.WindowType.Window
        if on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        was_visible = self.isVisible()
        self.setWindowFlags(flags)
        if was_visible:
            self.show()

    def closeEvent(self, event):  # noqa: N802
        self.settings.setValue("mini_geometry", self.saveGeometry())
        if self.allow_close:
            super().closeEvent(event)
            return
        # 닫기 버튼은 숨기기로 동작한다 (단축키로 다시 켜기).
        event.ignore()
        self.hide()
        self.visibility_changed.emit(False)

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self.refresh()
        self.visibility_changed.emit(True)

    def hideEvent(self, event):  # noqa: N802
        # 숨길 때 위치를 저장해 '마지막 위치' 모드와 재실행에서 복원한다.
        self.settings.setValue("mini_geometry", self.saveGeometry())
        super().hideEvent(event)
