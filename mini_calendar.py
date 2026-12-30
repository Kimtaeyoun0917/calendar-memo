"""항상 위에 띄울 수 있는 미니 달력 창.

날짜를 클릭하면 그날 일정이 아래에 보이고, 더블클릭하면 일정 추가,
일정을 더블클릭하면 수정 창이 열린다. 위치와 표시 상태는 저장된다.
"""

from __future__ import annotations

from datetime import date, timedelta

from PyQt6.QtCore import QDate, QEvent, Qt, pyqtSignal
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
from textutil import format_clock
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
        self._drag_offset = None  # 빈 영역 드래그 이동용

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

        # 제목·요약 글자 영역을 잡고 끌면 창이 따라온다.
        # (제목 표시줄 드래그는 윈도우 기본 동작으로 그대로 된다.
        #  일정 추가 창이 떠 있어도 미니 달력을 치울 수 있게 하기 위함)
        for label in (self.day_title, self.summary):
            label.setToolTip("드래그해서 미니 달력 이동")
            label.setCursor(Qt.CursorShape.OpenHandCursor)
            label.installEventFilter(self)
        # 어느 자식 위젯(달력·목록·버튼 등)에 포커스가 있어도 Esc로
        # 미니 달력만 숨길 수 있게 모든 자식 위젯에 이벤트 필터를 건다.
        self._esc_filtered = {self.day_title, self.summary}
        for child in self.findChildren(QWidget):
            if child not in self._esc_filtered:
                child.installEventFilter(self)
                self._esc_filtered.add(child)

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
                    else format_clock(ev.start_time)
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

    # -- 드래그 이동 ---------------------------------------------------------
    # 제목 표시줄뿐 아니라 창 빈 영역·제목/요약 글자 영역을 잡고
    # 끌어도 이동한다. 일정 추가/수정 창이 떠 있는 동안에도 동작한다
    # (편집 창은 메인 창만 막는 창 모달이라 이 창은 조작 가능).

    def _drag_start(self, global_pos) -> None:
        self._drag_offset = global_pos - self.frameGeometry().topLeft()
        self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def _drag_move(self, global_pos) -> None:
        if self._drag_offset is None:
            return
        target = global_pos - self._drag_offset
        # pos()는 프레임 안쪽 좌표라 프레임과의 차이를 보정한다.
        frame = self.frameGeometry()
        self.move(self.pos() + (target - frame.topLeft()))

    def _drag_end(self) -> None:
        if self._drag_offset is None:
            return
        self._drag_offset = None
        self.unsetCursor()
        # 옮긴 자리를 바로 저장해 '마지막 위치' 모드·재실행에 반영한다.
        self.settings.setValue("mini_geometry", self.saveGeometry())

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start(event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):  # noqa: N802
        if self._drag_offset is not None and (
                event.buttons() & Qt.MouseButton.LeftButton):
            self._drag_move(event.globalPosition().toPoint())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_end()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    # -- Esc로 숨기기 ---------------------------------------------------------

    def _esc_hide_enabled(self) -> bool:
        try:
            return self.settings.value("esc_to_tray", True, type=bool)
        except Exception:
            return True

    def _handle_escape(self) -> bool:
        """Esc: 설정이 켜져 있으면 미니 달력만 숨긴다.

        메인 창이나 앱은 그대로 두고 미니 달력만 사라진다.
        설정(esc_to_tray)이 꺼져 있으면 아무 것도 하지 않는다.
        """
        if not self._esc_hide_enabled():
            return False
        self.hide()
        try:
            self.settings.setValue("mini_visible", False)
            self.settings.setValue("mini_geometry", self.saveGeometry())
        except Exception:
            pass
        self.visibility_changed.emit(False)
        return True

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self._handle_escape()
            event.accept()
            return
        super().keyPressEvent(event)

    def eventFilter(self, obj, event):  # noqa: N802
        # 자식 위젯이 Esc를 먹지 않도록 여기서 먼저 가로챈다.
        if (event.type() == QEvent.Type.KeyPress
                and event.key() == Qt.Key.Key_Escape):
            self._handle_escape()
            return True
        # 제목·요약 라벨 위 드래그를 창 이동으로 바꾼다.
        if obj in (getattr(self, "day_title", None),
                   getattr(self, "summary", None)):
            if (event.type() == QEvent.Type.MouseButtonPress
                    and event.button() == Qt.MouseButton.LeftButton):
                self._drag_start(event.globalPosition().toPoint())
                return True
            if (event.type() == QEvent.Type.MouseMove
                    and self._drag_offset is not None
                    and event.buttons() & Qt.MouseButton.LeftButton):
                self._drag_move(event.globalPosition().toPoint())
                return True
            if (event.type() == QEvent.Type.MouseButtonRelease
                    and event.button() == Qt.MouseButton.LeftButton):
                self._drag_end()
                return True
        return super().eventFilter(obj, event)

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
