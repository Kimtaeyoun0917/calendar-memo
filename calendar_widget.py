"""삼성캘린더 스타일 달력 위젯 (월간/주간/일간 보기)."""

from __future__ import annotations

from datetime import date, time, timedelta

from PyQt6.QtCore import QMimeData, QPoint, Qt, pyqtSignal
from PyQt6.QtGui import QDrag, QFont
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from db import Event, is_repeating
from holidays import holiday_name
from theme import DARK, LIGHT, event_colors, mix_colors, scaled
from textutil import format_clock, format_time_text

WEEKDAYS = ["일", "월", "화", "수", "목", "금", "토"]
MONTH_MAX_LABELS = 3
WEEK_MAX_LABELS = 8


EVENT_MIME = "application/x-calendarmemo-event"


def event_mime_text(event_id: int, occurrence: date) -> str:
    return f"{event_id}:{occurrence.isoformat()}"


def parse_event_mime(text: str):
    """드래그 mime 텍스트를 (일정 id, 발생일)로 되돌린다."""
    try:
        raw_id, raw_day = str(text).strip().split(":", 1)
        return int(raw_id), date.fromisoformat(raw_day)
    except (ValueError, AttributeError):
        return None


class EventLabel(QLabel):
    """달력 칸 안 일정 라벨. 클릭=상세 팝업, 우클릭=메뉴,
    드래그=다른 날짜로 이동. 날짜 칸 클릭과 구분된다."""

    clicked = pyqtSignal(int, date)
    double_clicked = pyqtSignal(int, date)
    context_requested = pyqtSignal(int, date, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.event_id = None
        self.occurrence = None
        self._press_pos = None
        self._dragged = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_event(self, event_id, occurrence) -> None:
        self.event_id = event_id
        self.occurrence = occurrence

    def mousePressEvent(self, event):  # noqa: N802
        if self.event_id is None:
            super().mousePressEvent(event)
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.context_requested.emit(
                self.event_id, self.occurrence, event.globalPos())
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.pos()
            self._dragged = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):  # noqa: N802
        if (self.event_id is not None and self._press_pos is not None
                and event.buttons() & Qt.MouseButton.LeftButton
                and (event.pos() - self._press_pos).manhattanLength()
                >= 8):
            self._dragged = True
            mime = QMimeData()
            text = event_mime_text(self.event_id, self.occurrence)
            mime.setData(EVENT_MIME, text.encode("utf-8"))
            mime.setText(text)
            drag = QDrag(self)
            drag.setMimeData(mime)
            pixmap = self.grab()
            if not pixmap.isNull():
                drag.setPixmap(pixmap)
                drag.setHotSpot(QPoint(pixmap.width() // 2,
                                       pixmap.height() // 2))
            drag.exec(Qt.DropAction.MoveAction)
            self._press_pos = None
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):  # noqa: N802
        if (self.event_id is not None
                and event.button() == Qt.MouseButton.LeftButton):
            was_drag = self._dragged
            self._press_pos = None
            self._dragged = False
            event.accept()
            if not was_drag:
                self.clicked.emit(self.event_id, self.occurrence)
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):  # noqa: N802
        if self.event_id is not None:
            self.double_clicked.emit(self.event_id, self.occurrence)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):  # noqa: N802
        if self.event_id is not None:
            self.context_requested.emit(
                self.event_id, self.occurrence, event.globalPos())
            event.accept()
            return
        super().contextMenuEvent(event)


class DayCell(QFrame):
    """달력의 날짜 한 칸."""

    clicked = pyqtSignal(date)
    double_clicked = pyqtSignal(date)
    event_clicked = pyqtSignal(int, date)
    event_double_clicked = pyqtSignal(int, date)
    event_context_requested = pyqtSignal(int, date, object)
    # (일정 id, 발생일, 대상 날짜, 대상 시간 or None)
    event_dropped = pyqtSignal(int, date, date, object)

    def __init__(self, day: date, in_month: bool, font_pt: int = 10,
                 max_labels: int = MONTH_MAX_LABELS,
                 show_count: bool = True, weather: dict | None = None,
                 dark: bool = False, parent=None):
        super().__init__(parent)
        self.day = day
        self.in_month = in_month
        self.font_pt = font_pt
        self.theme = DARK if dark else LIGHT
        self.max_labels = max_labels
        self.show_count = show_count
        self.holiday = holiday_name(day)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Expanding)
        self.setMinimumSize(scaled(54, font_pt), scaled(70, font_pt))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAcceptDrops(True)
        self._drop_highlight = False

        layout = QVBoxLayout(self)
        m = scaled(4, font_pt)
        layout.setContentsMargins(m, scaled(2, font_pt), m,
                                  scaled(2, font_pt))
        layout.setSpacing(scaled(1, font_pt))

        top = QHBoxLayout()
        top.setSpacing(2)
        self.number = QLabel(str(day.day))
        self.number.setAlignment(Qt.AlignmentFlag.AlignCenter)
        size = max(20, scaled(21, font_pt))
        self.number.setFixedSize(size, size)
        top.addWidget(self.number)

        # 날씨 (아이콘 + 최고/최저)
        self.weather_label = QLabel("")
        weather_color = (self.theme.muted if in_month
                         else self.theme.other_month)
        self.weather_label.setStyleSheet(
            f"color:{weather_color};"
            f" font-size:{max(8, font_pt - 1)}pt;")
        if weather:
            icon = weather.get("icon", "")
            tmax = weather.get("tmax")
            tmin = weather.get("tmin")
            text = icon
            if tmax is not None and tmin is not None:
                text += f" {round(tmax)}°/{round(tmin)}°"
            self.weather_label.setText(text)
            self.weather_label.setToolTip(weather.get("label", ""))
        top.addWidget(self.weather_label)
        top.addStretch(1)

        # 날짜별 일정 개수 배지 (진한 배경으로 눈에 띄게,
        # 전월·익월은 흐리게)
        self.count_label = QLabel("")
        self.count_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if in_month:
            count_bg, count_fg = self.theme.count_bg, self.theme.count_fg
        else:
            count_bg = mix_colors(self.theme.count_bg,
                                  self.theme.other_month_bg, 0.6)
            count_fg = mix_colors(self.theme.count_fg,
                                  self.theme.other_month_bg, 0.4)
        self.count_label.setStyleSheet(
            f"background:{count_bg};"
            f" color:{count_fg};"
            f" border-radius:{scaled(8, font_pt)}px;"
            f" padding:0 {scaled(5, font_pt)}px;"
            f" font-size:{max(8, font_pt - 1)}pt; font-weight:bold;")
        self.count_label.hide()
        top.addWidget(self.count_label)
        layout.addLayout(top)

        self.holiday_label = QLabel(self.holiday or "")
        self.holiday_label.setStyleSheet(
            f"color:{self.theme.sunday}; font-size:{font_pt}pt;"
            " font-weight:bold;")
        self.holiday_label.setToolTip(self.holiday or "")
        if self.holiday and in_month:
            layout.addWidget(self.holiday_label)
        else:
            self.holiday_label.hide()

        self._events: list[Event] = []
        self._label_capacity = max_labels + 1
        self.event_labels: list[QLabel] = []
        for i in range(max_labels + 1):  # 일정 라벨 + "+n"
            label = EventLabel() if i < max_labels else QLabel("")
            # 숨긴 라벨이 레이아웃 공간을 차지하면 칸이 압축돼
            # 라벨끼리 겹치므로, 보일 때만 높이를 준다.
            label.setFixedHeight(0)
            label.hide()
            if isinstance(label, EventLabel):
                label.clicked.connect(self.event_clicked.emit)
                label.double_clicked.connect(
                    self.event_double_clicked.emit)
                label.context_requested.connect(
                    self.event_context_requested.emit)
            layout.addWidget(label)
            self.event_labels.append(label)
        layout.addStretch(1)

        self._selected = False
        self._apply_cell_style()
        self._apply_number_style(selected=False)

    def _apply_cell_style(self) -> None:
        """칸 배경·테두리. 전월·익월은 음영 배경으로 구분한다."""
        if getattr(self, "_drop_highlight", False):
            bg = self.theme.selected_bg
            border = self.theme.accent
            width = 3
        elif self._selected:
            bg = self.theme.selected_bg
            border = self.theme.accent
            width = 2
        elif not self.in_month:
            bg = self.theme.other_month_bg
            border = mix_colors(self.theme.border,
                                self.theme.other_month_bg, 0.5)
            width = 1
        else:
            bg = self.theme.surface
            border = self.theme.border
            width = 1
        self.setStyleSheet(
            f"DayCell {{ background:{bg};"
            f" border:{width}px solid {border};"
            f" border-radius:{scaled(8, self.font_pt)}px; }}")

    def _apply_number_style(self, selected: bool) -> None:
        today = date.today()
        weekday = (self.day.weekday() + 1) % 7  # 일=0 ... 토=6
        if not self.in_month:
            color = self.theme.other_month
        elif weekday == 0 or self.holiday:
            color = self.theme.sunday
        elif weekday == 6:
            color = self.theme.saturday
        else:
            color = self.theme.text

        font = QFont()
        font.setPointSize(self.font_pt + 1)
        # 이번 달 날짜는 굵게, 전월·익월은 가늘고 흐리게
        font.setBold(self.in_month)
        if self.day == today:
            # 오늘: 파란 원 + 흰 글자
            font.setBold(True)
            self.number.setStyleSheet(
                f"background:{self.theme.accent};"
                f" color:{self.theme.on_accent};"
                f" border-radius:{self.number.width() // 2}px;"
                " font-weight:bold;")
        elif selected:
            font.setBold(True)
            self.number.setStyleSheet(
                f"color:{color}; border:2px solid {self.theme.accent};"
                f" border-radius:{self.number.width() // 2}px;"
                " font-weight:bold;")
        else:
            weight = "bold" if self.in_month else "normal"
            self.number.setStyleSheet(
                f"color:{color}; font-weight:{weight};")
        self.number.setFont(font)

    def set_selected(self, selected: bool) -> None:
        self._selected = selected
        self._apply_cell_style()
        self._apply_number_style(selected)

    def set_events(self, events: list[Event]) -> None:
        self._events = list(events)
        if self.show_count and events:
            self.count_label.setText(str(len(events)))
            self.count_label.show()
        else:
            self.count_label.hide()
        self._render_labels()

    def _capacity(self) -> int:
        """칸 높이에 겹치지 않고 들어가는 라벨 줄 수."""
        if self.height() <= 0:
            return self.max_labels + 1
        used = scaled(26, self.font_pt)  # 날짜 숫자 줄 + 여백
        if self.holiday and self.in_month:
            used += scaled(17, self.font_pt)
        per = scaled(16, self.font_pt) + scaled(1, self.font_pt)
        return max(0, min(self.max_labels + 1,
                          (self.height() - used) // per))

    def resizeEvent(self, event):  # noqa: N802 (Qt 이름)
        super().resizeEvent(event)
        capacity = self._capacity()
        if capacity != self._label_capacity:
            self._label_capacity = capacity
            self._render_labels()

    def _render_labels(self) -> None:
        events = self._events
        for label in self.event_labels:
            label.hide()
            label.setFixedHeight(0)
            label.setText("")
            if isinstance(label, EventLabel):
                label.set_event(None, None)
        capacity = self._capacity()
        self._label_capacity = capacity
        if capacity <= 0 or not events:
            return
        # 넘치는 일정이 있으면 마지막 줄을 "+n"으로 쓴다
        shown = min(len(events), self.max_labels, capacity)
        if len(events) > shown and capacity >= 1:
            shown = min(shown, capacity - 1)
        for i, ev in enumerate(events[:shown]):
            text = ev.title
            if not ev.all_day and ev.start_time:
                text = f"{format_clock(ev.start_time)} {text}"
            if is_repeating(ev):
                text = f"🔁{text}"
            label = self.event_labels[i]
            bg, fg, _accent = event_colors(ev.color, self.theme.dark,
                                           strong=True)
            if not self.in_month:
                # 전월·익월 일정은 흐리게 눌러 이번 달과 구분
                bg = mix_colors(bg, self.theme.other_month_bg, 0.62)
                fg = mix_colors(fg, self.theme.other_month_bg, 0.45)
            label.setStyleSheet(
                f"background:{bg}; color:{fg};"
                f" border-radius:{scaled(4, self.font_pt)}px;"
                f" padding:{scaled(1, self.font_pt)}px"
                f" {scaled(4, self.font_pt)}px;"
                f" font-size:{self.font_pt}pt; font-weight:bold;")
            label.setText(text)
            label.set_event(ev.id, self.day)
            label.setToolTip(ev.title)
            label.setFixedHeight(scaled(16, self.font_pt))
            label.show()
        extra = len(events) - shown
        if extra > 0 and shown < len(self.event_labels):
            label = self.event_labels[shown]
            label.setText(f"+{extra}")
            extra_color = (self.theme.text if self.in_month
                           else self.theme.other_month)
            label.setStyleSheet(
                f"background:transparent; color:{extra_color};"
                f" padding:0 {scaled(4, self.font_pt)}px;"
                f" font-size:{self.font_pt}pt; font-weight:bold;")
            label.setFixedHeight(scaled(16, self.font_pt))
            label.show()

    def mousePressEvent(self, event):  # noqa: N802 (Qt 이름)
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.day)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit(self.day)
        super().mouseDoubleClickEvent(event)

    def set_drop_highlight(self, on: bool) -> None:
        if on != self._drop_highlight:
            self._drop_highlight = on
            self._apply_cell_style()

    @staticmethod
    def _drag_payload(event):
        mime = event.mimeData()
        if mime.hasFormat(EVENT_MIME):
            return parse_event_mime(
                bytes(mime.data(EVENT_MIME)).decode("utf-8", "replace"))
        return None

    def dragEnterEvent(self, event):  # noqa: N802
        if self._drag_payload(event) is not None:
            event.acceptProposedAction()
            self.set_drop_highlight(True)
        else:
            event.ignore()

    def dragMoveEvent(self, event):  # noqa: N802
        if self._drag_payload(event) is not None:
            event.acceptProposedAction()
            self.set_drop_highlight(True)
        else:
            event.ignore()

    def dragLeaveEvent(self, event):  # noqa: N802
        self.set_drop_highlight(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event):  # noqa: N802
        self.set_drop_highlight(False)
        payload = self._drag_payload(event)
        if payload is None:
            event.ignore()
            return
        event_id, occurrence = payload
        event.acceptProposedAction()
        self.event_dropped.emit(event_id, occurrence, self.day, None)


class _HourRow(QFrame):
    """일간 보기 시간 행."""

    double_clicked = pyqtSignal(date, time)
    event_clicked = pyqtSignal(int, date)
    event_double_clicked = pyqtSignal(int, date)
    event_context_requested = pyqtSignal(int, date, object)
    event_dropped = pyqtSignal(int, date, date, object)

    def __init__(self, day: date, hour: int, font_pt: int,
                 dark: bool = False, parent=None):
        super().__init__(parent)
        self.day = day
        self.hour = hour
        self.theme = DARK if dark else LIGHT
        self.setStyleSheet(
            f"_HourRow {{ border-top:1px solid {self.theme.border}; }}")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(scaled(6, font_pt), scaled(3, font_pt),
                                  scaled(6, font_pt), scaled(3, font_pt))
        layout.setSpacing(scaled(8, font_pt))
        label = QLabel(format_time_text(hour, 0))
        label.setStyleSheet(
            f"color:{self.theme.muted}; font-size:{font_pt}pt;")
        label.setFixedWidth(scaled(48, font_pt))
        layout.addWidget(label)
        self.setAcceptDrops(True)
        self.chips = QHBoxLayout()
        self.chips.setSpacing(4)
        layout.addLayout(self.chips, stretch=1)
        self.setMinimumHeight(scaled(30, font_pt))

    def add_event(self, ev: Event, font_pt: int) -> None:
        text = ev.title
        if ev.start_time:
            text = f"{format_clock(ev.start_time)} {text}"
            if ev.end_time:
                text += f"~{format_clock(ev.end_time)}"
        chip = EventLabel()
        chip.setText(text)
        chip.set_event(ev.id, self.day)
        chip.clicked.connect(self.event_clicked.emit)
        chip.double_clicked.connect(self.event_double_clicked.emit)
        chip.context_requested.connect(self.event_context_requested.emit)
        bg, fg, _accent = event_colors(ev.color, self.theme.dark,
                                       strong=True)
        chip.setStyleSheet(
            f"background:{bg}; color:{fg};"
            f" border-radius:{scaled(6, font_pt)}px;"
            f" padding:{scaled(3, font_pt)}px {scaled(8, font_pt)}px;"
            f" font-size:{font_pt + 1}pt; font-weight:bold;")
        chip.setToolTip(ev.memo or ev.title)
        self.chips.addWidget(chip)

    def mouseDoubleClickEvent(self, event):  # noqa: N802
        self.double_clicked.emit(self.day, time(self.hour, 0))
        super().mouseDoubleClickEvent(event)

    def dragEnterEvent(self, event):  # noqa: N802
        if DayCell._drag_payload(event) is not None:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):  # noqa: N802
        self.dragEnterEvent(event)

    def dropEvent(self, event):  # noqa: N802
        payload = DayCell._drag_payload(event)
        if payload is None:
            event.ignore()
            return
        event_id, occurrence = payload
        event.acceptProposedAction()
        self.event_dropped.emit(
            event_id, occurrence, self.day, time(self.hour, 0))


class CalendarWidget(QWidget):
    """월간/주간/일간 달력. 날짜 클릭/더블클릭 시그널을 낸다.

    상단 제목·이전/다음/오늘 버튼은 메인 창이 담당한다.
    """

    date_selected = pyqtSignal(date)
    date_double_clicked = pyqtSignal(date)
    hour_double_clicked = pyqtSignal(date, time)
    month_changed = pyqtSignal()   # 보이는 범위가 바뀜 (구 이름 유지)
    range_changed = pyqtSignal()
    event_clicked = pyqtSignal(int, date)
    event_double_clicked = pyqtSignal(int, date)
    event_context_requested = pyqtSignal(int, date, object)
    event_dropped = pyqtSignal(int, date, date, object)

    def __init__(self, font_pt: int = 10, dark: bool = False,
                 parent=None):
        super().__init__(parent)
        self.font_pt = font_pt
        self.dark = dark
        self.view_mode = "month"          # month | week | day
        self.current = date.today().replace(day=1)  # 월간 기준 달의 1일
        self.anchor = date.today()        # 주간/일간 기준 날짜
        self.selected = date.today()
        self.cells: dict[date, DayCell] = {}
        self.show_count = True
        self.show_weather = True
        self.weather_by_date: dict[date, dict] = {}
        self._events_by_date: dict[date, list[Event]] = {}

        root = QVBoxLayout(self)
        m = scaled(4, font_pt)
        root.setContentsMargins(m, m, m, m)
        root.setSpacing(m)
        self.root = root

        self.weekday_row = QHBoxLayout()
        self.weekday_labels = []
        for name in WEEKDAYS:
            label = QLabel(name)
            self.weekday_labels.append(label)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.weekday_row.addWidget(label, stretch=1)
        self._style_weekdays()
        root.addLayout(self.weekday_row)

        self.body = QWidget()
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self.body, stretch=1)

        self._rebuild()

    # -- 공개 API -----------------------------------------------------------

    def set_view_mode(self, mode: str) -> None:
        if mode not in ("month", "week", "day") or mode == self.view_mode:
            return
        self.view_mode = mode
        self.anchor = self.selected
        self.current = self.selected.replace(day=1)
        self._rebuild()
        self._emit_range_changed()

    def set_font_size(self, font_pt: int) -> None:
        if font_pt == self.font_pt:
            return
        self.font_pt = font_pt
        self._style_weekdays()
        m = scaled(4, font_pt)
        self.root.setContentsMargins(m, m, m, m)
        self.root.setSpacing(m)
        self._rebuild()
        self._emit_range_changed()

    def _style_weekdays(self) -> None:
        theme = DARK if self.dark else LIGHT
        for col, label in enumerate(self.weekday_labels):
            if col == 0:
                color = theme.sunday
            elif col == 6:
                color = theme.saturday
            else:
                color = theme.text
            label.setStyleSheet(
                f"color:{color}; font-weight:bold;"
                f" font-size:{self.font_pt}pt;")

    def set_theme(self, dark: bool) -> None:
        if dark == self.dark:
            return
        self.dark = dark
        self._style_weekdays()
        self._rebuild()
        self.set_events(self._events_by_date)

    def set_options(self, show_count: bool, show_weather: bool) -> None:
        self.show_count = show_count
        self.show_weather = show_weather
        self._rebuild()
        self.set_events(self._events_by_date)

    def set_weather(self, weather_by_date: dict[date, dict]) -> None:
        self.weather_by_date = weather_by_date or {}
        self._rebuild()
        self.set_events(self._events_by_date)

    def title_text(self) -> str:
        if self.view_mode == "month":
            return f"{self.current.year}년 {self.current.month}월"
        if self.view_mode == "week":
            first, last = self.visible_range()
            if first.month == last.month:
                return (f"{first.year}년 {first.month}월 "
                        f"{first.day}일 ~ {last.day}일")
            return (f"{first.month}월 {first.day}일 ~ "
                    f"{last.month}월 {last.day}일")
        day = self.anchor
        weekday = WEEKDAYS[(day.weekday() + 1) % 7]
        return f"{day.year}년 {day.month}월 {day.day}일 ({weekday})"

    def visible_range(self) -> tuple[date, date]:
        """화면에 보이는 첫날과 마지막 날."""
        if self.view_mode == "month":
            first = self._first_cell_date()
            return first, first + timedelta(days=41)
        if self.view_mode == "week":
            first = self._week_start(self.anchor)
            return first, first + timedelta(days=6)
        return self.anchor, self.anchor

    def set_events(self, events_by_date: dict[date, list[Event]]) -> None:
        self._events_by_date = events_by_date
        if self.view_mode == "day":
            self._rebuild_day_events()
            return
        for day, cell in self.cells.items():
            cell.set_events(events_by_date.get(day, []))

    def refresh_holidays(self) -> None:
        """공휴일 데이터가 바뀐 뒤 날짜 칸을 다시 그린다."""
        self._rebuild()
        self.set_events(self._events_by_date)

    def select(self, day: date, emit: bool = True) -> None:
        changed_range = False
        if self.view_mode == "month":
            if (day.year, day.month) != (self.current.year,
                                         self.current.month):
                self.current = day.replace(day=1)
                changed_range = True
        elif self.view_mode == "week":
            if self._week_start(day) != self._week_start(self.anchor):
                changed_range = True
            self.anchor = day
        else:
            if day != self.anchor:
                changed_range = True
            self.anchor = day
        self.selected = day
        if changed_range:
            self._rebuild()
            self._emit_range_changed()
        for d, cell in self.cells.items():
            cell.set_selected(d == day)
        if emit:
            self.date_selected.emit(day)

    def move(self, delta: int) -> None:
        """현재 보기 기준으로 이전/다음으로 이동한다."""
        if self.view_mode == "month":
            year = self.current.year + (
                self.current.month - 1 + delta) // 12
            month = (self.current.month - 1 + delta) % 12 + 1
            self.current = date(year, month, 1)
            self._rebuild()
            self._emit_range_changed()
            if (self.selected.year, self.selected.month) != (year, month):
                self.select(self.current)
            else:
                self.select(self.selected)
        elif self.view_mode == "week":
            self.anchor = self.anchor + timedelta(weeks=delta)
            self._rebuild()
            self._emit_range_changed()
            self.select(self.selected + timedelta(weeks=delta))
        else:
            self.select(self.anchor + timedelta(days=delta))

    def move_month(self, delta: int) -> None:
        self.move(delta)

    def go_today(self) -> None:
        self.select(date.today())

    # -- 내부 ---------------------------------------------------------------

    def _emit_range_changed(self) -> None:
        self.month_changed.emit()
        self.range_changed.emit()

    @staticmethod
    def _week_start(day: date) -> date:
        return day - timedelta(days=(day.weekday() + 1) % 7)

    def _first_cell_date(self) -> date:
        # 달력 첫 칸은 그 달 1일이 속한 주의 일요일
        first = self.current
        offset = (first.weekday() + 1) % 7  # 일요일=0
        return first - timedelta(days=offset)

    def _clear_body(self) -> None:
        while self.body_layout.count():
            item = self.body_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.cells.clear()

    def _weather_for(self, day: date) -> dict | None:
        if not self.show_weather:
            return None
        return self.weather_by_date.get(day)

    def _rebuild(self) -> None:
        self._clear_body()
        for label in self.weekday_labels:
            label.setVisible(self.view_mode != "day")
        if self.view_mode == "day":
            self._build_day()
        elif self.view_mode == "week":
            self._build_grid(days=7, max_labels=WEEK_MAX_LABELS)
        else:
            self._build_grid(days=42, max_labels=MONTH_MAX_LABELS)

    def _build_grid(self, days: int, max_labels: int) -> None:
        grid = QGridLayout()
        grid.setSpacing(2)
        first, _last = self.visible_range()
        for i in range(days):
            day = first + timedelta(days=i)
            in_month = (day.month == self.current.month
                        if self.view_mode == "month" else True)
            cell = DayCell(day, in_month, self.font_pt,
                           max_labels=max_labels,
                           show_count=self.show_count,
                           weather=self._weather_for(day),
                           dark=self.dark)
            cell.clicked.connect(self.select)
            cell.double_clicked.connect(self.date_double_clicked.emit)
            cell.event_clicked.connect(self.event_clicked.emit)
            cell.event_double_clicked.connect(
                self.event_double_clicked.emit)
            cell.event_context_requested.connect(
                self.event_context_requested.emit)
            cell.event_dropped.connect(self.event_dropped.emit)
            grid.addWidget(cell, i // 7, i % 7)
            self.cells[day] = cell
        for col in range(7):
            grid.setColumnStretch(col, 1)
        for row in range(days // 7):
            grid.setRowStretch(row, 1)
        holder = QWidget()
        holder.setLayout(grid)
        self.body_layout.addWidget(holder)
        for d, cell in self.cells.items():
            cell.set_selected(d == self.selected)

    def _build_day(self) -> None:
        day = self.anchor
        holiday = holiday_name(day)
        header_parts = []
        if holiday:
            header_parts.append(f"🔴 {holiday}")
        weather = self._weather_for(day)
        if weather:
            header_parts.append(
                f"{weather.get('icon', '')} {weather.get('label', '')} "
                f"{round(weather['tmax'])}°/{round(weather['tmin'])}°"
                if weather.get("tmax") is not None else
                f"{weather.get('icon', '')} {weather.get('label', '')}")
        if header_parts:
            label = QLabel("   ".join(header_parts))
            theme = DARK if self.dark else LIGHT
            label.setStyleSheet(
                f"color:{theme.muted}; padding:2px 6px;")
            self.body_layout.addWidget(label)

        self._day_scroll = QScrollArea()
        self._day_scroll.setWidgetResizable(True)
        self._day_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.body_layout.addWidget(self._day_scroll, stretch=1)
        self._rebuild_day_events()

    def _rebuild_day_events(self) -> None:
        if self.view_mode != "day" or not hasattr(self, "_day_scroll"):
            return
        day = self.anchor
        events = self._events_by_date.get(day, [])

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        all_day = [ev for ev in events if ev.all_day or not ev.start_time]
        if all_day:
            row = QHBoxLayout()
            row.setContentsMargins(6, 4, 6, 4)
            label = QLabel("종일")
            label.setFixedWidth(scaled(48, self.font_pt))
            theme = DARK if self.dark else LIGHT
            label.setStyleSheet(f"color:{theme.muted};")
            row.addWidget(label)
            for ev in all_day:
                chip = EventLabel()
                chip.setText(ev.title)
                chip.set_event(ev.id, day)
                chip.clicked.connect(self.event_clicked.emit)
                chip.double_clicked.connect(
                    self.event_double_clicked.emit)
                chip.context_requested.connect(
                    self.event_context_requested.emit)
                bg, fg, _accent = event_colors(ev.color, self.dark,
                                               strong=True)
                chip.setStyleSheet(
                    f"background:{bg}; color:{fg};"
                    f" border-radius:{scaled(6, self.font_pt)}px;"
                    f" padding:{scaled(3, self.font_pt)}px"
                    f" {scaled(8, self.font_pt)}px;"
                    f" font-size:{self.font_pt + 1}pt;"
                    " font-weight:bold;")
                row.addWidget(chip)
            row.addStretch(1)
            layout.addLayout(row)

        rows = {}
        for hour in range(24):
            row = _HourRow(day, hour, self.font_pt, dark=self.dark)
            row.double_clicked.connect(self.hour_double_clicked.emit)
            row.event_clicked.connect(self.event_clicked.emit)
            row.event_double_clicked.connect(
                self.event_double_clicked.emit)
            row.event_context_requested.connect(
                self.event_context_requested.emit)
            row.event_dropped.connect(self.event_dropped.emit)
            rows[hour] = row
            layout.addWidget(row)
        for ev in events:
            if ev.all_day or not ev.start_time:
                continue
            rows[ev.start_time.hour].add_event(ev, self.font_pt)
        layout.addStretch(1)
        self._day_scroll.setWidget(container)
